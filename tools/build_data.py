"""Parse an event's .spx dyno files and write its processed dataset.

Input   events/<event>/event.json     name/date/location (hand-written)
        events/<event>/source/**.spx  raw dyno files (local only, not committed)
Output  events/<event>/runs.json      processed curves + metadata + diagnostics (committed)
        events/<event>/raw/<id>.json  full-rate source series (local only)

Usage: python tools/build_data.py [event_id ...]   (default: every event that has a source/ folder)
"""

import json
import math
import re
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import spx  # noqa: E402
import teams as team_registry  # noqa: E402
import entries as entry_list  # noqa: E402

SCHEMA_VERSION = 1
W_PER_HP = 745.7
RPM_STEP = 25
SMOOTH_WINDOW = 9
CURVE_SMOOTH_WINDOW = 3
MAX_GRID_GAP_RPM = 100
START_TRIM_RPM = 400
MIN_VALID_RPM = 3000
MIN_VALID_HP = 10
TOL_HP_PCT = 1.5
TOL_TQ_PCT = 3.0
TOL_PEAK_RPM = 250
TOL_RATIO_PCT = 1.0
ROLLER_SPLIT_PCT = 10
STALL_WINDOW_S = 0.5
STALL_GAIN_FRAC = 0.25
TOP_IGNORE_RPM = 150
END_ZONE_RPM = 400
END_DROP_PCT = 3.0
STALL_PEAK_MARGIN_RPM = 300
TEAM_DROP_PCT = 5.0
PLACEHOLDERS = {"", "MODEL", "CUSTOMER"}
REQUIRED = {spx.CH_CALC_RPM: "Calc RPM", spx.CH_POWER_W: "Horsepower (W)",
            spx.CH_WHEEL_TQ: "Engine Torque (wheel)", spx.CH_ROLLER: "Roller"}

ROOT = Path(__file__).resolve().parent.parent
EVENTS = ROOT / "events"


def issue(level, code, msg):
    return {"level": level, "code": code, "msg": msg}


def movavg(x, w):
    h = w // 2
    out = []
    for i in range(len(x)):
        win = x[max(0, i - h):i + h + 1]
        out.append(sum(win) / len(win))
    return out


def r(v, n=2):
    return None if v is None else round(v, n)


def parse_filename(stem, brand):
    rest = re.sub(r"^" + re.escape(brand) + r"[_ ]", "", stem, flags=re.I)
    m = re.match(r"^(?P<team>.+?)_(?P<car>\d+)_.*?_(?P<run>\d+)(?:\s+(?P<note>.+))?$", rest)
    if m:
        return m.groupdict()
    m = re.match(r"^(?P<team>.+?)\s+(?P<car>\d+)$", rest)
    if m:
        return {**m.groupdict(), "run": None, "note": None}
    return {"team": rest, "car": None, "run": None, "note": None}


