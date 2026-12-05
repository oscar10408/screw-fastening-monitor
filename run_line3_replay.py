"""
Replay downloaded Line 3 CSV files through the REAL data path, on your own computer.

    CSV folders ──> the 5 real Line 3 client readers ──HTTP──> app.py (dashboard)
                    client_reader_L3screw1.py  (PC1, Screw1)
                    client_reader_L3screw2.py  (PC2, Screw2)
                    client_reader_L3cobot1.py  (PC3, Cobot1)
                    client_reader_L3cobot2.py  (PC4, Cobot2)
                    client_reader_L3cobot3.py  (PC5, Cobot3)

Nothing is faked: each machine's own client_reader code reads the CSVs and
serves them over HTTP, and the dashboard calls them exactly like on the line.
Only the CSV location (machine D: drive -> your folder) and the IPs
(machine -> 127.0.0.1) are changed. Line 3 settings in app.py are used as-is
(index_base, exclude_screws, Cobot1/2 輪數 2 only, Screw2 程序號 1 only,
thresholds, labels).

Expected folder layouts (the same as on each machine):

    Screw1 / Screw2  (the "CSVFile" folder)
        CSVFile\\2026-07-01\\2026-07-01.csv
        CSVFile\\2026-07-02\\2026-07-02.csv  ...

    Cobot1 / Cobot2 / Cobot3  (the "Cobot*Program" folder, flat)
        2026_07_01.csv
        2026_07_02.csv
        2026_07_02_1.csv   (split files are merged by the reader)  ...

Put this file in the dashboard folder, next to app.py. The client readers
can be next to it or in its client_reader\\ sub-folder. Then:

    python run_line3_replay.py --screw1 "C:\\...\\Screw1\\CSVFile"
                               --screw2 "C:\\...\\Screw2\\CSVFile"
                               --cobot1 "C:\\...\\CSVFile-Cobot1"
                               --cobot2 "C:\\...\\CSVFile-Cobot2"
                               --cobot3 "C:\\...\\CSVFile-Cobot3"

A machine can be left out: it then shows as "DATA CONNECTION ISSUE",
exactly as an offline machine would on the line.

Options:
    --port 5055               dashboard port
    --bit-changes FILE        per-driver changes from a JSON file instead of app.py
    --bit-start 2026-09-01    "go-live" day: drivers WITHOUT their own bit change in
                              app.py start their history here. Default: first CSV day.
    --ignore-bit-changes      also ignore the per-driver changes in app.py
                              (every bit starts at --bit-start)
    --backtest                no web page: for every recorded bit change,
                              print what the dashboard predicted on each of
                              the 30 days before it, compared with the real
                              change, and save line3_backtest.csv. Then exit.
    --backtest-days 30        how many days before each change to show

Bit changes recorded in app.py BIT_CHANGE_DATES (or --bit-changes) are kept. For each viewed ?date= the dashboard uses the
bit that was on the machine that day, so a date before a change shows the
prediction made with the OLD bit (back-test: compare its "Replace" date
with the real change).

Open the address printed on screen (it includes ?date=<last CSV day>).
Stop with Ctrl+C.
"""
import argparse
import importlib.util
import json
import logging
import os
import re
import socket
import sys
import threading
from pathlib import Path

from werkzeug.serving import make_server

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

parser = argparse.ArgumentParser(description="Replay Line 3 CSVs into the Line 3 dashboard")
parser.add_argument("--screw1", help="Screw1 CSVFile folder (date sub-folders)")
parser.add_argument("--screw2", help="Screw2 CSVFile folder (date sub-folders)")
parser.add_argument("--cobot1", help="Cobot1 folder (flat YYYY_MM_DD.csv files)")
parser.add_argument("--cobot2", help="Cobot2 folder (flat YYYY_MM_DD.csv files)")
parser.add_argument("--cobot3", help="Cobot3 folder (flat YYYY_MM_DD.csv files)")
parser.add_argument("--port", type=int, default=5055, help="dashboard port")
parser.add_argument("--bit-changes",
                    help='JSON file {"PC1": {"2": ["YYYY-MM-DD HH:MM:SS", ...]}, ...} used INSTEAD of '
                         'the per-driver changes in app.py (simulate.py writes one)')
