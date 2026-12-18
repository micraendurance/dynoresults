# Micra Endurance dyno results site

Public site (GitHub Pages) showing dyno power/torque curves for Micra Endurance teams, one or more events.

## Layout
- `events/<id>/event.json` – hand-written: `{"name", "date" (YYYY-MM-DD), "location"}`. Committed.
- `events/<id>/source/<TEAM>/<car#>/*.spx` – raw SportDyno files. LOCAL ONLY (gitignored, never publish).
- `events/<id>/runs.json` – processed output of `tools/build_data.py`. Committed; CI builds the site from these only.
- `events/<id>/raw/` – full-rate extracts, local only.
- `events/<id>/entries.json` – public entry info per car number (team, body model K11/K12, engine) imported from the
  organiser's participation list with `tools/import_entries.py`. The .xlsx itself has contact details: NEVER commit it.
  Manual fixes go under `"overrides"` (kept on re-import). The dyno files do not contain the car model.
- `teams.json` – canonical team names, fixed colours, aliases (other spellings merge into the canonical team).
- `tools/spx.py` (format decoder), `tools/build_data.py` (per-event processing + validation report),
  `tools/teams.py` (registry helpers), `tools/build_html.py` + `tools/template.html` → `dist/index.html`.
- `.github/workflows/pages.yml` – on push to main: `python tools/build_html.py`, deploy `dist/` to Pages.
- Python 3 stdlib only. On Windows set `PYTHONIOENCODING=utf-8` (team names contain Ä).

## Adding an event (agent checklist)
1. Create `events/<YYYY-MM-place>/event.json` and put the dyno files under `events/<id>/source/`.
2. If there is a participation list: `python tools/import_entries.py <id> <list.xlsx>` (finds columns by header text:
   kilpailunumero / tiimin nimi / korimalli / moottorin koko).
3. `python tools/build_data.py <id>` and read the printed report:
   - `UNKNOWN_TEAM`: add the team to `teams.json` (pick an unused colour) or add the spelling as an alias of an existing team.
   - `HEADER_PLACEHOLDER`: team/car came from the filename; check it is right.
   - `MODEL_UNKNOWN` / `NOT_IN_ENTRY_LIST`: ask the user for the model, add it under `overrides` in entries.json.
   - `ENTRY_TEAM_MISMATCH`: dyno team name differs from the entry list for that car number; confirm with the user.
   - errors (`ABORTED_RUN`, `PARSE_FAILED`, `MISSING_CHANNEL`) are excluded automatically; mention them to the user.
   - if the .spx format changed (parse errors / missing channels), fix `tools/spx.py`; old events need no rebuild.
4. After editing `teams.json` aliases, re-run `build_data.py` for affected events that still have source files
   (build_html also applies aliases, so events without source files still merge correctly).
5. `python tools/build_html.py`, preview with `cd dist && python -m http.server 8765`, then commit `events/<id>/event.json`,
   `events/<id>/runs.json`, `events/<id>/entries.json`, `teams.json`.

## Page behaviour
- Default view: latest event (by date), best run per team. Selector: latest / any event / all events (compare).
- Model filter (All / K11 / K12 / ?) shown when more than one model exists; model is shown in team headers, run rows,
  tooltip and table.
- URL params mirror the view: `ev` (event id | all), `model`, `runs` (comma list of `<event>/<car>-<run>`), `x=kmh`, `unit=kw`, `trim=1`, `stalls=0`.
- Official HP = dyno sheet peak (`reported.peak_hp`); Graph HP = smoothed curve peak.
- All events are inlined into one file (~140 KB per event). If it grows past ~1 MB, switch to per-event JSON files fetched on demand.

## Decoding facts
- Power channel 0x32 is watts (HP = W/745.7*corr_fact); 0x33 is wheel torque (÷ ratio); rpm is "Calc RPM" 0x35
  (roller × ratio, no tach); the two rollers are left/right wheels of the driven axle.
- Curve smoothing: `CURVE_SMOOTH_WINDOW` and `RPM_STEP` in `tools/build_data.py`.

## Hosting notes
- Jopox strips `<script>` and iframe `srcdoc`; its document bank forces downloads. An iframe with `src` to the Pages URL should work.
- Google Drive's HTML viewer is inconsistent across users (some get source text); use Pages.