def process(path, src_root):
    rel = path.relative_to(src_root).as_posix()
    rec = {"file": rel, "issues": []}

    def add(level, code, msg):
        rec["issues"].append(issue(level, code, msg))

    try:
        f = spx.parse(path)
    except Exception as e:
        add("error", "PARSE_FAILED", str(e))
        return rec, None

    h = f.header
    brand = h.get("brand", "").strip()
    fn = parse_filename(path.stem, brand or "MICRA ENDURANCE ALASTARO")
    team_hdr, car_hdr = h.get("model", "").strip(), h.get("customer", "").strip()
    team = team_hdr if team_hdr.upper() not in PLACEHOLDERS else fn["team"]
    car = car_hdr if car_hdr.isdigit() else fn["car"]
    if team != team_hdr or car != car_hdr:
        add("warn", "HEADER_PLACEHOLDER",
            f"header model/customer = '{team_hdr}'/'{car_hdr}'; using filename: '{team}' #{car}")
    folder = path.relative_to(src_root).parts[0]
    if folder.upper() != team.upper():
        add("info", "FOLDER_MISMATCH", f"folder '{folder}' differs from team '{team}'")
    if fn["team"] and fn["team"].upper() != team.upper():
        add("warn", "FILENAME_TEAM_MISMATCH", f"filename team '{fn['team']}' vs header '{team}'")
    if fn["note"]:
        add("info", "FILENAME_NOTE", f"filename note: '{fn['note']}'")

    try:
        ts = datetime.strptime(h.get("datetime", ""), "%d.%m.%Y %H.%M.%S")
    except ValueError:
        ts = None
        add("warn", "BAD_DATETIME", f"cannot parse datetime '{h.get('datetime')}'")
    run_no = fn["run"] or (ts.strftime("%H%M%S") if ts else path.stem[-6:])
    rec.update(id=f"{car}-{run_no}", team=team, car=car, run=run_no, note=fn["note"],
               datetime=ts.isoformat() if ts else None)

    cf = f.num("corr_fact", 1.0)
    ratio = f.num("ratio")
    rep_hp, rep_hp_rpm = f.peak("original_power")
    rep_tq, rep_tq_rpm = f.peak("original_tq")
    rec["meta"] = {
        "software": h.get("signature"), "firmware": h.get("FW_ver"), "dyno": h.get("dyno_name"),
        "corr_type": h.get("corr_type"), "corr_fact": cf, "ratio": ratio,
        "temp_c": f.num("temp"), "humidity_pct": f.num("humidity"), "pressure_mbar": f.num("pressure"),
        "air_density": f.num("air_density"), "roller_diameter_mm": f.num("diameter1"),
        "sample_rate_hz": f.num("f0"), "samples": f.length - 1, "edited": h.get("edited"),
        "ramp": h.get("ramp_details"), "max_kmh": f.num("max_kmh"),
    }
    rec["reported"] = {"peak_hp": rep_hp, "peak_hp_rpm": rep_hp_rpm, "peak_tq": rep_tq, "peak_tq_rpm": rep_tq_rpm}
    rec["parse"] = {"blocks": f.block_count, "channels": len(f.data), "duplicate_ids": len(f.duplicate_ids),
                    "marker_byte": f.marker_byte, "trailing_bytes": f.trailing_bytes}
    if f.marker_byte != spx.MARKER_BYTE:
        add("warn", "UNEXPECTED_MARKER", f"marker byte 0x{f.marker_byte:02X} (expected 0x23)")
    if f.trailing_bytes:
        add("warn", "TRAILING_BYTES", f"{f.trailing_bytes} unparsed bytes at end of file")

    missing = [n for c, n in REQUIRED.items() if c not in f.data]
    if missing:
        add("error", "MISSING_CHANNEL", "missing: " + ", ".join(missing))
        return rec, None

    rpm = f.data[spx.CH_CALC_RPM]
    watts = f.data[spx.CH_POWER_W]
    wheel_tq = f.data[spx.CH_WHEEL_TQ]
    roller = f.data[spx.CH_ROLLER]
    roller_dif = f.data.get(spx.CH_ROLLER_DIF, [0.0] * len(rpm))
    counter = f.data.get(spx.CH_SAMPLES)
    fs = rec["meta"]["sample_rate_hz"] or 50
    diam_m = (rec["meta"]["roller_diameter_mm"] or 635) / 1000
    kmh = [v * math.pi * diam_m * 60 / 1000 for v in roller]

    raw = {"id": rec["id"], "file": rel, "header": h,
           "channels": {str(c): {"name": ch.name, "unit": ch.unit} for c, ch in f.channel_info.items()},
           "sample_rate_hz": fs,
           "series": {"t_s": [r(i / fs, 3) for i in range(len(rpm))], "rpm": [r(v, 1) for v in rpm],
                      "power_w": [r(v, 1) for v in watts], "wheel_tq_nm": [r(v, 2) for v in wheel_tq],
                      "roller_rpm": [r(v, 2) for v in roller], "roller_dif_rpm": [r(v, 2) for v in roller_dif],
                      "kmh": [r(v, 2) for v in kmh]}}

    if counter:
        pre = int(f.num("pre_count", 0))
        gaps = [i for i, (a, b) in enumerate(zip(counter, counter[1:]))
                if b - a != 1 and not (b < a and a > 65000) and abs(i - pre) > 3]
        if gaps:
            add("warn", "SAMPLE_GAPS", f"{len(gaps)} discontinuities in sample counter (at {gaps[:5]})")

    end = max(range(len(rpm)), key=rpm.__getitem__)
    start = min(range(end + 1), key=rpm.__getitem__)
    seg = slice(start, end + 1)
    s_rpm, s_w, s_kmh = rpm[seg], movavg(watts, SMOOTH_WINDOW)[seg], kmh[seg]
    rec["segment"] = {"start_idx": start, "end_idx": end, "rpm_start": r(rpm[start], 0), "rpm_end": r(rpm[end], 0),
                      "duration_s": r((end - start) / fs, 2),
                      "ramp_rate_rpm_s": r((rpm[end] - rpm[start]) / max(end - start, 1) * fs, 0)}

    if rpm[end] < MIN_VALID_RPM or (rep_hp or 0) < MIN_VALID_HP:
        add("error", "ABORTED_RUN", f"max rpm {rpm[end]:.0f}, reported peak {rep_hp} HP; not a full pull")
        return rec, raw

    hp = [w / W_PER_HP * cf for w in s_w]
    tq = [w / (n * 2 * math.pi / 60) * cf if n > 0 else 0 for w, n in zip(s_w, s_rpm)]

    i_hp = max(range(len(hp)), key=hp.__getitem__)
    i_tq = max(range(len(tq)), key=tq.__getitem__)
    clean_from = rpm[start] + START_TRIM_RPM
    clean = [i for i, n in enumerate(s_rpm) if n >= clean_from]
    i_tq_clean = max(clean, key=tq.__getitem__)
    c = rec["computed"] = {
        "peak_hp": r(hp[i_hp]), "peak_hp_rpm": r(s_rpm[i_hp], 0),
        "peak_tq_any": r(tq[i_tq]), "peak_tq_any_rpm": r(s_rpm[i_tq], 0),
        "peak_tq": r(tq[i_tq_clean]), "peak_tq_rpm": r(s_rpm[i_tq_clean], 0),
        "peak_kmh": r(max(s_kmh), 1)}

    d_hp = (c["peak_hp"] - rep_hp) / rep_hp * 100
    d_tq = (c["peak_tq_any"] - rep_tq) / rep_tq * 100 if rep_tq else 0
    rec["validation"] = {"hp_diff_pct": r(d_hp), "hp_rpm_diff": r(c["peak_hp_rpm"] - rep_hp_rpm, 0),
                         "tq_diff_pct": r(d_tq), "tq_rpm_diff": r(c["peak_tq_any_rpm"] - rep_tq_rpm, 0)}
    if abs(d_hp) > TOL_HP_PCT:
        add("warn", "PEAK_HP_MISMATCH", f"computed {c['peak_hp']} HP vs reported {rep_hp} ({d_hp:+.1f}%)")
    if abs(d_tq) > TOL_TQ_PCT:
        add("warn", "PEAK_TQ_MISMATCH", f"computed {c['peak_tq_any']} Nm vs reported {rep_tq} ({d_tq:+.1f}%)")
    if abs(c["peak_hp_rpm"] - rep_hp_rpm) > TOL_PEAK_RPM:
        add("warn", "PEAK_HP_RPM_MISMATCH",
            f"peak HP at {c['peak_hp_rpm']:.0f} rpm vs reported {rep_hp_rpm} (flat top?)")
    if s_rpm[i_tq] < clean_from:
        add("info", "START_TRANSIENT",
            f"torque max {c['peak_tq_any']} Nm at {c['peak_tq_any_rpm']:.0f} rpm is within the first "
            f"{START_TRIM_RPM} rpm of the ramp (start-up transient); "
            f"clean peak {c['peak_tq']} Nm @ {c['peak_tq_rpm']:.0f}")

    ratios = [n / rv for n, rv in zip(s_rpm, roller[seg]) if rv > 100]
    eff_ratio = statistics.median(ratios) if ratios else None
    rec["meta"]["effective_ratio"] = r(eff_ratio, 4)
    if ratio and eff_ratio and abs(eff_ratio / ratio - 1) * 100 > TOL_RATIO_PCT:
        add("warn", "RATIO_MISMATCH", f"rpm/roller = {eff_ratio:.3f} vs header ratio {ratio}")
    r1, r2 = f.data.get(0x2C), f.data.get(0x2D)
    if r1 and r2:
        pairs = [(a, b) for a, b in zip(r1[seg], r2[seg]) if a + b > 400]
        split = max((abs(a - b) / ((a + b) / 2) * 100 for a, b in pairs), default=0)
        p1, p2 = sum(f.data.get(0x20, [0])[seg]), sum(f.data.get(0x22, [0])[seg])
        share = p1 / (p1 + p2) * 100 if p1 + p2 else 50
        rec["meta"]["wheel_speed_split_pct"] = r(split, 1)
        rec["meta"]["roller1_power_share_pct"] = r(share, 1)
        if split > ROLLER_SPLIT_PCT:
            add("info", "WHEEL_SPEED_SPLIT",
                f"left/right rollers differ by up to {split:.0f}% (open diff / one wheel spinning faster); "
                f"roller 1 takes {share:.0f}% of power. Total power is unaffected")

    sm = movavg(rpm, SMOOTH_WINDOW)
    win = max(int(STALL_WINDOW_S * fs), 1)
    nominal = (rpm[end] - rpm[start]) / max(end - start, 1)
    stalls = []
    for i in range(start, end - win + 1):
        if sm[i] < clean_from or sm[i + win] > rpm[end] - TOP_IGNORE_RPM:
            continue
        gain = sm[i + win] - sm[i]
        if gain < nominal * win * STALL_GAIN_FRAC:
            lo, hi = sm[i], max(sm[i:i + win + 1])
            if stalls and i <= stalls[-1]["i_end"]:
                stalls[-1].update(i_end=i + win, rpm_hi=max(stalls[-1]["rpm_hi"], hi),
                                  min_gain=min(stalls[-1]["min_gain"], gain))
            else:
                stalls.append({"i_start": i, "i_end": i + win, "rpm_lo": lo, "rpm_hi": hi, "min_gain": gain})
    rec["stalls"] = [{"rpm_from": r(x["rpm_lo"], 0), "rpm_to": r(x["rpm_hi"], 0),
                      "duration_s": r((x["i_end"] - x["i_start"]) / fs, 2),
                      "min_gain_rpm": r(x["min_gain"], 0)} for x in stalls]
    for x in rec["stalls"]:
        add("warn", "RAMP_STALL",
            f"rpm stopped climbing around {x['rpm_from']:.0f}-{x['rpm_to']:.0f} for {x['duration_s']} s "
            f"(change {x['min_gain_rpm']:+.0f} rpm per {STALL_WINDOW_S}s vs nominal {nominal * win:.0f}); "
            f"possible wheel slip, gear/clutch issue or misfire")

    c_w = movavg(watts, CURVE_SMOOTH_WINDOW)[seg]
    c_hp = [w / W_PER_HP * cf for w in c_w]
    c_tq = [w / (n * 2 * math.pi / 60) * cf if n > 0 else 0 for w, n in zip(c_w, s_rpm)]
    grid, g_hp, g_tq, g_kmh = [], [], [], []
    g = math.ceil(rpm[start] / RPM_STEP) * RPM_STEP
    while g <= rpm[end]:
        idx = [i for i, n in enumerate(s_rpm) if abs(n - g) < RPM_STEP / 2]
        if idx:
            grid.append(g)
            g_hp.append(r(sum(c_hp[i] for i in idx) / len(idx)))
            g_tq.append(r(sum(c_tq[i] for i in idx) / len(idx)))
            g_kmh.append(r(sum(s_kmh[i] for i in idx) / len(idx), 1))
        g += RPM_STEP
    big = [(a, b) for a, b in zip(grid, grid[1:]) if b - a > MAX_GRID_GAP_RPM]
    if big:
        add("warn", "GRID_GAPS", "rpm jumped with no samples between " + ", ".join(f"{a}-{b}" for a, b in big))
    clean_to = grid[-1] if grid else None
    pk = max(g_hp) if g_hp else 0
    for i in range(1, len(grid)):
        if grid[i] >= grid[-1] - END_ZONE_RPM and g_hp[i - 1] - g_hp[i] > pk * END_DROP_PCT / 100:
            clean_to = grid[i - 1]
            add("info", "END_CUT", f"power falls off after {clean_to} rpm (limiter / lift at end of pull); "
                                   f"{grid[-1] - clean_to} rpm tail hidden when trimming")
            break
    rec["curve"] = {"rpm": grid, "hp": g_hp, "tq_nm": g_tq, "kmh": g_kmh,
                    "clean_from_rpm": math.ceil(clean_from / RPM_STEP) * RPM_STEP, "clean_to_rpm": clean_to}
    in_clean = [i for i, n in enumerate(grid) if rec["curve"]["clean_from_rpm"] <= n <= clean_to]
    rec["curve_peaks"] = {"hp": max(g_hp[i] for i in in_clean), "tq_nm": max(g_tq[i] for i in in_clean)}
    for st in rec["stalls"]:
        if st["rpm_from"] - STALL_PEAK_MARGIN_RPM <= c["peak_hp_rpm"] <= st["rpm_to"] + STALL_PEAK_MARGIN_RPM:
            add("warn", "STALL_AFFECTS_PEAK",
                f"peak HP {c['peak_hp']} @ {c['peak_hp_rpm']:.0f} rpm is next to a ramp stall; likely inflated "
                f"(smoothed curve peak {rec['curve_peaks']['hp']} HP)")
            break
    return rec, raw