parser.add_argument("--bit-start", help="go-live date YYYY-MM-DD for drivers without their own bit change (default: first CSV day)")
parser.add_argument("--backtest", action="store_true",
                    help="print predicted vs real bit change for every recorded change, then exit")
parser.add_argument("--backtest-days", type=int, default=30,
                    help="days before each change to show in --backtest (default 30)")
parser.add_argument("--ignore-bit-changes", action="store_true",
                    help="ignore the per-driver bit changes in app.py BIT_CHANGE_DATES")
args = parser.parse_args()

# pc_key, client reader file, local client port, CSV folder, folder layout
# Ports 23xxx on purpose: the Line 4 replay uses 19001/19002/19101. On Windows
# a second program can bind the same port, and the dashboard then silently
# reads the OTHER line's data.
MACHINES = [
    ("PC1", "client_reader_L3screw1.py", 23001, args.screw1, "dated"),
    ("PC2", "client_reader_L3screw2.py", 23002, args.screw2, "dated"),
    ("PC3", "client_reader_L3cobot1.py", 23101, args.cobot1, "flat"),
    ("PC4", "client_reader_L3cobot2.py", 23102, args.cobot2, "flat"),
    ("PC5", "client_reader_L3cobot3.py", 23103, args.cobot3, "flat"),
]
ACTIVE = [m for m in MACHINES if m[3]]
if not ACTIVE:
    sys.exit("Give at least one folder, e.g. --cobot1 \"C:\\...\\CSVFile-Cobot1\"  (see python run_line3_replay.py -h)")

_RE_DATED_DIR = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_RE_FLAT_FILE = re.compile(r"^(\d{4})_(\d{2})_(\d{2})\.csv$")  # main day files; the Cobot readers add the _1 split files


def csv_days(folder: str, layout: str) -> list[str]:
    """Production days (YYYY-MM-DD) available in a folder."""
    days = []
    for name in os.listdir(folder):
        if layout == "dated":
            if _RE_DATED_DIR.match(name) and os.path.isfile(os.path.join(folder, name, f"{name}.csv")):
                days.append(name)
        else:
            m = _RE_FLAT_FILE.match(name)
            if m:
                days.append("-".join(m.groups()))
    return sorted(days)


def find_reader(filename: str) -> Path:
    for candidate in (HERE / filename, HERE / "client_reader" / filename):
        if candidate.exists():
            return candidate
    sys.exit(f"{filename} not found next to this script or in {HERE / 'client_reader'}")


