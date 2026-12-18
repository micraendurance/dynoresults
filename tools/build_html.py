"""Build the dyno results site from every events/<event>/runs.json.

Output: dist/index.html (single self-contained page; all events inlined)

Usage: python tools/build_html.py
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import teams as team_registry  # noqa: E402
import entries as entry_list  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = Path(__file__).parent / "template.html"
OUT = ROOT / "dist" / "index.html"
FALLBACK_COLORS = ["#6c757d", "#2f9e44", "#c2255c", "#1971c2", "#e8590c", "#5f3dc4", "#0b7285", "#a61e4d"]


def notes(rec):
    out = [f"rpm stalled {st['rpm_from']:.0f}–{st['rpm_to']:.0f}" for st in rec.get("stalls", [])]
    if any(i["code"] == "STALL_AFFECTS_PEAK" for i in rec["issues"]):
        out.append("peak HP likely inflated by the stall")
    return out


def compact(rec, event_id, canon, entries):
    model = (entries.get(rec.get("car") or "") or {}).get("model") or rec.get("car_model")
    out = {"id": f"{event_id}/{rec.get('id')}", "ev": event_id, "team": canon(rec.get("team")), "car": rec.get("car"),
           "model": model,
           "run": rec.get("run"), "note": rec.get("note"), "valid": rec["valid"], "best": rec.get("team_best", False),
           "notes": notes(rec)}
    if rec["valid"]:
        cv = rec["curve"]
        out.update(
            repHp=rec["reported"]["peak_hp"], cf=rec["meta"]["corr_fact"], temp=rec["meta"]["temp_c"],
            stalls=[[s["rpm_from"], s["rpm_to"]] for s in rec.get("stalls", [])],
            curve={"rpm": cv["rpm"], "hp": [round(x, 1) for x in cv["hp"]], "tq": [round(x, 1) for x in cv["tq_nm"]],
                   "kmh": cv["kmh"], "clean": cv["clean_from_rpm"], "cleanTo": cv["clean_to_rpm"]})
    return out


def main():
    canon = team_registry.canonicalizer()
    events, runs, processing = [], [], None
    for f in sorted((ROOT / "events").glob("*/runs.json")):
        ds = json.loads(f.read_text(encoding="utf-8"))
        ev = ds["event"]
        dynos = sorted({r["meta"]["dyno"] for r in ds["runs"] if r.get("meta", {}).get("dyno")})
        corr = sorted({r["meta"]["corr_type"] for r in ds["runs"] if r.get("meta", {}).get("corr_type")})
        events.append({
            "id": ev["id"], "name": ev.get("name", ev["id"]), "date": ev.get("date", ""), "location": ev.get("location", ""),
            "dyno": ", ".join(dynos), "corrType": " / ".join(corr), "conditions": ds["summary"]["conditions"],
            "excluded": [f"#{r.get('car')} {canon(r.get('team'))} run {r.get('run')}" for r in ds["runs"] if not r["valid"]]})
        entries = entry_list.load(f.parent)
        runs += [compact(r, ev["id"], canon, entries) for r in ds["runs"]]
        processing = ds["processing"]
    if not events:
        sys.exit("no events/*/runs.json found; run tools/build_data.py first")
    events.sort(key=lambda e: (e["date"], e["id"]))

    colors = team_registry.colors()
    extra = sorted({r["team"] for r in runs} - set(colors))
    colors.update({t: FALLBACK_COLORS[i % len(FALLBACK_COLORS)] for i, t in enumerate(extra)})

    payload = {"generated": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "processing": processing,
               "events": events, "colors": colors, "runs": runs}
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", data), encoding="utf-8")
    print(f"{OUT.relative_to(ROOT)}: {len(events)} event(s), {len(runs)} runs, {len(OUT.read_bytes()) / 1024:.1f} KB")


if __name__ == "__main__":
    main()
