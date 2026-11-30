# client_reader_L4screw1.py  —  Line 4 Screw1 CSV reader (runs on <Screw1 IP>)
#
# Serves the machine's daily screw CSV to the Line 4 dashboard (app.py):
#     GET /api/get_csv_by_date?date=2026-10-01     (also 2026_10_01, 2026/10/01, 20261001)
#     GET /health
#     GET /api/list_dates                           (which daily files exist, in which software folder)
#
# Based on the original client_reader.py on Screw1. Same URL and JSON format, so
# the dashboard needs no change. What is different:
#   1. History survives a software update. The machine software lives in
#      D:\MachineApp\vision\ScrewApp_YYYYMMDD\...; a new version creates a new folder
#      and new days are written there. The old reader only looked in the
#      NEWEST folder, so every day before the update disappeared from the
#      dashboard (and from the bit-life prediction history). This version
#      looks in every ScrewApp_* folder, newest first.
#   2. Both date formats work (2026-10-01 and 2026_10_01). The old reader
#      returned HTTP 400 for 2026_10_01.
#   3. Today's file is being written while we read it: retry if Windows has
#      it locked, drop a half-written last line, and return HTTP 503
#      "retryable" on a read failure (the old reader answered "no file").
#   4. Rows broken by the barcode scanner are repaired instead of shifted:
#      an unread SN is written as ER,LON,23 (unquoted commas, sometimes with a
#      bare CR), which pushed every column to the wrong place. The SN is joined
#      back, so the row keeps its real result/torque and the dashboard sees
#      PCB板SN = "ER,LON,23". Scanner status lines with too few columns are
#      dropped. Encoding fallback utf-8-sig -> cp950 -> gbk.
#   5. Same-day split files (2026-10-01_1.csv in the same date folder) are
#      merged and sorted by 时间, same as the Cobot readers. None seen so far.
#
# ====== CONFIG ======
#   Machine  PC_NAME  IP            PORT  CSV location
#   Screw1   PC1      <Screw1 IP>  9001  D:\MachineApp\vision\ScrewApp_YYYYMMDD\...
#   Screw2   PC2      <Screw2 IP>  9001  D:\MachineApp\vision\ScrewApp_YYYYMMDD\Machine_Test\bin\Debug\CSVFile\YYYY-MM-DD\YYYY-MM-DD.csv
PC_NAME = "PC1"                         # Screw1
TOP_PARENT = "D:\\MachineApp\\vision\\"           # folder that holds the software folders (Line 4)
TOP_PREFIX = "ScrewApp_"       # + YYYYMMDD
CSV_REL = r"Machine_Test\bin\Debug\CSVFile"
PORT = 9001
# ====================

import csv
import io
import os
import re
import time
from datetime import date
from pathlib import Path

from flask import Flask, jsonify, make_response, request

PC_NAME = os.getenv("PC_NAME", PC_NAME)
TOP_PARENT = os.getenv("TOP_PARENT", TOP_PARENT)
TOP_PREFIX = os.getenv("TOP_PREFIX", TOP_PREFIX)
CSV_REL = os.getenv("CSV_REL", CSV_REL)
PORT = int(os.getenv("PORT", PORT))

ENCODINGS = ("utf-8-sig", "utf-8", "cp950", "gbk")
READ_RETRIES = 3
READ_RETRY_WAIT_SECONDS = 0.4
TIME_COLUMN_CANDIDATES = ("时间", "時間", "Time", "time")
TOP_RE = re.compile(rf"^{re.escape(TOP_PREFIX)}(\d{{8}})$")

app = Flask(__name__)


def normalize_date(date_str: str):
    """Any accepted input -> '2026-10-01'. Returns None if it is not a date."""
    s = (date_str or "").strip()
    m = re.fullmatch(r"(\d{4})[-_/](\d{2})[-_/](\d{2})", s) or re.fullmatch(r"(\d{4})(\d{2})(\d{2})", s)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else None


def csv_roots() -> list[Path]:
    """CSVFile folders of every software version, newest first."""
    parent = Path(TOP_PARENT)
    if not parent.is_dir():
        return []
    found = []
    for p in parent.iterdir():
        m = TOP_RE.match(p.name)
        if m and p.is_dir():
            found.append((m.group(1), p / CSV_REL))
    return [root for _, root in sorted(found, reverse=True) if root.is_dir()]


def software_folder_of(path: Path) -> str:
    """Name of the ScrewApp_YYYYMMDD folder that contains `path` ("" if none)."""
    for parent in (path, *path.parents):
        if TOP_RE.match(parent.name):
            return parent.name
    return ""


def files_for_date(date_dash: str) -> list[Path]:
    """
    <root>\\YYYY-MM-DD\\YYYY-MM-DD.csv (+ YYYY-MM-DD_1.csv ...), taken from the
    newest software folder that has this date.
    """
    split_re = re.compile(rf"^{re.escape(date_dash)}_(\d+)\.csv$", re.IGNORECASE)
    for root in csv_roots():
        folder = root / date_dash
        if not folder.is_dir():
            continue
        main = folder / f"{date_dash}.csv"
        splits = sorted(
            (int(m.group(1)), p) for p in folder.iterdir() if (m := split_re.match(p.name))
        )
        files = ([main] if main.exists() else []) + [p for _, p in splits]
        if files:
            return files
    return []


def read_bytes_with_retry(path: Path) -> bytes:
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


SN_COLUMN_CANDIDATES = ("PCB板SN", "PCB SN", "SN")


