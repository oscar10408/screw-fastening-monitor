# client_reader_L3cobot2.py  —  Line 3 Cobot2 CSV reader (runs on <Cobot2 IP>)
#
# Serves the machine's daily screw CSV to the Line 3 dashboard (app.py):
#     GET /api/get_csv_by_date?date=2026-10-01     (also 2026_10_01, 2026/10/01, 20261001)
#     GET /health
#     GET /api/list_dates                           (which daily files exist)
#
# Based on the original client_reader.py. Same URL and JSON format, so the
# dashboard needs no change. What is different:
#   1. debug=False. debug=True on host 0.0.0.0 exposes the Werkzeug debugger
#      to the whole network (anyone can run Python on this PC) and starts the
#      server twice because of the auto-reloader.
#   2. Today's file is being written by the machine while we read it. The file
#      is copied to memory first and retried if Windows has it locked, and a
#      half-written last line is dropped. A read failure returns HTTP 503 with
#      "retryable": true instead of a crash.
#   3. Encoding fallback: utf-8-sig -> utf-8 -> cp950 -> gbk.
#   4. Same-day split files are merged. After a software restart the machine
#      writes to 2026_07_02_1.csv (header "SN" instead of "PCB板SN"). Those
#      rows are renamed to the main header, merged with 2026_07_02.csv and
#      sorted by 時間, so each row still follows its own board's SN row.
#      (Cobot3 2026_07_02: main file 12 rows, _1 file 700 rows = most of
#      that day.) Merged file names are listed in "csv_files".
#   5. Fixed: the original CSV_DIR was r"`D:\...版`" (backticks inside the
#      string), so the path never existed and every day returned "file not found".
#   6. Settings are in one block below (the .bat files do not set environment
#      variables, so in practice the defaults are what runs).
#
# ====== CONFIG: change these 4 lines per machine ======
#   Machine  PC_NAME  IP            PORT  CSV_DIR (D:\MachineApp_Logs\ScrewResult\...)
#   Cobot1   PC3      <Cobot1 IP>  9101  Cobot1Program
#   Cobot2   PC4      <Cobot2 IP>  9102  Cobot2Program
#   Cobot3   PC5      <Cobot3 IP>  9103  Cobot3Program
PC_NAME = "PC4"                                                   # Cobot2
CSV_DIR = r"D:\MachineApp_Logs\ScrewResult\Cobot2Program"    # no ` quotes around the path
PORT = 9102
FILENAME_TEMPLATE = "{date}.csv"                                  # {date} = 2026_10_01
# =======================================================

import csv
import io
import os
import re
import time
from pathlib import Path

from flask import Flask, jsonify, make_response, request

# Environment variables still override the block above (optional).
PC_NAME = os.getenv("PC_NAME", PC_NAME)
CSV_DIR = os.getenv("CSV_DIR", CSV_DIR)
PORT = int(os.getenv("PORT", PORT))
FILENAME_TEMPLATE = os.getenv("FILENAME_TEMPLATE", FILENAME_TEMPLATE)

ENCODINGS = ("utf-8-sig", "utf-8", "cp950", "gbk")
READ_RETRIES = 3
READ_RETRY_WAIT_SECONDS = 0.4

app = Flask(__name__)


def normalize_date(date_str: str):
    """Any accepted input -> '2026_10_01'. Returns None if it is not a date."""
    s = (date_str or "").strip()
    m = re.fullmatch(r"(\d{4})[-_/](\d{2})[-_/](\d{2})", s) or re.fullmatch(r"(\d{4})(\d{2})(\d{2})", s)
    return f"{m.group(1)}_{m.group(2)}_{m.group(3)}" if m else None


def csv_path_for_date(date_key: str) -> Path:
    return Path(CSV_DIR) / FILENAME_TEMPLATE.format(date=date_key)


def split_files_for_date(date_key: str) -> list[Path]:
    """2026_07_02_1.csv, 2026_07_02_2.csv ... in number order."""
    folder = Path(CSV_DIR)
    if not folder.is_dir():
        return []
    pattern = re.compile(rf"^{re.escape(date_key)}_(\d+)\.csv$", re.IGNORECASE)
    found = [(int(m.group(1)), p) for p in folder.iterdir() if (m := pattern.match(p.name))]
    return [p for _, p in sorted(found)]


# Split files use "SN" for the board serial; the main file uses "PCB板SN".
HEADER_ALIASES = {"SN": "PCB板SN"}
TIME_COLUMN_CANDIDATES = ("時間", "时间", "Time", "time")


def _time_sort_key(row: dict):
    for col in TIME_COLUMN_CANDIDATES:
        value = row.get(col)
        if value:
            parts = re.findall(r"\d+", value)
            if len(parts) >= 2:
                return tuple(int(x) for x in parts[:3])
    return (99, 99, 99)  # no time: keep at the end