def load_client(pc_key: str, filename: str, folder: str, layout: str):
    """Load one machine's real client_reader module and point it at the local folder."""
    path = find_reader(filename)
    spec = importlib.util.spec_from_file_location(f"client_{pc_key}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    folder = os.path.abspath(folder)
    if layout == "dated":
        # Screw readers search D:\MachineApp\vision\ScrewApp_*\Machine_Test\bin\Debug\CSVFile.
        # Replace only that lookup; date folder, row repair and JSON run unchanged.
        module.csv_roots = lambda: [Path(folder)]
    else:
        # Cobot readers use the module-level CSV_DIR at every request.
        module.CSV_DIR = folder
    module.PC_NAME = pc_key
    return module


def port_in_use(port: int) -> bool:
    """True if something already answers on 127.0.0.1:port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def start_server(flask_app, port: int):
    server = make_server("127.0.0.1", port, flask_app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# 0) ports must be free: another replay (e.g. Line 4) still running would
#    otherwise answer instead of these readers.
busy = [p for p in [m[2] for m in MACHINES] + [args.port] if port_in_use(p)]
if busy:
    sys.exit(f"Port(s) {busy} are already in use on this PC. Close the other replay / "
             f"dashboard window first (Ctrl+C there), or use --port for the dashboard.")

# 0b) check folders
all_days = []
for pc_key, _, _, folder, layout in ACTIVE:
    if not os.path.isdir(folder):
        sys.exit(f"{pc_key}: folder not found: {folder}")
    days = csv_days(folder, layout)
    if not days:
        example = "2026-07-01\\2026-07-01.csv" if layout == "dated" else "2026_07_01.csv"
        sys.exit(f"{pc_key}: no files like {example} in {folder}")
    all_days += days
first_day, last_day = min(all_days), max(all_days)

# One access-log line per CSV request would flood the console; show errors only.
logging.getLogger("werkzeug").setLevel(logging.ERROR)

# 1) the real client readers, one per machine
for pc_key, filename, port, folder, layout in ACTIVE:
    client = load_client(pc_key, filename, folder, layout)
    start_server(client.app, port)

# 2) the real dashboard, with machine URLs pointed at the local clients
import app as dash  # noqa: E402

for pc_key, _, port, folder, _ in MACHINES:
    # A machine without a folder points at a closed port -> shown as offline.
    dash.PC_BY_KEY[pc_key]["url"] = f"http://127.0.0.1:{port}/api/get_csv_by_date"
dash.REQUEST_TIMEOUT_SECONDS = 5

# Bit history start (go-live) date; keep replay snapshots separate.
bit_start = dash.normalize_to_dash_date(args.bit_start) if args.bit_start else first_day
dash.DEFAULT_BIT_CHANGE_DATE = bit_start
if args.bit_changes:
    recorded = json.loads(Path(args.bit_changes).read_text(encoding="utf-8"))
else:
    recorded = {} if args.ignore_bit_changes else {
        pc_key: {drv: value for drv, value in (dash.BIT_CHANGE_DATES.get(pc_key) or {}).items()
                 if drv != "default"}
        for pc_key, *_ in MACHINES
    }
# "default" -> replay go-live day; recorded per-driver changes stay as in app.py.
dash.BIT_CHANGE_DATES = {pc_key: {"default": bit_start, **recorded.get(pc_key, {})}
                         for pc_key, *_ in MACHINES}
dash.PUBLIC_SNAPSHOT_FILE = HERE / "line3_REPLAY_last_good_status.json"
dash.STATUS_LOG_FILE = HERE / "line3_REPLAY_status_log.json"
dash.BIT_CHANGES_FILE = None   # replay uses the settings above, not bit_changes.json


def warm_up():
    """Read the whole history once in the background, so the first page load is fast."""
    for pc_key, *_rest in ACTIVE:
        try:
            dash.calculate_bit_health(dash.PC_BY_KEY[pc_key], last_day)
        except Exception as exc:  # shown in the console, the page still works
            print(f"  warm-up {pc_key}: {exc}")
    print(f" History loaded ({first_day} .. {last_day}). The page is ready.")


def run_backtest():
    """Predicted vs real replacement for every recorded bit change in the CSV range."""
    import csv as _csv
    from datetime import datetime as _dt, timedelta as _td

    out_rows = []
    for pc_key, _f, _p, folder, _l in ACTIVE:
        pc = dash.PC_BY_KEY[pc_key]
        for drv, value in recorded.get(pc_key, {}).items():
            for change in sorted(dash._parse_bit_change(v) for v in dash._bit_change_values(value)):
                change_day, change_time = change
                if not (first_day < change_day <= last_day):
                    print(f"\n{pc['display']} driver {drv} changed {change_day} {change_time[:5]}: "
                          f"outside the CSV days {first_day}..{last_day}, skipped")
                    continue
                real = _dt.strptime(change_day, "%Y-%m-%d").date()
                start = max(_dt.strptime(first_day, "%Y-%m-%d").date(), real - _td(days=args.backtest_days))
                label = dash._driver_label(pc_key, drv)
                print("\n" + "-" * 104)
                print(f" {pc['display']} {label}: bit really changed {change_day} {change_time[:5]}")
                print(f" {'viewed day':<11}{'bit since':<12}{'count':>9}{'day NG':>8}{'trend NG':>9}"
                      f"{'life left':>11}  {'predicted':<11}{'vs real':>9}{'conf':>6}  {'alert':<8}status")
                d = start
                while d < real:
                    day = d.isoformat()
                    d += _td(days=1)
                    bh = dash.calculate_bit_health(pc, day)
                    b = next((x for x in bh.get("drivers", []) if str(x.get("driver_id")) == str(drv)), None)
                    if not b or not b.get("current_sample_count"):
                        continue  # no production that day
                    pred = b.get("predicted_replacement_date") or ""
                    diff = ((_dt.strptime(pred, "%Y-%m-%d").date() - real).days if pred else None)
                    conf = int(b.get("prediction_confidence") or 0)
                    low = conf < dash.BIT_PREDICTION_ALERT_MIN_CONFIDENCE
                    life = b.get("remaining_life")
                    # What the dashboard showed that day (NG-rate rules work at any
                    # confidence; life/date rules only at >= the minimum confidence).
                    sev, _why = dash._driver_severity(b)
                    level = dash.BIT_STATUS_MAP[sev]["level"]
                    b["risk_level"] = level
                    alert = {"normal": "Normal", "watch": "Watch", "attention": "Check",
                             "critical": "ACTION"}.get(level, level)
                    print(f" {day:<11}{b.get('installed_date',''):<12}{b.get('running_count',0):>9,}"
                          f"{b.get('today_ng_rate',0):>7.2f}%{(b.get('latest_smoothed_ng_rate') or 0):>8.2f}%"
                          f"{(f'{life:,}' if life is not None else '-'):>11}  {pred or '-':<11}"
                          f"{(f'{diff:+d} d' if diff is not None else '-'):>9}{conf:>5}%  {alert:<8}"
                          f"{b.get('prediction_status','')}"
                          f"{' (low conf: life/date not used for alerts)' if low and life else ''}")
                    out_rows.append({
                        "machine": pc["display"], "driver": drv, "real_change": f"{change_day} {change_time[:5]}".strip(),
                        "viewed_day": day, "bit_installed": b.get("installed_date", ""),
                        "running_count": b.get("running_count"), "day_ng_rate": b.get("today_ng_rate"),
                        "trend_ng_rate": b.get("latest_smoothed_ng_rate"), "remaining_life": life,
                        "predicted_replacement": pred, "predicted_minus_real_days": diff,
                        "confidence": conf, "status": b.get("prediction_status", ""),
                        "risk_level": b.get("risk_level", ""),
                    })
    if out_rows:
        path = HERE / "line3_backtest.csv"
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = _csv.DictWriter(f, fieldnames=list(out_rows[0]))
            w.writeheader()
            w.writerows(out_rows)
        print(f"\nSaved {len(out_rows)} rows to {path}")
        print("'vs real' = predicted replacement date minus the real change date "
              "(+3 d = predicted 3 days late, -3 d = 3 days early).")
        print("'alert'   = the bit's status on the dashboard that day "
              "(Watch = monitor, Check = engineering check, ACTION = replace bit soon).")
    else:
        print("\nNo recorded bit change inside the CSV days: nothing to back-test.")


if args.backtest:
    print(f" Back-test: bit history from {bit_start} for drivers without an earlier recorded change")
    run_backtest()
    sys.exit(0)


print("=" * 72)
print(" Line 3 CSV replay -> Line 3 dashboard")
for pc_key, filename, port, folder, layout in MACHINES:
    pc = dash.PC_BY_KEY[pc_key]
    if not folder:
        print(f"  {pc['display']:<8} (no folder given -> shown as offline)")
        continue
    days = csv_days(folder, layout)
    rules = []
    if pc.get("exclude_screws"):
        rules.append(f"exclude_screws={sorted(pc['exclude_screws'])}")
    if pc.get("count_rounds"):
        rules.append(f"輪數 in {sorted(pc['count_rounds'])}")
    if pc.get("count_programs"):
        rules.append(f"程序號 in {sorted(pc['count_programs'])}")
    print(f"  {pc['display']:<8} {filename:<27} :{port}")
    print(f"           {os.path.abspath(folder)}")
    print(f"           {len(days)} days {days[0]} .. {days[-1]}  {'  '.join(rules) or 'all rows'}")
print(f" Bit history starts : {bit_start}  (drivers without a recorded change)")
for pc_key, *_ in MACHINES:
    for drv, value in recorded.get(pc_key, {}).items():
        print(f"   bit change       : {dash.PC_BY_KEY[pc_key]['display']} driver {drv} -> {value}"
              + ("   (after the last CSV day: no data for the new bit yet)"
                 if min(dash._parse_bit_change(v)[0] for v in dash._bit_change_values(value)) > last_day
                 else ""))
print(f" Open               : http://127.0.0.1:{args.port}/?date={last_day}")
print(f"                      as the TV looked at a moment: /?date={last_day}&time=14:30")
print("                      (change ?date= to view another day)")
print(" Stop               : Ctrl+C")
print("=" * 72)

print(" Loading history in the background (about 1 minute for 3 months x 5 machines)...")
threading.Thread(target=warm_up, daemon=True).start()

try:
    dash.app.run(host="127.0.0.1", port=args.port, debug=False, threaded=True)
except KeyboardInterrupt:
    pass