def parse_csv_text(text: str) -> list[dict]:
    """
    Robust parse for the screw-machine CSV.

    The barcode scanner's reply is written into PCB板SN without quotes, so
    a failed read breaks the row:
      - "ER,LON,23" adds 2 extra commas -> 14 fields instead of 12
      - "ER,LOFF,23<CR>ER,LON,23" also puts a bare CR (not CRLF) in the row
      - "ABC1234567890XY:00:100%:46:16/16:..." appends scanner diagnostics
    Records really end with CRLF, so a bare CR inside a record is removed,
    the extra fields in the SN slot are joined back together, and anything
    after the first ":" in the SN is cut off. Rows with too few fields
    (scanner status lines like "17:00:04,ShieldCode,ER,LOFF,23") are dropped.
    The dashboard sees unreadable boards as PCB板SN starting with "ER".
    """
    # Last record still being written (no line break yet) -> leave it for the next poll.
    if text and not text.endswith("\n"):
        cut = text.rfind("\n")
        text = text[: cut + 1] if cut >= 0 else ""
    records = [r.replace("\r", "") for r in re.split(r"\r?\n", text)]
    if not records or not records[0].strip():
        return []
    header = [h.strip() for h in next(csv.reader([records[0]]))]
    while header and header[-1] == "":
        header.pop()
    n = len(header)
    sn_idx = next((header.index(c) for c in SN_COLUMN_CANDIDATES if c in header), None)

    rows = []
    for rec in records[1:]:
        if not rec.strip():
            continue
        fields = next(csv.reader([rec]))
        while len(fields) > n and fields[-1] == "":
            fields.pop()
        if len(fields) > n and sn_idx is not None:
            tail = n - sn_idx - 1  # fields after the SN column
            fields = fields[:sn_idx] + [",".join(fields[sn_idx:len(fields) - tail])] + fields[len(fields) - tail:]
        if len(fields) != n:
            continue
        row = {k: v.strip() for k, v in zip(header, fields)}
        if sn_idx is not None and ":" in row[header[sn_idx]]:
            row[header[sn_idx]] = row[header[sn_idx]].split(":", 1)[0]
        rows.append(row)
    return rows


def read_csv_rows(path: Path) -> tuple[list[dict], str]:
    text, enc = decode(read_bytes_with_retry(path))
    return parse_csv_text(text), enc


def _time_sort_key(row: dict):
    for col in TIME_COLUMN_CANDIDATES:
        parts = re.findall(r"\d+", row.get(col) or "")
        if len(parts) >= 2:
            return tuple(int(x) for x in parts[:3])
    return (99, 99, 99)


def read_day(date_dash: str):
    files = files_for_date(date_dash)
    if not files:
        return None, [], ""
    chunks, encodings = [], set()
    for path in files:
        rows, enc = read_csv_rows(path)
        chunks.append(rows)
        encodings.add(enc)
    if len(chunks) == 1:
        merged = chunks[0]
    else:
        columns = list(dict.fromkeys(k for rows in chunks for r in rows[:1] for k in r))
        merged = [{c: r.get(c, "") for c in columns} for rows in chunks for r in rows]
        merged.sort(key=_time_sort_key)
    return merged, files, "/".join(sorted(encodings))


def no_cache_json(payload: dict, status: int = 200):
    resp = make_response(jsonify(payload), status)
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp


@app.route("/api/get_csv_by_date", methods=["GET"])
def api_get_csv_by_date():
    date_str = (request.args.get("date") or date.today().strftime("%Y-%m-%d")).strip()
    date_dash = normalize_date(date_str)
    if not date_dash:
        return no_cache_json({"pc_id": PC_NAME, "date": date_str, "exists": False, "rows": [],
                              "error": "invalid date, use YYYY-MM-DD"}, 400)
    if not csv_roots():
        # Reachable but the software folder is missing: "no data", not "offline".
        return no_cache_json({"pc_id": PC_NAME, "date": date_str, "exists": False, "rows": [],
                              "error": f"no {TOP_PREFIX}YYYYMMDD\\{CSV_REL} folder under {TOP_PARENT}"}, 200)
    try:
        rows, files, enc = read_day(date_dash)
    except Exception as exc:
        return no_cache_json({"pc_id": PC_NAME, "date": date_str, "exists": False, "rows": [],
                              "retryable": True, "error": f"read error: {exc}"}, 503)
    if rows is None:
        return no_cache_json({"pc_id": PC_NAME, "date": date_str, "exists": False, "rows": [],
                              "error": f"file not found: {date_dash}\\{date_dash}.csv"}, 200)
    return no_cache_json({
        "pc_id": PC_NAME,
        "date": date_str,
        "exists": True,
        "csv_file": files[0].name,
        "csv_files": [p.name for p in files],
        "software_folder": software_folder_of(files[0]),
        "encoding": enc,
        "row_count": len(rows),
        "rows": rows,
    })


@app.route("/api/list_dates", methods=["GET"])
def api_list_dates():
    out = {}
    for root in csv_roots():
        top = software_folder_of(root) or str(root)
        out[top] = sorted(p.name for p in root.iterdir()
                          if p.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.name))
    return no_cache_json({"pc_id": PC_NAME, "software_folders": out,
                          "count": len({d for v in out.values() for d in v})})


@app.route("/health", methods=["GET"])
def health():
    roots = csv_roots()
    newest = None
    if roots:
        folders = [p for p in roots[0].iterdir() if p.is_dir()]
        if folders:
            f = max(folders, key=lambda p: p.stat().st_mtime)
            newest = {"folder": f.name,
                      "modified": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(f.stat().st_mtime))}
    return no_cache_json({"ok": bool(roots), "pc_id": PC_NAME, "port": PORT,
                          "csv_roots": [str(r) for r in roots], "newest_date_folder": newest})


if __name__ == "__main__":
    print(f"[{PC_NAME}] serving {TOP_PARENT}{TOP_PREFIX}*\\{CSV_REL} on port {PORT}")
    app.run(host="0.0.0.0", port=PORT, debug=False, threaded=True)
