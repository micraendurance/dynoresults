"""Per-event entry list (events/<id>/entries.json): car number -> team name, body model, engine size.

Imported from the organiser's participation list with tools/import_entries.py. Only these public fields are kept;
contact details in the source spreadsheet are never copied. Manual fixes go under "overrides" (kept on re-import).
"""

import json
import re
from difflib import SequenceMatcher


def load(event_dir):
    f = event_dir / "entries.json"
    if not f.exists():
        return {}
    doc = json.loads(f.read_text(encoding="utf-8"))
    cars = {k: dict(v) for k, v in doc.get("cars", {}).items()}
    for car, fix in doc.get("overrides", {}).items():
        cars.setdefault(car, {}).update(fix)
    return cars


def _norm(name):
    return re.sub(r"[^a-z0-9åäö]", "", (name or "").lower().replace(".fi", ""))


def same_team(a, b):
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return True
    if na in nb or nb in na or SequenceMatcher(None, na, nb).ratio() >= 0.85:
        return True
    initials = "".join(w[0] for w in re.findall(r"[a-zåäö0-9]+", (b or "").lower()))
    initials_a = "".join(w[0] for w in re.findall(r"[a-zåäö0-9]+", (a or "").lower()))
    return na == initials or nb == initials_a