def build_event(event_dir):
    src = event_dir / "source"
    meta_file = event_dir / "event.json"
    if not meta_file.exists():
        sys.exit(f"{meta_file} missing: create it with name/date/location")
    event = {"id": event_dir.name, **json.loads(meta_file.read_text(encoding="utf-8"))}
    files = sorted(src.rglob("*.spx"))
    if not files:
        sys.exit(f"no .spx files under {src}")
    raw_dir = event_dir / "raw"
    raw_dir.mkdir(exist_ok=True)
    canon = team_registry.canonicalizer()
    known = {t["name"] for t in team_registry.load()}
    entries = entry_list.load(event_dir)
    if not entries:
        print(f"[{event['id']}] note: no entries.json; car models unknown (tools/import_entries.py)")
    runs = []
    for p in files:
        rec, raw = process(p, src)
        if rec.get("team"):
            original, rec["team"] = rec["team"], canon(rec["team"])
            if rec["team"] != original:
                rec["issues"].append(issue("info", "TEAM_ALIAS", f"'{original}' merged into '{rec['team']}' (teams.json)"))
            elif rec["team"] not in known:
                rec["issues"].append(issue("warn", "UNKNOWN_TEAM",
                                           f"'{rec['team']}' is not in teams.json; add it (or as an alias) for a fixed colour"))
        entry = entries.get(rec.get("car") or "")
        rec["car_model"], rec["engine"] = (entry or {}).get("model"), (entry or {}).get("engine")
        if entries and not entry:
            rec["issues"].append(issue("warn", "NOT_IN_ENTRY_LIST", f"car #{rec.get('car')} not in entries.json; model unknown"))
        elif entries and not rec["car_model"]:
            rec["issues"].append(issue("warn", "MODEL_UNKNOWN",
                                       f"entry list has no body model for #{rec.get('car')}; set it under 'overrides' in entries.json"))
        if entry and not entry_list.same_team(rec.get("team"), entry.get("team")):
            rec["issues"].append(issue("info", "ENTRY_TEAM_MISMATCH",
                                       f"dyno team '{rec.get('team')}' vs entry list '{entry.get('team')}' for #{rec.get('car')}"))
        rec["valid"] = not any(i["level"] == "error" for i in rec["issues"])
        rec["team_best"] = False
        runs.append(rec)
        if raw:
            (raw_dir / f"{rec['id']}.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

    teams = {}
    for rec in runs:
        if rec["valid"]:
            teams.setdefault(rec["team"], []).append(rec)
    for team_runs in teams.values():
        clean = [x for x in team_runs if not x.get("stalls")] or team_runs
        best = max(clean, key=lambda x: x["computed"]["peak_hp"])
        best["team_best"] = True
        for rec in team_runs:
            drop = (1 - rec["computed"]["peak_hp"] / best["computed"]["peak_hp"]) * 100
            if drop > TEAM_DROP_PCT:
                rec["issues"].append(issue("info", "BELOW_TEAM_BEST",
                                           f"{drop:.1f}% below team best "
                                           f"({best['computed']['peak_hp']} HP, run {best['run']})"))

    valid = [x for x in runs if x["valid"]]

    def stat(key):
        v = [x["meta"][key] for x in valid if x["meta"].get(key) is not None]
        return {"min": min(v), "max": max(v)} if v else None

    dataset = {
        "schema_version": SCHEMA_VERSION,
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "event": event,
        "processing": {"units": {"power": "HP (mechanical, 745.7 W)", "torque": "Nm (engine, from power/rpm)"},
                       "power_formula": "W / 745.7 * corr_fact", "torque_formula": "W / (rpm*2pi/60) * corr_fact",
                       "rpm_source": "Calc RPM (roller rpm * ratio)", "rpm_step": RPM_STEP,
                       "smooth_window_samples": SMOOTH_WINDOW, "curve_smooth_window_samples": CURVE_SMOOTH_WINDOW, "start_trim_rpm": START_TRIM_RPM},
        "summary": {"files": len(runs), "valid": len(valid), "excluded": len(runs) - len(valid),
                    "teams": len(teams),
                    "conditions": {k: stat(k) for k in
                                   ("corr_fact", "temp_c", "pressure_mbar", "humidity_pct", "ratio")}},
        "runs": runs,
    }
    out = event_dir / "runs.json"
    out.write_text(json.dumps(dataset, ensure_ascii=False, indent=1), encoding="utf-8")

    print(f"[{event['id']}] {len(runs)} files, {len(valid)} valid, {len(teams)} teams -> {out.relative_to(ROOT)}")
    for rec in runs:
        c = rec.get("computed", {})
        flag = "OK " if rec["valid"] else "EXC"
        print(f"{flag} {rec.get('id', '?'):>12} {rec.get('team', '?')[:24]:24} "
              f"{c.get('peak_hp', ''):>6} HP {c.get('peak_tq', ''):>6} Nm  "
              f"rep {rec.get('reported', {}).get('peak_hp', '')}{'  *best' if rec.get('team_best') else ''}")
        for i in rec["issues"]:
            print(f"      [{i['level']}] {i['code']}: {i['msg']}")


def main():
    ids = sys.argv[1:] or sorted(d.name for d in EVENTS.iterdir() if (d / "source").is_dir())
    if not ids:
        sys.exit("no events with a source/ folder found under events/")
    for event_id in ids:
        build_event(EVENTS / event_id)


if __name__ == "__main__":
    main()
