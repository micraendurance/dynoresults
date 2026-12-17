"""Team registry (teams.json): canonical names, aliases and fixed chart colours."""

import json
from pathlib import Path

TEAMS_FILE = Path(__file__).resolve().parent.parent / "teams.json"


def load():
    if not TEAMS_FILE.exists():
        return []
    return json.loads(TEAMS_FILE.read_text(encoding="utf-8")).get("teams", [])


def canonicalizer():
    lookup = {}
    for t in load():
        for name in [t["name"], *t.get("aliases", [])]:
            lookup[name.strip().upper()] = t["name"]
    return lambda name: lookup.get((name or "").strip().upper(), name)


def colors():
    return {t["name"]: t["color"] for t in load() if t.get("color")}
