"""
Replay downloaded Line 4 CSV files through the REAL data path, on your own computer.

    CSV folders ──> the 3 real Line 4 client readers ──HTTP──> app.py (dashboard)
                    client_reader_L4screw1.py    (PC1, Screw1)
                    client_reader_L4screw2.py    (PC2, Screw2)
                    client_reader_L4sixscrew.py  (PC3, Six Screws)

Nothing is faked: each machine's own client_reader code reads the CSVs and
serves them over HTTP, and the dashboard calls them exactly like on the line.
Only the CSV location (machine D: drive -> your folder) and the IPs
(machine -> 127.0.0.1) are changed. Line 4 settings in app.py are used as-is
(index_base, exclude_screws, six-screw labels, thresholds).

Expected folder layouts (the same as on each machine):

    Screw1 / Screw2  (the "CSVFile" folder)
        CSVFile\\2026-09-01\\2026-09-01.csv
        CSVFile\\2026-09-02\\2026-09-02.csv  ...

    Six Screws  (the "SixScrewProgram" folder, flat)
        2026_09_01.csv
        2026_09_23.csv
        2026_09_23_1.csv   (split files are merged by the reader)  ...

Put this file in the dashboard folder, next to app.py. The client readers
can be next to it or in its client_reader\\ sub-folder. Then:

    python run_line4_replay.py --screw1 "C:\\...\\Screw1\\CSVFile"
                               --screw2 "C:\\...\\Screw2\\CSVFile"
                               --sixscrew "C:\\...\\CSVFile-SixScrew"

A machine can be left out: it then shows as "DATA CONNECTION ISSUE",
exactly as an offline machine would on the line.

Options:
    --port 5054               dashboard port (not 5044/5045: those are the live dashboards)
    --bit-start 2026-09-01    "go-live" day: drivers WITHOUT their own bit change in
                              app.py start their history here. Default: first CSV day.
    --ignore-bit-changes      also ignore the per-driver changes in app.py
    --bit-changes FILE        per-driver changes from a JSON file instead of app.py
    --backtest                no web page: for every recorded bit change,
                              print what the dashboard predicted on each of
                              the 30 days before it, compared with the real
                              change, and save line4_backtest.csv. Then exit.
    --backtest-days 30        how many days before each change to show

Open the address printed on screen (it includes ?date=<last CSV day>).
Stop with Ctrl+C.
"""
import argparse
import importlib.util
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

parser = argparse.ArgumentParser(description="Replay Line 4 CSVs into the Line 4 dashboard")
parser.add_argument("--screw1", help="Screw1 CSVFile folder (date sub-folders)")
parser.add_argument("--screw2", help="Screw2 CSVFile folder (date sub-folders)")
parser.add_argument("--sixscrew", help="Six Screws folder (flat YYYY_MM_DD.csv files)")
parser.add_argument("--port", type=int, default=5054, help="dashboard port")
parser.add_argument("--bit-start", help="go-live date YYYY-MM-DD for drivers without their own bit change (default: first CSV day)")
parser.add_argument("--backtest", action="store_true",
                    help="print predicted vs real bit change for every recorded change, then exit")
parser.add_argument("--backtest-days", type=int, default=30,
                    help="days before each change to show in --backtest (default 30)")
parser.add_argument("--ignore-bit-changes", action="store_true",
                    help="ignore the per-driver bit changes in app.py BIT_CHANGE_DATES")
parser.add_argument("--bit-changes",
                    help='JSON file {"PC1": {"1": ["YYYY-MM-DD HH:MM:SS", ...]}, ...} used INSTEAD of '
                         'the per-driver changes in app.py (simulate.py writes one)')
args = parser.parse_args()

# pc_key, client reader file, local client port, CSV folder, folder layout
# Ports 24xxx on purpose (not the real 9001/9101): a second program bound to the
# same port would make the dashboard silently read ANOTHER line's data.
MACHINES = [
    ("PC1", "client_reader_L4screw1.py", 24001, args.screw1, "dated"),
    ("PC2", "client_reader_L4screw2.py", 24002, args.screw2, "dated"),
    ("PC3", "client_reader_L4sixscrew.py", 24101, args.sixscrew, "flat"),
]
ACTIVE = [m for m in MACHINES if m[3]]
if not ACTIVE:
    sys.exit("Give at least one folder, e.g. --sixscrew \"C:\\...\\CSVFile-SixScrew\"  (see python run_line4_replay.py -h)")

_RE_DATED_DIR = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_RE_FLAT_FILE = re.compile(r"^(\d{4})_(\d{2})_(\d{2})\.csv$")  # main day files; the Six Screws reader adds the _1 split files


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
        # The Six Screws reader uses the module-level CSV_DIR at every request.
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


# 0) ports must be free: another replay (e.g. Line 3) still running would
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
    import json as _json
    recorded = _json.loads(Path(args.bit_changes).read_text(encoding="utf-8"))
else:
    recorded = {} if args.ignore_bit_changes else {
        pc_key: {drv: value for drv, value in (dash.BIT_CHANGE_DATES.get(pc_key) or {}).items()
                 if drv != "default"}
        for pc_key, *_ in MACHINES
    }
# "default" -> replay go-live day; recorded per-driver changes stay as in app.py.
dash.BIT_CHANGE_DATES = {pc_key: {"default": bit_start, **recorded.get(pc_key, {})}
                         for pc_key, *_ in MACHINES}
dash.PUBLIC_SNAPSHOT_FILE = HERE / "line4_REPLAY_last_good_status.json"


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
        path = HERE / "line4_backtest.csv"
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
print(" Line 4 CSV replay -> Line 4 dashboard")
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
print("                      (change ?date= to view another day)")
print(" Stop               : Ctrl+C")
print("=" * 72)

print(" Loading history in the background (about 1 minute for 3 months x 3 machines)...")
threading.Thread(target=warm_up, daemon=True).start()

try:
    dash.app.run(host="127.0.0.1", port=args.port, debug=False, threaded=True)
except KeyboardInterrupt:
    pass