def read_bytes_with_retry(path: Path) -> bytes:
    """The machine may hold today's file open; retry a few times."""
    last_error = None
    for attempt in range(READ_RETRIES):
        try:
            with open(path, "rb") as f:
                return f.read()
        except PermissionError as exc:
            last_error = exc
            time.sleep(READ_RETRY_WAIT_SECONDS * (attempt + 1))
    raise last_error


def decode(raw: bytes) -> tuple[str, str]:
    for enc in ENCODINGS:
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8 (with replacements)"


def read_csv_rows(path: Path) -> tuple[list[dict], str]:
    raw = read_bytes_with_retry(path)
    text, enc = decode(raw)
    # Last line still being written (no line break yet) -> leave it for the next poll.
    if text and not text.endswith(("\n", "\r")):
        cut = max(text.rfind("\n"), text.rfind("\r"))
        text = text[: cut + 1] if cut >= 0 else ""
    reader = csv.DictReader(io.StringIO(text, newline=""))
    rows = []
    for r in reader:
        # Skip blank lines, rows with extra columns (None key) and rows with
        # missing columns (None value: half-written or machine status lines).
        if None in r or None in r.values() or not any((v or "").strip() for v in r.values()):
            continue
        rows.append({k.strip(): (v or "").strip() for k, v in r.items()})
    return rows, enc


def read_day(date_key: str):
    """Main file + split files for one day -> (rows, file names, encoding)."""
    files = [p for p in [csv_path_for_date(date_key)] if p.exists()] + split_files_for_date(date_key)
    if not files:
        return None, [], ""
    all_rows, encodings = [], set()
    for path in files:
        rows, enc = read_csv_rows(path)
        encodings.add(enc)
        for r in rows:
            for alias, main in HEADER_ALIASES.items():
                if alias in r and main not in r:
                    r[main] = r.pop(alias)
        all_rows.append(rows)
    if len(all_rows) == 1:
        merged = all_rows[0]
    else:
        # Same column set for every row (missing columns -> "").
        columns = list(dict.fromkeys(k for rows in all_rows for r in rows[:1] for k in r))
        merged = [{c: r.get(c, "") for c in columns} for rows in all_rows for r in rows]
        merged.sort(key=_time_sort_key)  # stable: same-second rows keep file order
    return merged, [p.name for p in files], "/".join(sorted(encodings))


def no_cache_json(payload: dict, status: int = 200):
    resp = make_response(jsonify(payload), status)
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp


@app.route("/api/get_csv_by_date", methods=["GET"])
def api_get_csv_by_date():
    date_str = request.args.get("date", "").strip()
    date_key = normalize_date(date_str)
    if not date_key:
        # 400 only for a bad request. A valid date with no file is 200 + exists False,
        # which the dashboard shows as "no production" (not "machine offline").
        return no_cache_json({"pc_id": PC_NAME, "date": date_str, "exists": False, "rows": [],
                              "error": "invalid or missing date, use YYYY-MM-DD"}, 400)

    try:
        rows, files, enc = read_day(date_key)
    except Exception as exc:  # locked too long, disk error, ...
        return no_cache_json({"pc_id": PC_NAME, "date": date_str, "exists": False, "rows": [],
                              "retryable": True, "error": f"read error: {exc}"}, 503)

    if rows is None:
        return no_cache_json({"pc_id": PC_NAME, "date": date_str, "exists": False, "rows": [],
                              "error": f"file not found: {csv_path_for_date(date_key)}"}, 200)

    return no_cache_json({
        "pc_id": PC_NAME,
        "date": date_str,
        "exists": True,
        "csv_file": files[0],
        "csv_files": files,
        "encoding": enc,
        "row_count": len(rows),
        "rows": rows,
    })


@app.route("/api/list_dates", methods=["GET"])
def api_list_dates():
    folder = Path(CSV_DIR)
    if not folder.is_dir():
        return no_cache_json({"pc_id": PC_NAME, "error": f"CSV_DIR not found: {folder}"}, 500)
    names = sorted(p.name for p in folder.glob("*.csv"))
    dates = sorted({n[:10] for n in names if re.match(r"^\d{4}_\d{2}_\d{2}", n)})
    return no_cache_json({"pc_id": PC_NAME, "count": len(dates), "dates": dates,
                          "split_files": [n for n in names if re.match(r"^\d{4}_\d{2}_\d{2}_\d+\.csv$", n)]})


@app.route("/health", methods=["GET"])
def health():
    folder = Path(CSV_DIR)
    newest = None
    if folder.is_dir():
        files = list(folder.glob("*.csv"))
        if files:
            f = max(files, key=lambda p: p.stat().st_mtime)
            newest = {"file": f.name, "modified": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(f.stat().st_mtime))}
    return no_cache_json({"ok": folder.is_dir(), "pc_id": PC_NAME, "csv_dir": str(folder),
                          "port": PORT, "newest_csv": newest})


if __name__ == "__main__":
    print(f"[{PC_NAME}] serving {CSV_DIR} on port {PORT}")
    app.run(host="0.0.0.0", port=PORT, debug=False, threaded=True)
