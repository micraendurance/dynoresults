"""Import an organiser participation list (.xlsx) into events/<id>/entries.json.

Columns are found by header text, so their order may change:
  car number  header containing "kilpailunumero"
  team name   header containing "tiimin nimi"
  body model  header containing "korimalli"      (e.g. K11 / K12)
  engine      header containing "moottorin koko" (e.g. 1.3 / 1.4)
Only these fields are written; contact details are ignored. Existing "overrides" are preserved.

Usage: python tools/import_entries.py <event_id> <participants.xlsx>
"""

import json
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
M = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
COLUMNS = {"car": "kilpailunumero", "team": "tiimin nimi", "model": "korimalli", "engine": "moottorin koko"}


def read_rows(xlsx):
    z = zipfile.ZipFile(xlsx)
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        shared = ["".join(t.text or "" for t in si.iter(M + "t"))
                  for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(M + "si")]
    sheet = sorted(n for n in z.namelist() if n.startswith("xl/worksheets/sheet"))[0]
    for row in ET.fromstring(z.read(sheet)).iter(M + "row"):
        cells = {}
        for c in row.findall(M + "c"):
            col = "".join(ch for ch in c.get("r") if ch.isalpha())
            v = c.find(M + "v")
            if c.get("t") == "s" and v is not None:
                cells[col] = shared[int(v.text)]
            elif c.get("t") == "inlineStr":
                cells[col] = "".join(t.text or "" for t in c.iter(M + "t"))
            else:
                cells[col] = v.text if v is not None else ""
        yield cells


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    event_id, xlsx = sys.argv[1], Path(sys.argv[2])
    rows = list(read_rows(xlsx))
    header = rows[0]
    cols = {}
    for key, needle in COLUMNS.items():
        hit = [c for c, text in header.items() if needle in (text or "").lower()]
        if not hit:
            sys.exit(f"column for '{key}' (header containing '{needle}') not found")
        cols[key] = hit[0]

    cars = {}
    for r in rows[1:]:
        car = (r.get(cols["car"]) or "").strip()
        if not car.isdigit():
            continue
        clean = lambda k: (r.get(cols[k]) or "").strip() or None
        model = clean("model")
        cars[car] = {"team": clean("team"), "model": model.upper() if model else None, "engine": clean("engine")}

    out = ROOT / "events" / event_id / "entries.json"
    overrides = json.loads(out.read_text(encoding="utf-8")).get("overrides", {}) if out.exists() else {}
    doc = {"_doc": "Public entry info from the participation list (car number -> team, body model, engine). "
                   "Put manual corrections under 'overrides'; they survive re-import.",
           "source": xlsx.name, "cars": dict(sorted(cars.items(), key=lambda kv: int(kv[0]))), "overrides": overrides}
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    missing = [c for c, v in cars.items() if not v["model"]]
    print(f"{out.relative_to(ROOT)}: {len(cars)} cars, models {sorted({v['model'] for v in cars.values() if v['model']})}; "
          f"no model given for #{', #'.join(missing) or '-'}")


if __name__ == "__main__":
    main()
