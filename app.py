r"""
Line 3 Pass Rate Monitor: screw-fastening line with 2 screw gantries + 3 cobots

Machines (5), one client reader per machine PC (client_reader/):
- Screw1   PC1   <Screw1 IP>:9001   (D:\MachineApp\vision\ScrewApp_*)
- Screw2   PC2   <Screw2 IP>:9001   (same layout as Screw1)
- Cobot1   PC3   <Cobot1 IP>:9101   left heat sink  L1-L6
- Cobot2   PC4   <Cobot2 IP>:9102   right heat sink R1-R6
- Cobot3   PC5   <Cobot3 IP>:9103   upper screws    U1-U4

Features:
- Full-color status cards + circular fasten pass-rate gauges
- LATEST PRODUCTION line summary
- Bit-life prediction for every screwdriver (電批), per-driver thresholds
- Planned replacement by screw count + fast failure detection
- Bit Prediction Method tab + Engineering Analysis tab
- Auto refresh every 30 s, historical and saved-snapshot fallback

Smart-factory Line Status (TV, 1920x1080, scales to any screen):
- 3D line view with one card per station (production-day pass rate,
  NG, boards in the last 60 min), shift pills, line pass rate vs yesterday
- Tap a station: screw map of the board with each screw's NG rate
- Shift throughput: actual UPH (boards / planned hours) and run rate
  (boards / running hours), running time %, shift progress vs UPH_TARGET,
  boards per hour with each station's NG % line (grey when normal)
- Predictive-maintenance column built from the bit-life prediction
- Engineering tab: per-shift table + production events (stops, NG hours,
  bit changes, status changes, bit alarms) from /api/line_events
- Settings: SHIFTS, BREAK_WINDOWS, UPH_TARGET, STOP_GAP_MIN, LINE_FLOW,
  OUTPUT_PC (search "PRODUCTION: shifts")
- Review / replay: /?date=2026-11-03&time=14:32  (&shift=2)

CONFIG:
  - PC_CONFIG: ports, date format, index base, positions to skip,
    pre-run rounds (Cobot1/2) and positioning programs (Screw2)
  - Machine URLs: set SCREW1_URL / SCREW2_URL / COBOT1_URL / COBOT2_URL /
    COBOT3_URL environment variables (the defaults are placeholder addresses)
  - NG_THRESHOLDS, BIT_REPLACE_AT_SCREWS, BIT_SHORT_TERM_NG_LIMIT: example
    values per driver (tuned to simulate.py); re-derive them from your own
    production data
  - DEFAULT_BIT_CHANGE_DATE / bit_changes.json: set to the real dates
  Helper: /api/probe?pc=PC1&date=YYYY-MM-DD  shows one machine/day's raw
  columns, positions, drivers, rounds and programs (no filtering).

Folder layout (copy the whole folder when deploying):
    line3_dashboard/
    ├── app.py
    ├── templates/
    │   └── line_display.html
    └── static/
        ├── dashboard.css
        ├── dashboard.js
        ├── scene.js
        ├── screwmap.js
        └── fonts/        (bundled, no internet needed)

Run:
    pip install flask requests
    python app.py

Open:
    http://<server-ip>:5053/

Demo without machines: python simulate.py --live
"""

import os
import re
import json
import threading
import time
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from collections import defaultdict, Counter, OrderedDict

import requests
from flask import Flask, jsonify, request, render_template

# Folder that holds this file; templates/ and static/ live next to it.
BASE_DIR = Path(__file__).resolve().parent

app = Flask(__name__)

# =========================================================
# CONFIG
# =========================================================
LINE_NAME = "Line 3"

# Every machine runs a client reader (client_reader/ folder) that answers
#     GET <url>?date=<date>   ->  {"exists": true, "rows": [...]}
# fetch_from_pc() tries `date_style` first and falls back to the other format
# (YYYY-MM-DD <-> YYYY_MM_DD); the Line 3 readers accept both anyway.
#
# Per-machine options:
#   index_base      "zero": 螺丝序号 starts at 0 (shown +1), "one": starts at 1
#   label_prefix    position name: "S1-" -> S1-1 ..., "L" -> L1 ... L6
#   exclude_screws  RAW CSV positions that are not real tightenings
#   count_programs  keep only rows whose 程序號 is in this set (None = all)
#   count_rounds    keep only rows whose 輪數 is in this set   (None = all)
#   sn_fill_down    True: only a board's first row has PCB板SN (Cobots), so the
#                   SN is copied down. False: every row has its own SN (Screws).
#
# Unreadable board SNs ("ER,LON,23", "Disable", ...) are treated as unknown,
# see is_valid_board_sn(). The rows still count for pass rate / bit life.
PC_CONFIG = [
    {
        # D:\MachineApp\vision\ScrewApp_*\...\CSVFile\YYYY-MM-DD\YYYY-MM-DD.csv, client_reader_L3screw1.py
        # Drivers: 2 = S1-1..4 (+S1-13 on some boards), 4 = S1-5..8, 3 = S1-11..12
        "pc_key": "PC1",
        "display": "Screw1",
        "url": os.getenv("SCREW1_URL", "http://192.0.2.81:9001/api/get_csv_by_date"),
        "group": "A",
        "date_style": "dash",
        "index_base": "zero",
        "label_prefix": "S1-",
        "kind": "screw",               # drawn as a screw gantry on the TV
        # Raw 8, 9 = 程序號 5: positioning step (torque ~9, never NG).
        "exclude_screws": {8, 9},
        "count_programs": None,
        "count_rounds": None,
        "sn_fill_down": False,
    },
    {
        # Same folder layout as Screw1, client_reader_L3screw2.py
        # Drivers: 2 = raw 0-7, 4 = raw 8-15
        "pc_key": "PC2",
        "display": "Screw2",
        "url": os.getenv("SCREW2_URL", "http://192.0.2.82:9001/api/get_csv_by_date"),
        "group": "A",
        "date_style": "dash",
        "index_base": "zero",
        "label_prefix": "S2-",
        "kind": "screw",
        # Only 程序號 1 is a real tightening. 程序號 0 = positioning step on raw
        # 0, 1, 5, 8, 9, 13 (never NG; torque 0 on driver 2 but ~18 on driver 4,
        # so a "torque == 0" rule would miss 8, 9, 13). exclude_screws is the
        # same list as a fallback if 程序號 is ever missing.
        "exclude_screws": {0, 1, 5, 8, 9, 13},
        "count_programs": {"1"},
        "count_rounds": None,
        "sn_fill_down": False,
    },
    {
        # D:\MachineApp_Logs\ScrewResult\Cobot1Program, client_reader_L3cobot1.py
        "pc_key": "PC3",
        "display": "Cobot1",
        "url": os.getenv("COBOT1_URL", "http://192.0.2.83:9101/api/get_csv_by_date"),
        "group": "B",
        "date_style": "underscore",
        "index_base": "one",
        "label_prefix": "L",           # left heat sink L1-L6
        "kind": "cobot",               # drawn as a robot arm on the TV
        "exclude_screws": set(),
        "count_programs": None,
        # Every screw is logged twice: 輪數 1 = pre-run (torque 0, never NG),
        # 輪數 2 = the real tightening. Counting both would halve the NG rate.
        "count_rounds": {"2"},
        "sn_fill_down": True,
    },
    {
        # D:\MachineApp_Logs\ScrewResult\Cobot2Program, client_reader_L3cobot2.py
        "pc_key": "PC4",
        "display": "Cobot2",
        "url": os.getenv("COBOT2_URL", "http://192.0.2.84:9102/api/get_csv_by_date"),
        "group": "B",
        "date_style": "underscore",
        "index_base": "one",
        "label_prefix": "R",           # right heat sink R1-R6
        "kind": "cobot",               # drawn as a robot arm on the TV
        "exclude_screws": set(),
        "count_programs": None,
        "count_rounds": {"2"},         # same two-round logging as Cobot1
        "sn_fill_down": True,
    },
    {
        # D:\MachineApp_Logs\ScrewResult\Cobot3Program, client_reader_L3cobot3.py
        "pc_key": "PC5",
        "display": "Cobot3",
        "url": os.getenv("COBOT3_URL", "http://192.0.2.85:9103/api/get_csv_by_date"),
        "group": "B",
        "date_style": "underscore",
        "index_base": "one",
        "label_prefix": "U",           # upper screws U1-U4
        "kind": "cobot",               # drawn as a robot arm on the TV
        "exclude_screws": set(),
        "count_programs": None,
        # Cobot3 has NO pre-run: every row is 輪數 1 and a real tightening.
        # Do not copy the Cobot1/2 rule here.
        "count_rounds": None,
        "sn_fill_down": True,
    },
]

PC_LABEL = {x["pc_key"]: x["display"] for x in PC_CONFIG}
PC_BY_KEY = {x["pc_key"]: x for x in PC_CONFIG}

# =========================================================
# SCREW MAP: where each screw sits on the board (Line Status -> tap a machine)
# =========================================================
# One coordinate system for every station: a stylized dual-socket server
# board, 765 x 634 units (illustrative layout, not a real product drawing).
# The board itself is drawn by static/screwmap.js, so every station looks
# the same.
#
#   stage   "socket"   = bare CPU sockets (Screw1, Screw2)
#           "heatsink" = heat sinks installed (Cobot1-3)
#   view    [x, y, w, h] part of the board shown for this machine
#   screws  logical screw index -> (x, y, label side "l" | "r" | "t" | "b")
#           The index is the same number as in the screw label (S1-12 = 12,
#           L3 = 3). Positions not listed here are not drawn.
# A machine without an entry here is not clickable on the Line Status page.
SCREW_MAP = {
    "PC1": {   # Screw1: socket bolster screws, connector block, one board screw
        "stage": "socket",
        "view": [-30, -30, 825, 694],
        "screws": {
            1: (135, 198, "l"), 4: (243, 198, "r"), 3: (135, 380, "l"), 2: (243, 380, "r"),
            5: (521, 198, "l"), 8: (628, 198, "r"), 7: (521, 380, "l"), 6: (628, 380, "r"),
            11: (580, 40, "l"), 12: (668, 14, "r"),
            13: (318, 563, "r"),
        },
    },
    "PC2": {   # Screw2: memory-side connectors above and below each socket
        "stage": "socket",
        "view": [-30, -30, 825, 694],
        "screws": {
            5: (81, 145, "l"), 4: (190, 120, "t"), 3: (298, 144, "t"),
            7: (155, 433, "l"), 8: (223, 433, "r"),
            13: (462, 141, "t"), 12: (571, 116, "t"), 11: (681, 141, "r"),
            15: (540, 431, "l"), 16: (606, 431, "r"),
        },
    },
    "PC3": {   # Cobot1: left heat sink, numbers as printed on the heat sink
        "stage": "heatsink",
        "view": [-70, 110, 500, 350],
        "screws": {
            3: (113, 204, "l"), 5: (253, 204, "r"), 1: (106, 295, "l"),
            2: (270, 296, "r"), 6: (123, 376, "l"), 4: (261, 380, "r"),
        },
    },
    "PC4": {   # Cobot2: right heat sink, same numbering
        "stage": "heatsink",
        "view": [316, 110, 500, 350],
        "screws": {
            3: (499, 204, "l"), 5: (639, 204, "r"), 1: (492, 295, "l"),
            2: (656, 296, "r"), 6: (509, 376, "l"), 4: (647, 380, "r"),
        },
    },
    "PC5": {   # Cobot3: four screws along the top edge, U1-U4 left to right
        "stage": "heatsink",
        "view": [-30, -40, 825, 330],
        "screws": {1: (109, 58, "b"), 2: (246, 58, "b"), 3: (514, 58, "b"), 4: (664, 58, "b")},
    },
}
# Colour bands for a screw's NG rate, the same for every machine (percent).
# Upper limit of each band; the last band is everything above.
SCREW_NG_BANDS = [1.0, 3.0, 5.0, 10.0]
SCREW_HOURLY_MIN_TIGHTENS = 10   # an hour's NG % per screw needs this many tightens

# Public dashboard fallback behavior (same approach as Line 3)
PUBLIC_FALLBACK_DAYS = 2  # today -> yesterday -> day before yesterday
PUBLIC_LATEST_LOOKBACK_DAYS = 14
PUBLIC_MIN_TIGHTEN_TOTAL = 80
REQUEST_TIMEOUT_SECONDS = 15

# =========================================================
# COLUMN CANDIDATES
# =========================================================
COL_RESULT_CANDIDATES = ["结果", "結果", "result", "Result"]
COL_SCREW_NO_CANDIDATES = ["螺丝序号", "螺絲序號", "screw_no", "ScrewNo", "螺絲序", "螺丝序", "Index", "index", "電批ID"]
COL_TIME_CANDIDATES = ["时间", "時間", "time", "Time", "timestamp", "Timestamp", "DateTime", "datetime", "鎖附時間", "锁附时间"]
COL_BOARD_SN_CANDIDATES = ["PCB板SN", "PCB SN", "PCBSN", "pcb_sn", "BoardSN", "PCB_SN", "板SN", "板子SN"]
COL_REASON_CANDIDATES = ["详细原因", "詳細原因", "reason", "Reason", "NG原因", "FailReason", "fail_reason", "Fail_Reason"]
COL_TORQUE_CANDIDATES = ["扭力值", "扭力", "Torque", "torque", "TorqueValue", "torque_value"]
# Screwdriver ID: bit life is tracked separately for each driver.
COL_DRIVER_CANDIDATES = ["電批ID", "电批ID", "DriverID", "driver_id", "Driver"]
COL_TURNS_CANDIDATES = ["圈數", "圈数", "Circle", "circle", "Turns", "turns"]
COL_ROUND_CANDIDATES = ["輪數", "轮数", "Round", "round"]
COL_PROGRAM_CANDIDATES = ["程序號", "程序号", "Program", "program"]

# Rework re-hits: when a board is put back through the machine, screws that
# were already tightened OK get touched again. The driver cannot turn them
# (about 0 turns) and the machine reports NG (浮锁). These are not real
# tightenings. A row is ignored when ALL of these are true:
#   1. result is NG
#   2. turns (圈數) < REWORK_MAX_TURNS
#   3. the same board + same screw position already had an OK earlier that day
# Rule 3 means a screw that is NG the first time is never ignored.
REWORK_MAX_TURNS = 0.5

NG_MAP = {
    "空轉": "Free-spin",
    "扭力不良": "Torque failure",
    "漏鎖": "Missing screw",
    "卡住": "Jammed",
    "浮高": "Floating",
    "浮鎖": "Floating",
    "浮锁": "Floating",
    "滑牙": "Stripped",
    "頭滑牙": "Stripped",
    "头滑牙": "Stripped",
    "頭脫落": "Head dropped",
    "头脱落": "Head dropped",
    "位置偏移": "Misalignment",
    "其他": "Other",
    "其它": "Other",
    "無異常": "No abnormality",
}

_RE_DASH = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_RE_UNDER = re.compile(r"^\d{4}_\d{2}_\d{2}$")

# =========================================================
# HELPERS
# =========================================================
def normalize_to_dash_date(s: str) -> str:
    s = (s or "").strip()
    if _RE_UNDER.match(s):
        s = s.replace("_", "-")
    if not _RE_DASH.match(s):
        raise ValueError("invalid date format, use YYYY-MM-DD")
    datetime.strptime(s, "%Y-%m-%d")
    return s


def format_for_pc(dash_date: str, date_style: str) -> str:
    return dash_date.replace("-", "_") if date_style == "underscore" else dash_date


def normalize_key(k: str) -> str:
    if k is None:
        return ""
    s = str(k)
    s = s.replace("\ufeff", "")
    s = s.replace("\u200b", "")
    s = s.replace("\u3000", " ")
    return s.strip()


def normalize_row_keys(row: dict) -> dict:
    if not isinstance(row, dict):
        return {}
    out = {}
    for k, v in row.items():
        nk = normalize_key(k)
        if nk:
            out[nk] = v
    out["_raw"] = row
    return out


def pick_field(row: dict, candidates: list[str]) -> str:
    if not isinstance(row, dict):
        return ""
    for k in candidates:
        nk = normalize_key(k)
        if nk in row:
            v = row.get(nk, "")
            if v is None:
                continue
            s = str(v).strip()
            if s != "":
                return s
    return ""


def parse_int_safe(s: str):
    if s is None:
        return None
    t = str(s).strip()
    if t == "":
        return None
    try:
        if re.fullmatch(r"[+-]?\d+", t):
            return int(t)
        if re.fullmatch(r"[+-]?\d+(\.\d+)?", t):
            return int(float(t))
    except Exception:
        return None
    return None


def parse_float_safe(s: str):
    if s is None:
        return None
    t = str(s).strip()
    if t == "":
        return None
    try:
        return float(t)
    except Exception:
        return None


def normalize_result(val):
    if val is None:
        return ""
    return str(val).strip().upper()


def translate_reason_cn_to_en(reason: str) -> str:
    r = (reason or "").strip()
    if not r:
        return ""
    pure = r.split("(")[0].strip()
    return NG_MAP.get(pure, pure)


def safe_parse_hour(t: str):
    if not t:
        return None
    s = str(t).strip()
    m = re.search(r"(\d{1,2}):\d{2}:\d{2}", s)
    if not m:
        m = re.search(r"(\d{1,2}):\d{2}", s)
        if not m:
            return None
    try:
        hh = int(m.group(1))
        return hh if 0 <= hh <= 23 else None
    except Exception:
        return None


_RE_CLOCK_ONLY = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$")


def parse_datetime_safe(time_str: str, dash_date: str):
    if not time_str:
        return None
    s = str(time_str).strip()

    # Fast path: machine CSVs store only the clock time ("08:15:02").
    # Parsing it directly avoids ~6 failed strptime attempts per row.
    m = _RE_CLOCK_ONLY.match(s)
    if m:
        try:
            year, month, day = (int(x) for x in dash_date.split("-"))
            return datetime(year, month, day, int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))
        except ValueError:
            pass  # e.g. hour 24: fall through to the original rules

    patterns = [
        "%Y-%m-%d %H:%M:%S",
        "%Y/%m/%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y/%m/%d %H:%M",
    ]
    for p in patterns:
        try:
            return datetime.strptime(s, p)
        except Exception:
            pass

    for tp in ["%H:%M:%S", "%H:%M"]:
        try:
            t = datetime.strptime(s, tp).time()
            d = datetime.strptime(dash_date, "%Y-%m-%d").date()
            return datetime.combine(d, t)
        except Exception:
            pass

    m = re.search(r"(\d{1,2}:\d{2}:\d{2})", s)
    if m:
        try:
            t = datetime.strptime(m.group(1), "%H:%M:%S").time()
            d = datetime.strptime(dash_date, "%Y-%m-%d").date()
            return datetime.combine(d, t)
        except Exception:
            return None

    m = re.search(r"(\d{1,2}:\d{2})", s)
    if m:
        try:
            t = datetime.strptime(m.group(1), "%H:%M").time()
            d = datetime.strptime(dash_date, "%Y-%m-%d").date()
            return datetime.combine(d, t)
        except Exception:
            return None

    return None


def compute_logical_index(raw_index: int, index_base: str) -> int:
    return (raw_index + 1) if index_base == "zero" else raw_index


def display_screw_label(pc_key: str, logical_index: int) -> str:
    prefix = PC_BY_KEY.get(pc_key, {}).get("label_prefix") or f"{pc_key}-"
    return f"{prefix}{logical_index}"


def screw_sort_key(pc_key: str, logical_index: int) -> int:
    """Display order: by position number."""
    return logical_index


def make_screw_id(pc_key: str, logical_index: int) -> str:
    return f"{pc_key}-{logical_index}"


_INVALID_SN_VALUES = {"IGNORE", "DISABLE", "DISABLED", "NOREAD", "NO READ", "NULL", "NONE", "NG", "ERROR"}


def is_valid_board_sn(sn: str) -> bool:
    """
    False for barcode-scanner failures written into PCB板SN:
      "ER,LON,23", "ER,LOFF,23ER,LON,23" (Screw1), "Disable" (Screw2),
      "Ignore" (Cobots, scanning bypassed, e.g. 2026-07-02),
      leftovers of scanner diagnostics such as "16/16".
    """
    s = (sn or "").strip()
    if not s:
        return False
    up = s.upper()
    if up in _INVALID_SN_VALUES or up.startswith("ER"):
        return False
    return not any(ch in s for ch in ",/:% ")


def fill_board_sn_down(rows: list[dict], fill_down: bool = True) -> list[dict]:
    """
    Sets row["_board_sn_ff"] (board SN for this row, "" if unknown).
    fill_down=True : only a board's first row carries the SN (Cobot CSVs),
                     so it is copied to the following rows.
    fill_down=False: every row has its own SN (Screw CSVs); nothing is copied,
                     so a row with an unreadable SN never borrows the previous
                     board's SN.
    An unreadable SN on a first row starts an "unknown" board (no copy-down).
    """
    out = []
    last_sn = ""
    for r in rows or []:
        rr = normalize_row_keys(r)
        current_sn = pick_field(rr, COL_BOARD_SN_CANDIDATES).strip()
        if current_sn:
            last_sn = current_sn if is_valid_board_sn(current_sn) else ""
            rr["_board_sn_ff"] = last_sn
        else:
            rr["_board_sn_ff"] = last_sn if fill_down else ""
        out.append(rr)
    return out


def dedup_by_screw_id_keep_latest(rows: list[dict]) -> list[dict]:
    best = {}
    for r in rows or []:
        sid = (r.get("_screw_id") or "").strip()
        if not sid:
            continue

        dt_str = (r.get("_dt") or "").strip()
        try:
            dtv = datetime.fromisoformat(dt_str) if dt_str else None
        except Exception:
            dtv = None

        if sid not in best:
            best[sid] = (dtv, r)
            continue

        prev_dtv, _prev_r = best[sid]
        if prev_dtv is None and dtv is None:
            best[sid] = (dtv, r)
        elif prev_dtv is None and dtv is not None:
            best[sid] = (dtv, r)
        elif prev_dtv is not None and dtv is not None and dtv >= prev_dtv:
            best[sid] = (dtv, r)

    return [x[1] for x in best.values()]

# =========================================================
# FETCH
# =========================================================
def fetch_from_pc(pc_key: str, url: str, dash_date: str, date_style: str = "dash") -> dict:
    """
    Fetch one machine/day using the same robust method as Line 3.

    The configured date format is attempted first. If the API is reachable
    but that file is not found, the alternate YYYY-MM-DD / YYYY_MM_DD format
    is tried automatically.

    state values:
      ok               API reachable and a JSON file exists
      no_data          API reachable, but neither date format has a file
      connection_error API unreachable, HTTP error, or invalid JSON
    """
    preferred = format_for_pc(dash_date, date_style)
    alternate = dash_date.replace("-", "_") if preferred == dash_date else dash_date

    date_candidates = [preferred]
    if alternate not in date_candidates:
        date_candidates.append(alternate)

    no_data_messages = []

    for sent_date in date_candidates:
        try:
            response = requests.get(
                url,
                params={"date": sent_date},
                timeout=REQUEST_TIMEOUT_SECONDS,
            )

            try:
                payload = response.json()
            except ValueError:
                return {
                    "pc_id": pc_key,
                    "date": sent_date,
                    "state": "connection_error",
                    "exists": False,
                    "rows": [],
                    "error": f"Non-JSON response, HTTP {response.status_code}, date={sent_date}",
                }

            if not response.ok:
                if no_data_messages:
                    # The API already answered the first date format with
                    # "file not found", so it is reachable. Some readers
                    # reject the alternate format with
                    # HTTP 400; that means "no file", not "machine offline".
                    no_data_messages.append(
                        payload.get("error") or f"HTTP {response.status_code}, date={sent_date}"
                    )
                    continue
                return {
                    "pc_id": pc_key,
                    "date": sent_date,
                    "state": "connection_error",
                    "exists": False,
                    "rows": [],
                    "error": payload.get("error") or f"HTTP {response.status_code}, date={sent_date}",
                }

            if bool(payload.get("exists", False)):
                return {
                    **payload,
                    "pc_id": payload.get("pc_id", pc_key),
                    "date": payload.get("date", sent_date),
                    "requested_date_value": sent_date,
                    "state": "ok",
                    "exists": True,
                    "rows": payload.get("rows", []) or [],
                    "error": "",
                }

            no_data_messages.append(
                payload.get("error") or f"No file found for date parameter {sent_date}"
            )

        except requests.RequestException as exc:
            return {
                "pc_id": pc_key,
                "date": sent_date,
                "state": "connection_error",
                "exists": False,
                "rows": [],
                "error": f"Request error: {exc}",
            }

    return {
        "pc_id": pc_key,
        "date": preferred,
        "state": "no_data",
        "exists": False,
        "rows": [],
        "error": " | ".join(no_data_messages) or "No production file found",
    }


def calc_hourly_by_pc(rows, pc_keys: list[str]):
    hours = [f"{h:02d}" for h in range(24)]
    agg = {pc: {h: {"total": 0, "ng": 0} for h in range(24)} for pc in pc_keys}

    for r in rows:
        pc = r.get("_pc_key")
        if pc not in agg:
            continue
        h = r.get("_hour")
        if h is None:
            continue
        agg[pc][h]["total"] += 1
        if not r.get("_is_ok", True):
            agg[pc][h]["ng"] += 1

    series = {}
    for pc in pc_keys:
        arr = []
        for h in range(24):
            t = agg[pc][h]["total"]
            ng = agg[pc][h]["ng"]
            # None = no production in that hour (drawn as a gap, not as 0%)
            arr.append(round(ng / t * 100.0, 3) if t else None)
        series[pc] = arr

    return {"hours": hours, "series": series}


def calc_top_ng_screws(rows, top_n: int = 10):
    by_id = defaultdict(list)
    for r in rows:
        by_id[r["_screw_id"]].append(r)

    stats = []
    for sid, lst in by_id.items():
        total = len(lst)
        ng = sum(1 for x in lst if not x["_is_ok"])
        ng_rate = (ng / total * 100.0) if total else 0.0
        disp = lst[0].get("_screw_disp", sid)
        pc_key = lst[0].get("_pc_key", "")

        stats.append({
            "screw_id": sid,
            "label": disp,
            "pc": pc_key,
            "ng_rate": round(ng_rate, 3),
            "ng": ng,
            "tighten_total": total
        })

    stats.sort(key=lambda x: (x["ng_rate"], x["ng"]), reverse=True)
    return stats[:top_n]


def calc_per_screw_summary(rows, pc_key: str):
    bucket = defaultdict(list)
    for r in rows:
        if r.get("_pc_key") != pc_key:
            continue
        bucket[r["_screw_id"]].append(r)

    out = []
    for screw_id, lst in bucket.items():
        tighten_total = len(lst)
        ng = sum(1 for x in lst if not x["_is_ok"])
        ng_rate = (ng / tighten_total * 100.0) if tighten_total else 0.0

        reasons = [x["_reason_en"] for x in lst if (not x["_is_ok"]) and x.get("_reason_en")]
        if reasons:
            c = Counter(reasons)
            top_reason, top_cnt = c.most_common(1)[0]
            top_reason_text = f"{top_reason} ({top_cnt})"
        else:
            top_reason_text = "No NG"

        torques = [x["_torque"] for x in lst if x.get("_torque") is not None]
        avg_torque = (sum(torques) / len(torques)) if torques else None

        logical_idx = lst[0].get("_logical_index", 9999)
        disp = lst[0].get("_screw_disp", screw_id)

        out.append({
            "screw_id": screw_id,
            "screw_label": disp,
            "logical_index": logical_idx,
            "tighten_total": tighten_total,
            "ng": ng,
            "ng_rate": round(ng_rate, 3),
            "avg_torque": round(avg_torque, 6) if avg_torque is not None else None,
            "top_reason": top_reason_text,
        })

    out.sort(key=lambda x: screw_sort_key(pc_key, x["logical_index"]))
    return out


def calc_heatmap(rows, pc_key: str):
    cell = defaultdict(lambda: {"total": 0, "ng": 0})
    screws = set()

    for r in rows:
        if r.get("_pc_key") != pc_key:
            continue
        h = r.get("_hour")
        if h is None:
            continue
        sid = r["_screw_id"]
        disp = r["_screw_disp"]
        screws.add((sid, disp))
        key = (sid, h)
        cell[key]["total"] += 1
        if not r["_is_ok"]:
            cell[key]["ng"] += 1

    def sid_key(item):
        sid = item[0]
        try:
            return screw_sort_key(pc_key, int(sid.split("-")[1]))
        except Exception:
            return 9999

    screw_list = sorted(list(screws), key=sid_key)
    hours = list(range(24))

    rate_matrix = []
    totals_matrix = []
    ngs_matrix = []
    max_val = 0.0
    disp_labels = []

    for sid, disp in screw_list:
        disp_labels.append(disp)

        row_rates = []
        row_totals = []
        row_ngs = []

        for h in hours:
            t = cell[(sid, h)]["total"]
            ng = cell[(sid, h)]["ng"]

            v = (ng / t * 100.0) if t else 0.0
            max_val = max(max_val, v)

            row_rates.append(round(v, 3))
            row_totals.append(int(t))
            row_ngs.append(int(ng))

        rate_matrix.append(row_rates)
        totals_matrix.append(row_totals)
        ngs_matrix.append(row_ngs)

    return {
        "screws": disp_labels,
        "hours": [f"{h:02d}" for h in hours],
        "values": rate_matrix,
        "totals": totals_matrix,
        "ngs": ngs_matrix,
        "max": round(max_val, 3),
    }


def calc_board_level_consolidated(rows):
    board_map = defaultdict(list)

    for r in rows:
        board_sn = (r.get("_board_sn") or "").strip()
        if not board_sn:
            continue
        board_map[board_sn].append(r)

    board_total = len(board_map)
    ng_board = 0
    ok_board = 0
    board_detail = []

    for board_sn, lst in board_map.items():
        unique_rows = dedup_by_screw_id_keep_latest(lst)

        any_ng = any(not x.get("_is_ok", True) for x in unique_rows)
        status = "NG" if any_ng else "OK"

        if any_ng:
            ng_board += 1
        else:
            ok_board += 1

        pcs_found = sorted({x.get("_pc_key", "") for x in unique_rows if x.get("_pc_key", "")})
        tighten_total = len(unique_rows)
        ng_screws = sum(1 for x in unique_rows if not x.get("_is_ok", True))

        reason_counter = Counter()
        for x in unique_rows:
            if not x.get("_is_ok", True):
                reason = (x.get("_reason_en") or "").strip()
                if reason:
                    reason_counter[reason] += 1

        board_detail.append({
            "board_sn": board_sn,
            "status": status,
            "pcs": pcs_found,
            "tighten_total": tighten_total,
            "ng_screws": ng_screws,
            "top_reasons": [{"reason": k, "count": v} for k, v in reason_counter.most_common(5)]
        })

    board_ng_rate = (ng_board / board_total * 100.0) if board_total else 0.0
    board_detail.sort(key=lambda x: (x["status"] != "NG", x["board_sn"]))

    return {
        "board_total": board_total,
        "ng_board": ng_board,
        "ok_board": ok_board,
        "board_ng_rate": round(board_ng_rate, 3),
        "boards": board_detail,
    }


def calc_kpi_all(rows):
    out = {}
    tighten_all = 0
    ng_all = 0
    boards_all = set()

    pc_keys = [x["pc_key"] for x in PC_CONFIG]
    for pc_key in pc_keys:
        sub = [r for r in rows if r.get("_pc_key") == pc_key]
        tighten_total = len(sub)
        ng = sum(1 for x in sub if not x["_is_ok"])
        ng_rate = (ng / tighten_total * 100.0) if tighten_total else 0.0

        bset = {(x.get("_board_sn") or "").strip() for x in sub if (x.get("_board_sn") or "").strip()}
        board_total = len(bset)

        out[pc_key] = {
            "tighten_total": tighten_total,
            "board_total": board_total,
            "ng": ng,
            "ng_rate": round(ng_rate, 3),
        }

        tighten_all += tighten_total
        ng_all += ng
        boards_all |= bset

    out["ALL"] = {
        "tighten_total": tighten_all,
        "board_total": len(boards_all),
        "ng": ng_all,
        "ng_rate": round((ng_all / tighten_all * 100.0) if tighten_all else 0.0, 3),
    }
    return out


# =========================================================
# TORQUE DETAIL API
# =========================================================
def parse_screw_id(screw_id: str):
    m = re.match(r"^(PC\d+)-(\d+)$", (screw_id or "").strip())
    if not m:
        return None, None
    return m.group(1), int(m.group(2))


@app.route("/api/torque_detail", methods=["GET"])
def api_torque_detail():
    raw = request.args.get("date") or date.today().strftime("%Y-%m-%d")
    screw_id = (request.args.get("screw_id") or "").strip()
    mode = (request.args.get("mode") or "all").strip().lower()
    board_req = (request.args.get("board_sn") or "").strip()

    try:
        dash_date = normalize_to_dash_date(raw)
    except Exception as e:
        return jsonify({"error": str(e)}), 400

    pc_key, logical = parse_screw_id(screw_id)
    if pc_key is None:
        return jsonify({"error": "invalid screw_id, expected like PC1-1"}), 400

    rows = []
    _missing = []
    for pc in PC_CONFIG:
        pc_rows, state, error = _public_machine_rows_cached(pc, dash_date)
        if state == "ok":
            rows.extend(pc_rows)
        else:
            _missing.append(f'{pc["pc_key"]}({PC_LABEL.get(pc["pc_key"], pc["pc_key"])}): {error or "file not found"}')
    target = [r for r in rows if r.get("_pc_key") == pc_key and r.get("_logical_index") == logical]
    target = [r for r in target if r.get("_torque") is not None]

    disp = display_screw_label(pc_key, logical)

    if not target:
        return jsonify({
            "date": dash_date,
            "screw_id": screw_id,
            "screw_label": disp,
            "mode": mode,
            "exists": False,
            "message": "No torque values found for this screw.",
            "boards": [],
        })

    boards = []
    seen = set()
    for r in target:
        b = (r.get("_board_sn") or "").strip()
        if not b:
            continue
        if b not in seen:
            seen.add(b)
            boards.append(b)

    if mode == "by_board":
        byb = defaultdict(list)
        for r in target:
            b = (r.get("_board_sn") or "").strip()
            if not b:
                continue
            byb[b].append(r["_torque"])

        labels, avg, n = [], [], []
        for b, vals in byb.items():
            labels.append(b)
            avg.append(round(sum(vals) / len(vals), 6))
            n.append(len(vals))

        zipped = list(zip(labels, avg, n))
        zipped.sort(key=lambda x: x[0])
        labels, avg, n = [list(x) for x in zip(*zipped)] if zipped else ([], [], [])

        selected_points = []
        if board_req:
            selected_points = [round(r["_torque"], 6) for r in target if (r.get("_board_sn") or "").strip() == board_req]

        return jsonify({
            "date": dash_date,
            "screw_id": screw_id,
            "screw_label": disp,
            "mode": "by_board",
            "exists": True,
            "boards": labels,
            "avg_torque": avg,
            "n": n,
            "selected_board": board_req,
            "selected_points": selected_points,
        })

    torques = [r["_torque"] for r in target]
    return jsonify({
        "date": dash_date,
        "screw_id": screw_id,
        "screw_label": disp,
        "mode": "all",
        "exists": True,
        "avg_torque": round(sum(torques) / len(torques), 6),
        "n": len(torques),
        "boards": boards,
    })

# =========================================================
# BOARD SEARCH
# =========================================================
def _daterange_backward(end_date: str, days: int):
    end = datetime.strptime(end_date, "%Y-%m-%d").date()
    for i in range(max(1, int(days))):
        yield (end - timedelta(days=i)).strftime("%Y-%m-%d")


def _parse_dt_field(s: str):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("T", " "))
    except Exception:
        return None


@app.route("/api/board_search", methods=["GET"])
def api_board_search():
    board_sn = (request.args.get("board_sn") or "").strip()
    end_date = (request.args.get("end_date") or date.today().strftime("%Y-%m-%d")).strip()
    days = parse_int_safe(request.args.get("days") or "7") or 7

    if not board_sn:
        return jsonify({"error": "board_sn is required"}), 400

    try:
        end_date = normalize_to_dash_date(end_date)
    except Exception as e:
        return jsonify({"error": str(e)}), 400

    found_rows = []
    used_dates = []
    missing_all = []

    for d in _daterange_backward(end_date, days):
        rows = []
        missing = []
        for pc in PC_CONFIG:
            pc_rows, state, error = _public_machine_rows_cached(pc, d)
            if state == "ok":
                rows.extend(pc_rows)
            else:
                missing.append(f'{pc["pc_key"]}({PC_LABEL.get(pc["pc_key"], pc["pc_key"])}): {error or "file not found"}')
        used_dates.append(d)
        if missing:
            missing_all.extend([f"{d} :: {x}" for x in missing])

        hit = [r for r in rows if (r.get("_board_sn") or "").strip() == board_sn]
        if hit:
            found_rows.extend(hit)

    if not found_rows:
        return jsonify({
            "exists": False,
            "board_sn": board_sn,
            "searched": {"end_date": end_date, "days": days, "dates": used_dates},
            "message": "No records found for this Board SN in selected lookback window.",
            "missing": "; ".join(missing_all) if missing_all else ""
        })

    pc_keys = [x["pc_key"] for x in PC_CONFIG]
    per_pc = {}

    all_dt = []
    any_ng = False
    reason_counter = Counter()

    for pc in pc_keys:
        sub = [r for r in found_rows if r.get("_pc_key") == pc]
        if not sub:
            per_pc[pc] = {
                "pc": pc,
                "label": PC_LABEL.get(pc, pc),
                "exists": False,
                "tighten_total": 0,
                "ng": 0,
                "ok": 0,
                "status": "NO DATA",
                "first_time": "",
                "last_time": "",
                "top_reasons": [],
                "ng_examples": []
            }
            continue

        dts = [_parse_dt_field(r.get("_dt", "")) for r in sub]
        dts = [x for x in dts if x is not None]
        all_dt.extend(dts)

        total = len(sub)
        ng_rows = [r for r in sub if not r.get("_is_ok", True)]
        ok_cnt = total - len(ng_rows)
        ng_cnt = len(ng_rows)
        if ng_cnt > 0:
            any_ng = True

        reasons = []
        for r in ng_rows:
            rr = (r.get("_reason_en") or "").strip()
            if rr:
                reasons.append(rr)
        c = Counter(reasons)
        for k, v in c.items():
            reason_counter[k] += v

        top_reasons = [{"reason": k, "count": v} for k, v in c.most_common(8)]

        ng_examples = []
        for r in ng_rows[:8]:
            ng_examples.append({
                "screw": r.get("_screw_disp") or r.get("_screw_id") or "",
                "reason": (r.get("_reason_en") or "").strip(),
                "time": (r.get("_dt") or r.get("_time_str") or "").strip(),
                "torque": r.get("_torque"),
            })

        first_t = min(dts).isoformat(sep=" ") if dts else ""
        last_t = max(dts).isoformat(sep=" ") if dts else ""

        per_pc[pc] = {
            "pc": pc,
            "label": PC_LABEL.get(pc, pc),
            "exists": True,
            "tighten_total": total,
            "ng": ng_cnt,
            "ok": ok_cnt,
            "status": "NG" if ng_cnt > 0 else "OK",
            "first_time": first_t,
            "last_time": last_t,
            "top_reasons": top_reasons,
            "ng_examples": ng_examples
        }

    overall_first = min(all_dt).isoformat(sep=" ") if all_dt else ""
    overall_last = max(all_dt).isoformat(sep=" ") if all_dt else ""
    overall_top_reasons = [{"reason": k, "count": v} for k, v in reason_counter.most_common(10)]

    return jsonify({
        "exists": True,
        "board_sn": board_sn,
        "searched": {"end_date": end_date, "days": days, "dates": used_dates},
        "overall": {
            "status": "NG" if any_ng else "OK",
            "first_time": overall_first,
            "last_time": overall_last,
            "top_reasons": overall_top_reasons
        },
        "pc_label": PC_LABEL,
        "per_pc": per_pc,
        "missing": "; ".join(missing_all) if missing_all else ""
    })

# =========================================================
# DASHBOARD DATA API
# =========================================================
@app.route("/api/dashboard_data", methods=["GET"])
def api_dashboard_data():
    raw = request.args.get("date") or date.today().strftime("%Y-%m-%d")
    try:
        dash_date = normalize_to_dash_date(raw)
    except Exception as e:
        return jsonify({"error": str(e)}), 400

    rows = []
    missing = []
    for pc in PC_CONFIG:
        pc_rows, state, error = _public_machine_rows_cached(pc, dash_date)
        if state == "ok":
            rows.extend(pc_rows)
        else:
            missing.append(f'{pc["pc_key"]}({PC_LABEL.get(pc["pc_key"], pc["pc_key"])}): {error or "file not found"}')

    kpi = calc_kpi_all(rows)
    board_kpi = calc_board_level_consolidated(rows)

    pc_keys_all = [x["pc_key"] for x in PC_CONFIG]
    top_ng_screws = calc_top_ng_screws(rows, top_n=10)
    per_screw = {pc_key: calc_per_screw_summary(rows, pc_key=pc_key) for pc_key in pc_keys_all}
    heatmap = {pc_key: calc_heatmap(rows, pc_key=pc_key) for pc_key in pc_keys_all}

    hourly_all_by_pc = calc_hourly_by_pc(rows, pc_keys_all)

    return jsonify({
        "date": dash_date,
        "missing": "; ".join(missing) if missing else "",
        "pc_label": PC_LABEL,
        "kpi": kpi,
        "board_kpi": board_kpi,
        "trend_all": {"pcs": pc_keys_all, "hourly_by_pc": hourly_all_by_pc},
        "top_ng_screws": top_ng_screws,   # whole line, ranked by NG rate
        "per_screw": per_screw,           # {pc_key: [one row per screw position]}
        "heatmap": heatmap,               # {pc_key: position x hour NG-rate matrix}
        "meta": {"generated_at": datetime.now().strftime("%H:%M:%S")}
    })

# =========================================================
# PUBLIC FULL-COLOR LINE MONITOR
# =========================================================
PUBLIC_SNAPSHOT_FILE = BASE_DIR / "line3_public_last_good_status.json"
_public_cache_lock = threading.Lock()
_public_cache = {}

# ---------------------------------------------------------
# Bit-life prediction config
# ---------------------------------------------------------
# Every screwdriver (電批ID) is predicted separately: each driver has its own
# bit that wears out and is replaced on its own schedule.
#
# BIT_CHANGE_DATES = when each driver's current bit was installed.
#   - "default" applies to every driver on that machine that is not listed.
#   - List a driver ID to give it its own date.
#   - A time can be added: "2026-11-02 09:34". Then on that day only the
#     tightenings from 09:34 on count for the new bit (the morning before the
#     change belongs to the old bit). Without a time the whole day counts.
#   - Keep EVERY change as a list. For any viewed date the dashboard uses the
#     bit that was on the machine that day: the latest change on or before
#     it, or "default" if there was none yet. So ?date=2026-10-20 shows the
#     prediction as it was on 10/20, before the 10/30 change (back-testing).
#   Example, Screw1 driver 2 changed on 2026-10-05 14:10 and 2026-12-01 08:00:
#       "PC1": {"default": DEFAULT_BIT_CHANGE_DATE,
#               "2": ["2026-10-05 14:10", "2026-12-01 08:00"]},
#   Every bit change: ADD the new time to that driver's list.
#
# Start point: bit changes before go-live are usually not recorded, so
# prediction history starts at the dashboard go-live date. Until a driver has
# BIT_MIN_PRODUCTION_DAYS_FOR_PREDICTION production days it shows
# "COLLECTING DATA"; NG-rate alerts (NG_THRESHOLDS) work from day one.
# From then on, add an entry every time a bit is replaced.
# NOTE: after the first start these settings are copied to bit_changes.json
# and the dashboard reads THAT file (no restart needed). Edit the file, not
# this block. See "bit_changes.json" below.
DEFAULT_BIT_CHANGE_DATE = "2026-10-01"   # dashboard go-live: set to the real day
BIT_CHANGE_DATES = {
    "PC1": {"default": DEFAULT_BIT_CHANGE_DATE},                     # Screw1
    "PC2": {"default": DEFAULT_BIT_CHANGE_DATE},                     # Screw2
    "PC3": {"default": DEFAULT_BIT_CHANGE_DATE},                     # Cobot1
    "PC4": {"default": DEFAULT_BIT_CHANGE_DATE},                     # Cobot2
    "PC5": {"default": DEFAULT_BIT_CHANGE_DATE},                     # Cobot3
}

# Display names for drivers (position names as shown on the dashboard).
DRIVER_LABELS = {
    "PC1": {"2": "Driver 2 (S1-1~4, 13)", "4": "Driver 4 (S1-5~8)", "3": "Driver 3 (S1-11~12)"},
    "PC2": {"2": "Driver 2 (S2-3~8)", "4": "Driver 4 (S2-11~16)"},
    "PC3": {"1": "Driver (L1~L6)"},
    "PC4": {"1": "Driver (R1~R6)"},
    "PC5": {"1": "Driver (U1~U4)"},
}

# ---------------------------------------------------------
# NG-rate thresholds (percent), per machine and per driver
# ---------------------------------------------------------
# Method: derive from a few months of production (rows cleaned with the same
# PC_CONFIG rules as this app), each driver judged against ITS OWN normal level:
#   baseline    = median of the driver's 3-production-day smoothed NG rate
#   watch       = max(1.5, 2.5 x baseline)   rounded up to 0.5
#   replacement = max(3.0, 4.0 x baseline)   rounded up to 0.5
# "machine" = all drivers of that machine combined.
# Drivers with a near-zero normal level (Cobot1/2) use (0.5, 1.0) instead of
# the 1.5/3.0 floor; otherwise a 50x deterioration would go unreported.
# The values below are EXAMPLES that fit the synthetic line in simulate.py.
#
#   (watch %, replacement %)
NG_THRESHOLDS = {
    "PC1": {                       # Screw1
        "machine": (2.5, 4.0),
        "2": (1.5, 3.0),           # S1-1..4, S1-13
        "3": (6.5, 10.0),          # S1-11..12, high normal level
        "4": (1.5, 3.0),           # S1-5..8
    },
    "PC2": {                       # Screw2
        "machine": (6.0, 10.0),
        "2": (5.0, 8.0),           # S2-3..8
        "4": (6.5, 10.0),          # S2-11..16
    },
    "PC3": {                       # Cobot1
        "machine": (0.5, 1.0),
        "1": (0.5, 1.0),
    },
    "PC4": {                       # Cobot2
        "machine": (0.5, 1.0),
        "1": (0.5, 1.0),
    },
    "PC5": {                       # Cobot3
        "machine": (4.0, 6.0),     # mostly 滑牙 (stripped)
        "1": (4.0, 6.0),
    },
}
# Note: Screw1 driver 3 has a high NORMAL NG level. Its thresholds stop
# daily false alarms, but such a baseline itself deserves a process review.

# Real screwdrivers per machine. Rows from any other 電批ID still count for the
# machine pass rate, but get no bit-life prediction row.
BIT_DRIVERS = {
    "PC1": {"2", "3", "4"},
    "PC2": {"2", "4"},
    "PC3": {"1"},
    "PC4": {"1"},
    "PC5": {"1"},
}

# Fallback for a machine/driver not listed above.
BIT_NG_WATCH_THRESHOLD = 3.0
BIT_PREDICTED_REPLACEMENT_NG_THRESHOLD = 4.0


def ng_thresholds(pc_key: str, driver_id=None) -> tuple[float, float]:
    """(watch %, replacement %) for one driver, or the machine total if driver_id is None."""
    cfg = NG_THRESHOLDS.get(pc_key, {})
    key = "machine" if driver_id is None else str(driver_id)
    watch, replacement = cfg.get(key) or (BIT_NG_WATCH_THRESHOLD, BIT_PREDICTED_REPLACEMENT_NG_THRESHOLD)
    return float(watch), float(replacement)

BIT_REMAINING_LIFE_WATCH_RATIO = 0.35
BIT_REMAINING_LIFE_ATTENTION_RATIO = 0.20
BIT_REPLACEMENT_WATCH_DAYS = 7
BIT_REPLACEMENT_ATTENTION_DAYS = 3
BIT_MIN_PRODUCTION_DAYS_FOR_PREDICTION = 5
# Life-left / replacement-date alerts are raised only when the prediction is
# trustworthy (prediction_confidence 0-95, from history length, R² and an
# upward trend). Below this the numbers are still shown, but no alert.
# NG-rate alerts never depend on this.
BIT_PREDICTION_ALERT_MIN_CONFIDENCE = 60

# ---------------------------------------------------------
# Planned bit replacement + fast failure detection
# ---------------------------------------------------------
# Why: back-testing showed that bits mostly fail suddenly, so the NG trend
# line alone often could not predict the failure. What did work:
#   1. Replace on a screw count, chosen where the driver's NG-vs-bit-age
#      curve starts to rise.
#   2. Detect the failure within hours from the free-spin (空轉) rate of the
#      last few hundred tightenings, compared with this bit's own normal level.
#
# BIT_REPLACE_AT_SCREWS: planned bit life in screws. "default" = every driver
# of that machine, or give a driver its own number. Machines not listed keep
# the NG-trend prediction. The dashboard then shows the date the bit reaches
# this count ("Replace"), Watch at BIT_REPLACE_WATCH_RATIO of it, and
# Engineering Check when it is reached.
#   Example: "PC2": {"default": 20000, "4": 25000},
#
# Derive the counts from NG rate by bit age (screws since the bit change) in
# your own history: put each value where the curve starts to rise, so Watch
# (80 %) falls at the start of wear. The values below are EXAMPLES.
BIT_REPLACE_AT_SCREWS = {
    "PC1": {                         # Screw1
        "2": 45000,
        "3": 14000,                  # high normal NG, wears fastest
        "4": 55000,
    },
    "PC2": {"default": 18000},       # Screw2: short-lived bits, sudden breaks
    # Cobots: no wear seen, so these are inspection reminders (a safe running
    # count), not a measured life.
    "PC3": {"default": 300000},      # Cobot1
    "PC4": {"default": 300000},      # Cobot2
    "PC5": {"default": 200000},      # Cobot3
}
BIT_REPLACE_WATCH_RATIO = 0.80

# BIT_FAILURE_REASONS: NG reasons (English names from NG_MAP) that mean "the
# bit no longer grips the screw". Machines not listed have no fast detection.
BIT_FAILURE_REASONS = {
    "PC2": {"Free-spin"},           # 空轉
}
# Baseline = this bit's own failure-reason rate over its tightenings
# 300..3300 after install (clipped to MIN..MAX %; DEFAULT until then).
BIT_BASELINE_SKIP = 300
BIT_BASELINE_SCREWS = 3000
BIT_BASELINE_DEFAULT = 2.0
BIT_BASELINE_MIN = 1.0
BIT_BASELINE_MAX = 5.0
# Failed  : rate over the last 300 tightenings >= max(4 x baseline, baseline + 10)
# Drifting: rate over the last 3000 tightenings >= max(2 x baseline, baseline + 2)
BIT_FAIL_WINDOW = 300
BIT_FAIL_FACTOR = 4.0
BIT_FAIL_ADD = 10.0
BIT_DRIFT_WINDOW = 3000
BIT_DRIFT_FACTOR = 2.0
BIT_DRIFT_ADD = 2.0

# BIT_SHORT_TERM_NG_LIMIT: short-term alert for EVERY driver. NG rate (all
# NG reasons) over the last BIT_FAIL_WINDOW (300) tightenings of the current
# bit; at or above the limit -> Engineering Check (inspect the bit).
# Choose each limit by back-testing your own history: the lowest limit with
# <= 1 false alarm per month in normal production. The values below are
# EXAMPLES that fit simulate.py.
#   (limit %)        = NG count in 300
BIT_SHORT_TERM_NG_LIMIT = {
    "PC1": {"2": 4.0,     # 12 / 300
            "3": 10.0,    # 30 / 300
            "4": 3.3},    # 10 / 300
    "PC2": {"2": 9.0,     # 27 / 300   catches sudden breaks within hours
            "4": 10.0},   # 30 / 300
    "PC3": {"1": 1.0},    #  3 / 300
    "PC4": {"1": 1.0},    #  3 / 300
    "PC5": {"1": 5.0},    # 15 / 300
}


def _short_term_limit(pc_key: str, driver_id) -> float:
    """Short-term NG-rate limit (%) for one driver, or 0 if none is set."""
    return float((BIT_SHORT_TERM_NG_LIMIT.get(pc_key) or {}).get(str(driver_id)) or 0)

# ---------------------------------------------------------
# Row cache (ported from Line 3)
# ---------------------------------------------------------
# Past days never change once they are over, so their normalized rows are
# kept in memory. Today (and any future date) is always fetched live.
# Connection errors are never cached, so an offline machine keeps retrying.
#
# Memory: one machine-day of rows is 2-5 MB in memory, so caching every day
# forever ran out of memory after ~4 months x 5 machines (MemoryError).
# Now only the ROW_CACHE_MAX_DAYS most recently used machine-days keep their
# full rows. The bit-life history only needs a few numbers per driver per
# day, which are kept for every day in _driver_day_cache (tiny).
ROW_CACHE_MAX_DAYS = 30
_row_cache_lock = threading.Lock()
_row_cache = OrderedDict()
_driver_day_cache = {}
# Today's rows are reused for a few seconds, so one page refresh (machine
# card + bit history + failure detection) asks each machine only once.
LIVE_ROWS_TTL_SECONDS = 15
# An offline machine is retried at most once per this many seconds.
OFFLINE_RETRY_SECONDS = 60
_offline_until = {}
_live_rows_cache = {}
_bit_baseline_cache = {}


def _public_fetch_state(pc: dict, dash_date: str) -> dict:
    data = fetch_from_pc(
        pc["pc_key"],
        pc["url"],
        dash_date,
        date_style=pc.get("date_style", "dash"),
    )
    state = data.get("state", "connection_error")
    if state == "ok":
        return {
            "state": "ok",
            "rows": data.get("rows", []) or [],
            "error": "",
            "requested_date_value": data.get("requested_date_value", ""),
        }
    return {
        "state": state,
        "rows": [],
        "error": str(data.get("error") or "file not found"),
        "requested_date_value": data.get("requested_date_value", ""),
    }


def _public_normalize_rows(pc: dict, dash_date: str):
    """
    Fetch one machine/day and apply the line filtering rules.

    Rules (per machine, see PC_CONFIG):
      - `count_rounds` / `count_programs`: drop pre-run rounds and
        positioning programs.
      - `exclude_screws` is compared with the RAW screw index
        (the number written in the CSV), BEFORE index_base conversion.
      - Unreadable board SNs count as tightenings, but with an unknown board.
      - Rework re-hits on already-tight screws are dropped
        (see REWORK_MAX_TURNS).
    The machine cards, the line summary and the bit-life prediction all
    use this one function, so their counts always agree.

    Returns: (rows, state, error)
    """
    fetched = _public_fetch_state(pc, dash_date)
    if fetched["state"] != "ok":
        return [], fetched["state"], fetched["error"]

    rows = fill_board_sn_down(fetched["rows"], fill_down=pc.get("sn_fill_down", True))
    exclude_screws = set(pc.get("exclude_screws", set()))
    count_rounds = pc.get("count_rounds")
    count_programs = pc.get("count_programs")
    index_base = pc.get("index_base", "zero")
    normalized = []

    pc_key = pc["pc_key"]
    ok_seen = set()  # (board SN, screw position) already tightened OK today

    for row in rows:
        result_norm = normalize_result(pick_field(row, COL_RESULT_CANDIDATES))
        if result_norm == "":
            continue

        if count_rounds:
            rnd = _normalize_driver_id(pick_field(row, COL_ROUND_CANDIDATES)) if pick_field(row, COL_ROUND_CANDIDATES) else ""
            if rnd and rnd not in count_rounds:
                continue  # e.g. Cobot1/2 輪數 1 = torque-0 pre-run
        if count_programs:
            prog = pick_field(row, COL_PROGRAM_CANDIDATES)
            if prog and _normalize_driver_id(prog) not in count_programs:
                continue  # e.g. Screw2 程序號 0 = positioning step

        raw_index = parse_int_safe(pick_field(row, COL_SCREW_NO_CANDIDATES))
        if raw_index is None or raw_index in exclude_screws:
            continue

        logical_index = compute_logical_index(raw_index, index_base)

        time_str = pick_field(row, COL_TIME_CANDIDATES)
        dtv = parse_datetime_safe(time_str, dash_date)
        is_ok = result_norm == "OK"
        board_sn = (row.get("_board_sn_ff") or "").strip()
        position_key = (board_sn, logical_index)

        if is_ok:
            if board_sn:
                ok_seen.add(position_key)
        else:
            turns = parse_float_safe(pick_field(row, COL_TURNS_CANDIDATES))
            if (
                board_sn
                and turns is not None
                and turns < REWORK_MAX_TURNS
                and position_key in ok_seen
            ):
                continue  # rework re-hit on an already-tight screw

        reason_cn = pick_field(row, COL_REASON_CANDIDATES) if not is_ok else ""

        normalized.append({
            "_pc_key": pc_key,
            "_group": pc.get("group", ""),
            "_logical_index": logical_index,
            "_raw_index": raw_index,
            "_screw_id": make_screw_id(pc_key, logical_index),
            "_screw_disp": display_screw_label(pc_key, logical_index),
            "_hour": safe_parse_hour(time_str),
            "_time_str": time_str,
            "_dt": dtv.isoformat(sep=" ") if dtv else "",
            "_is_ok": is_ok,
            "_reason_en": translate_reason_cn_to_en(reason_cn) if reason_cn else "",
            "_torque": parse_float_safe(pick_field(row, COL_TORQUE_CANDIDATES)),
            "_board_sn": board_sn,
            "_driver": _normalize_driver_id(pick_field(row, COL_DRIVER_CANDIDATES)),
        })

    return normalized, "ok", ""


def _public_machine_rows_cached(pc: dict, dash_date: str):
    """Same as _public_normalize_rows, but completed past days are cached."""
    today_str = date.today().strftime("%Y-%m-%d")
    is_live = dash_date >= today_str
    cache_key = (pc["pc_key"], dash_date)

    if not is_live:
        with _row_cache_lock:
            cached = _row_cache.get(cache_key)
            if cached is not None:
                _row_cache.move_to_end(cache_key)
        if cached is not None:
            return cached

    if is_live:
        with _row_cache_lock:
            hit = _live_rows_cache.get(cache_key)
        if hit is not None and time.time() - hit[0] < LIVE_ROWS_TTL_SECONDS:
            return hit[1]

    # A machine that just failed to answer is not asked again for
    # OFFLINE_RETRY_SECONDS: otherwise every page refresh waits for the
    # request timeout once per machine AND per day it needs (bit history,
    # yesterday, ...), and the page never finishes loading.
    with _row_cache_lock:
        off = _offline_until.get(pc["pc_key"])
    if off and time.time() < off[0]:
        return off[1]

    result = _public_normalize_rows(pc, dash_date)

    with _row_cache_lock:
        if result[1] == "connection_error":
            _offline_until[pc["pc_key"]] = (time.time() + OFFLINE_RETRY_SECONDS, result)
        else:
            _offline_until.pop(pc["pc_key"], None)

    if is_live and result[1] in ("ok", "no_data"):
        with _row_cache_lock:
            # Keep every machine's live day for the TTL (one page refresh asks
            # each machine once), drop anything older.
            now_ts = time.time()
            for k in [k for k, v in _live_rows_cache.items() if now_ts - v[0] >= LIVE_ROWS_TTL_SECONDS]:
                del _live_rows_cache[k]
            _live_rows_cache[cache_key] = (now_ts, result)

    if not is_live and result[1] in ("ok", "no_data"):
        with _row_cache_lock:
            _row_cache[cache_key] = result
            _row_cache.move_to_end(cache_key)
            while len(_row_cache) > ROW_CACHE_MAX_DAYS:
                _row_cache.popitem(last=False)  # drop the least recently used day

    return result


def _public_machine_kpi_for_date(pc: dict, dash_date: str) -> dict:
    rows, state, error = _public_machine_rows_cached(pc, dash_date)
    if state != "ok":
        return {
            "source_state": state, "error": error,
            "tighten_total": 0, "board_total": 0, "ng": 0,
            "ng_rate": 0.0, "fasten_pass_rate": 0.0,
            "avg_torque": None,
        }

    tighten_total = len(rows)
    ng = sum(1 for row in rows if not row["_is_ok"])
    ok = tighten_total - ng
    board_total = len({row["_board_sn"] for row in rows if row["_board_sn"]})
    ng_rate = ng / tighten_total * 100.0 if tighten_total else 0.0
    pass_rate = ok / tighten_total * 100.0 if tighten_total else 0.0

    torque_values = [row["_torque"] for row in rows if row.get("_torque") is not None]
    avg_torque = sum(torque_values) / len(torque_values) if torque_values else None

    return {
        "source_state": "ok", "error": "",
        "tighten_total": tighten_total, "board_total": board_total,
        "ng": ng, "ng_rate": round(ng_rate, 4),
        "fasten_pass_rate": round(pass_rate, 4),
        "avg_torque": round(avg_torque, 4) if avg_torque is not None else None,
    }


def _public_machine_with_fallback(pc: dict, requested_date: str) -> dict:
    requested = datetime.strptime(requested_date, "%Y-%m-%d").date()
    current = _public_machine_kpi_for_date(pc, requested_date)

    if current["source_state"] == "ok" and current["tighten_total"] > 0:
        return {**current, "display_date": requested_date, "today_has_data": True,
                "is_historical": False, "days_old": 0}

    if current["source_state"] == "connection_error":
        return {**current, "display_date": requested_date, "today_has_data": False,
                "is_historical": False, "days_old": 0}

    for days_old in range(1, PUBLIC_FALLBACK_DAYS + 1):
        d = (requested - timedelta(days=days_old)).strftime("%Y-%m-%d")
        old = _public_machine_kpi_for_date(pc, d)
        if old["source_state"] == "ok" and old["tighten_total"] > 0:
            return {**old, "source_state": "historical", "display_date": d,
                    "today_has_data": False, "is_historical": True,
                    "days_old": days_old}

    return {**current, "source_state": "no_data", "display_date": requested_date,
            "today_has_data": False, "is_historical": False, "days_old": 0}


def _public_latest_production(requested_date: str) -> dict:
    requested = datetime.strptime(requested_date, "%Y-%m-%d").date()
    for days_old in range(1, PUBLIC_LATEST_LOOKBACK_DAYS + 1):
        work_date = (requested - timedelta(days=days_old)).strftime("%Y-%m-%d")
        results = []
        for pc in PC_CONFIG:
            x = _public_machine_kpi_for_date(pc, work_date)
            if x["source_state"] == "ok" and x["tighten_total"] > 0:
                results.append(x)
        if not results:
            continue

        tightens = sum(x["tighten_total"] for x in results)
        ng = sum(x["ng"] for x in results)
        ok = tightens - ng
        # Same board passes through several machines; use the maximum machine board count.
        boards = max(x["board_total"] for x in results)
        return {
            "exists": True, "data_date": work_date, "days_old": days_old,
            "machine_count": len(results), "board_total": boards,
            "tighten_total": tightens, "ng": ng,
            "fasten_pass_rate": round(ok / tightens * 100.0, 4) if tightens else 0.0,
        }
    return {"exists": False, "data_date": "", "days_old": None,
            "machine_count": 0, "board_total": 0, "tighten_total": 0,
            "ng": 0, "fasten_pass_rate": 0.0}


# =========================================================
# BIT-LIFE PREDICTION (ported from Line 3, generalized to every machine)
# =========================================================
def _daterange_inclusive(start_date: str, end_date: str):
    start = datetime.strptime(start_date, "%Y-%m-%d").date()
    end = datetime.strptime(end_date, "%Y-%m-%d").date()
    if start > end:
        start, end = end, start
    current = start
    while current <= end:
        yield current.strftime("%Y-%m-%d")
        current += timedelta(days=1)


def _mean_safe(values):
    clean = [float(v) for v in values if v is not None]
    return sum(clean) / len(clean) if clean else None


def _normalize_driver_id(value) -> str:
    """'2', '2.0' and ' 2 ' all become '2'. Blank means a single-driver file."""
    text = str(value or "").strip()
    if not text:
        return "1"
    number = parse_int_safe(text)
    return str(number) if number is not None else text


def _driver_sort_key(driver_id: str):
    number = parse_int_safe(driver_id)
    return (0, number, "") if number is not None else (1, 0, str(driver_id))


def _driver_label(pc_key: str, driver_id: str) -> str:
    return DRIVER_LABELS.get(pc_key, {}).get(str(driver_id)) or f"Driver {driver_id}"


_RE_BIT_CHANGE = re.compile(
    r"^\s*(\d{4}[-_/]\d{2}[-_/]\d{2})(?:[ T]+(\d{1,2}):(\d{2})(?::(\d{2}))?)?\s*$")


def _parse_bit_change(value) -> tuple:
    """
    "2026-11-02"           -> ("2026-11-02", "")
    "2026-11-02 09:34"     -> ("2026-11-02", "09:34:00")
    "2026-11-02 9:34:15"   -> ("2026-11-02", "09:34:15")
    """
    m = _RE_BIT_CHANGE.match(str(value or ""))
    if not m:
        raise ValueError(f"bad bit change value {value!r}, use 'YYYY-MM-DD' or 'YYYY-MM-DD HH:MM'")
    day = normalize_to_dash_date(m.group(1).replace("/", "-"))
    if m.group(2) is None:
        return day, ""
    hh, mm, ss = int(m.group(2)), int(m.group(3)), int(m.group(4) or 0)
    if hh > 23 or mm > 59 or ss > 59:
        raise ValueError(f"bad time in bit change value {value!r}")
    return day, f"{hh:02d}:{mm:02d}:{ss:02d}"


def _bit_change_values(value) -> list:
    """A config value (one string or a list of strings) -> list of strings."""
    if not value:
        return []
    if isinstance(value, (list, tuple)):
        return [v for v in value if v]
    return [value]


def _bit_change_for(pc_key: str, driver_id: str = "", as_of: str = None) -> tuple:
    """
    (date, time) of the bit that was on this driver at the end of `as_of`
    (YYYY-MM-DD; default: the latest change). That is the latest recorded
    change on or before `as_of`, else the machine's "default" (go-live).
    """
    cfg = BIT_CHANGE_DATES.get(pc_key, DEFAULT_BIT_CHANGE_DATE)
    if isinstance(cfg, dict):
        default = cfg.get("default") or DEFAULT_BIT_CHANGE_DATE
        own = _bit_change_values(cfg.get(str(driver_id)))
    else:
        default, own = cfg, []
    changes = sorted(_parse_bit_change(v) for v in own)
    if as_of:
        changes = [c for c in changes if c[0] <= as_of]
    return changes[-1] if changes else _parse_bit_change(default)


def _bit_change_date_for(pc_key: str, driver_id: str = "", as_of: str = None) -> str:
    return _bit_change_for(pc_key, driver_id, as_of)[0]


def _bit_change_time_for(pc_key: str, driver_id: str = "", as_of: str = None) -> str:
    """"HH:MM:SS" if the change has a time of day, else ""."""
    return _bit_change_for(pc_key, driver_id, as_of)[1]


def _earliest_bit_change_date(pc_key: str, as_of: str = None) -> str:
    """First day any driver's current (as of `as_of`) bit was in use."""
    cfg = BIT_CHANGE_DATES.get(pc_key, DEFAULT_BIT_CHANGE_DATE)
    if not isinstance(cfg, dict):
        return _parse_bit_change(cfg)[0]
    dates = [_bit_change_date_for(pc_key, "", as_of)]  # default
    dates += [_bit_change_date_for(pc_key, drv, as_of) for drv in cfg if drv != "default"]
    return min(dates)


# ---------------------------------------------------------
# bit_changes.json: record bit changes WITHOUT restarting the dashboard
# ---------------------------------------------------------
# The first time the dashboard starts, BIT_CHANGE_DATES above is written to
# bit_changes.json (next to app.py). From then on that file is the one that
# counts: edit it, save, and the next page refresh (within 30 s) uses it.
# No restart, and the history already loaded stays in memory.
#
#   {
#     "default": "2026-10-01",
#     "Screw2": {"2": ["2026-11-02 09:34"], "4": ["2026-11-05 14:20"]}
#   }
#
# - Machines can be written as "Screw1" or "PC1"; driver IDs as "2".
# - Every change: ADD the new time to that driver's list (keep the old ones).
# - A typo (missing comma, bad date) does not break the page: the dashboard
#   keeps the last good settings and shows the error on the Bit prediction tab
#   and at /api/bit_changes.
# - Delete the file to rebuild it from BIT_CHANGE_DATES in app.py.
BIT_CHANGES_FILE = BASE_DIR / "bit_changes.json"
_bit_changes_lock = threading.Lock()
_bit_changes_state = {"mtime": None, "loaded_at": "", "error": "", "source": "app.py"}


def _bit_changes_as_json() -> dict:
    """Current BIT_CHANGE_DATES in the file format (machine display names)."""
    out = {
        "_how_to": [
            "When a bit is changed: add \"YYYY-MM-DD HH:MM\" to that driver's list, then save.",
            "The dashboard picks it up on the next refresh; no restart needed.",
            "default = start of the bit history for drivers with no recorded change.",
        ],
        "default": DEFAULT_BIT_CHANGE_DATE,
    }
    for pc in PC_CONFIG:
        cfg = BIT_CHANGE_DATES.get(pc["pc_key"]) or {}
        if not isinstance(cfg, dict):
            cfg = {"default": cfg}
        entry = {}
        if cfg.get("default") and cfg.get("default") != DEFAULT_BIT_CHANGE_DATE:
            entry["default"] = cfg["default"]
        for drv, value in cfg.items():
            if drv != "default":
                entry[str(drv)] = _bit_change_values(value)
        out[pc["display"]] = entry
    return out


def _parse_bit_changes_json(obj) -> tuple:
    """File content -> (default, BIT_CHANGE_DATES). Raises ValueError with a readable message."""
    if not isinstance(obj, dict):
        raise ValueError("the file must be one { ... } object")
    default = str(obj.get("default") or DEFAULT_BIT_CHANGE_DATE)
    _parse_bit_change(default)
    names = {}
    for pc in PC_CONFIG:
        names[pc["pc_key"].lower()] = pc["pc_key"]
        names[pc["display"].lower().replace(" ", "")] = pc["pc_key"]
    cfg = {pc["pc_key"]: {"default": default} for pc in PC_CONFIG}
    for name, drivers in obj.items():
        if name.startswith("_") or name == "default":
            continue
        key = names.get(str(name).lower().replace(" ", ""))
        if not key:
            raise ValueError(f'unknown machine "{name}" (use one of: '
                             + ", ".join(pc["display"] for pc in PC_CONFIG) + ")")
        if not isinstance(drivers, dict):
            raise ValueError(f'"{name}" must be {{ "driver id": ["YYYY-MM-DD HH:MM", ...] }}')
        for drv, value in drivers.items():
            if str(drv).startswith("_"):
                continue
            if str(drv) == "default":
                _parse_bit_change(value)
                cfg[key]["default"] = str(value)
                continue
            values = [str(v) for v in _bit_change_values(value)]
            for v in values:
                try:
                    d, _t = _parse_bit_change(v)
                    datetime.strptime(d, "%Y-%m-%d")
                except ValueError as exc:
                    raise ValueError(f"{name} driver {drv}: {exc}")
            cfg[key][str(drv)] = values
    return default, cfg


def reload_bit_changes(force: bool = False):
    """Load bit_changes.json if it changed since the last look (cheap: one stat)."""
    global DEFAULT_BIT_CHANGE_DATE, BIT_CHANGE_DATES
    path = BIT_CHANGES_FILE
    if not path:            # replay / back-test scripts switch this off
        return
    with _bit_changes_lock:
        try:
            mtime = path.stat().st_mtime
        except FileNotFoundError:
            try:
                text = json.dumps(_bit_changes_as_json(), ensure_ascii=False, indent=2)
                # one line per driver: "2": ["2026-11-02 09:34", "2026-12-01 08:00"]
                text = re.sub(r'\[\s*((?:"[^"]*",?\s*)*)\]',
                              lambda m: "[" + ", ".join(re.findall(r'"[^"]*"', m.group(1))) + "]", text)
                path.write_text(text, encoding="utf-8")
                mtime = path.stat().st_mtime
                app.logger.info("Created %s from BIT_CHANGE_DATES in app.py", path.name)
            except Exception as exc:
                _bit_changes_state["error"] = f"Unable to create {path.name}: {exc}"
                return
        if not force and mtime == _bit_changes_state["mtime"]:
            return
        try:
            obj = json.loads(path.read_text(encoding="utf-8-sig"))
            default, cfg = _parse_bit_changes_json(obj)
        except Exception as exc:
            _bit_changes_state.update(
                mtime=mtime,
                error=f"{path.name} has an error, still using the previous bit changes: {exc}")
            app.logger.error(_bit_changes_state["error"])
            return
        DEFAULT_BIT_CHANGE_DATE, BIT_CHANGE_DATES = default, cfg
        _bit_changes_state.update(mtime=mtime, error="", source=path.name,
                                  loaded_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        app.logger.info("Loaded bit changes from %s", path.name)


@app.before_request
def _hot_reload_bit_changes():
    reload_bit_changes()


reload_bit_changes()


def _bit_alert_thresholds(pc_key: str = "", driver_id=None) -> dict:
    watch, replacement = ng_thresholds(pc_key, driver_id)
    return {
        "watch_ng_rate": watch,
        "replacement_ng_rate": replacement,
        "watch_remaining_ratio": BIT_REMAINING_LIFE_WATCH_RATIO,
        "attention_remaining_ratio": BIT_REMAINING_LIFE_ATTENTION_RATIO,
        "watch_days": BIT_REPLACEMENT_WATCH_DAYS,
        "attention_days": BIT_REPLACEMENT_ATTENTION_DAYS,
        "minimum_sample": PUBLIC_MIN_TIGHTEN_TOTAL,
        "prediction_min_confidence": BIT_PREDICTION_ALERT_MIN_CONFIDENCE,
    }


def _driver_totals(driver_rows: list, work_date: str) -> dict:
    count = len(driver_rows)
    ng = sum(1 for row in driver_rows if not row["_is_ok"])
    return {
        "date": work_date,
        "daily_count": count,
        "daily_ng": ng,
        "daily_ng_rate": ng / count * 100.0 if count else 0.0,
        "daily_avg_torque": _mean_safe([row.get("_torque") for row in driver_rows]),
    }


def _rows_by_driver(pc: dict, rows: list) -> dict:
    allowed = BIT_DRIVERS.get(pc["pc_key"])
    by_driver = defaultdict(list)
    for row in rows:
        drv = row.get("_driver", "1")
        if allowed and drv not in allowed:
            continue
        by_driver[drv].append(row)
    return by_driver


def _driver_day_stats(pc: dict, work_date: str, after_time: dict = None):
    """
    Per-driver totals for one machine-day, for the bit-life history:
        ({driver_id: {"date", "daily_count", "daily_ng", "daily_ng_rate",
                      "daily_avg_torque"}}, state)
    after_time = {driver_id: "HH:MM:SS"}: for those drivers count only the
    tightenings from that time on (the day a bit was changed).
    Past days are cached here (a few numbers per driver), so the full rows
    do not have to stay in memory.
    """
    after_time = after_time or {}
    is_live = work_date >= date.today().strftime("%Y-%m-%d")
    cache_key = (pc["pc_key"], work_date, tuple(sorted(after_time.items())))
    if not is_live:
        with _row_cache_lock:
            cached = _driver_day_cache.get(cache_key)
        if cached is not None:
            return cached

    rows, state, _ = _public_machine_rows_cached(pc, work_date)
    stats_by_driver = {}
    if state == "ok" and rows:
        for driver_id, driver_rows in _rows_by_driver(pc, rows).items():
            cut = after_time.get(driver_id)
            if cut:
                driver_rows = [r for r in driver_rows if (r.get("_dt") or "")[11:19] >= cut]
            if driver_rows:
                stats_by_driver[driver_id] = _driver_totals(driver_rows, work_date)

    result = (stats_by_driver, state)
    if not is_live and state in ("ok", "no_data"):
        with _row_cache_lock:
            _driver_day_cache[cache_key] = result
    return result


def _collect_driver_history(pc: dict, current_date: str):
    """
    Per-driver daily history of the bit each driver had on `current_date`:
    from that bit's install (date and time) up to `current_date`. Viewing
    an older date therefore uses the bit that was on the machine then.

    If the machine API fails partway through, the scan stops immediately.
    Returns: (history_by_driver, today_by_driver, history_complete)
    """
    pc_key = pc["pc_key"]
    history = defaultdict(list)
    today = {}
    complete = True
    start = _earliest_bit_change_date(pc_key, current_date)
    if current_date < start:
        return history, today, complete

    installed = {}  # driver -> (date, time) of its bit as of current_date

    def bit_of(driver_id):
        if driver_id not in installed:
            installed[driver_id] = _bit_change_for(pc_key, driver_id, current_date)
        return installed[driver_id]

    for work_date in _daterange_inclusive(start, current_date):
        stats_by_driver, state = _driver_day_stats(pc, work_date)
        if state == "connection_error":
            complete = False
            break

        # Drivers whose bit went in during this day: count only after the change.
        after_time = {drv: bit_of(drv)[1] for drv in stats_by_driver
                      if bit_of(drv)[0] == work_date and bit_of(drv)[1]}
        if after_time:
            stats_by_driver = dict(stats_by_driver)
            partial, _ = _driver_day_stats(pc, work_date, after_time)
            for drv in after_time:
                if drv in partial:
                    stats_by_driver[drv] = partial[drv]
                else:
                    stats_by_driver.pop(drv, None)

        for driver_id, stats in stats_by_driver.items():
            if work_date < bit_of(driver_id)[0]:
                continue  # before this driver's current bit was installed
            history[driver_id].append(dict(stats))
            if work_date == current_date:
                today[driver_id] = stats

    return history, today, complete


def _bit_replace_target(pc_key: str, driver_id) -> int:
    """Planned bit life in screws (0 = no plan, use the NG-trend prediction)."""
    cfg = BIT_REPLACE_AT_SCREWS.get(pc_key) or {}
    return int(cfg.get(str(driver_id)) or cfg.get("default") or 0)


def _bit_failure_signals(pc: dict, current_date: str, driver_ids) -> dict:
    """
    Fast bit-failure detection for each driver of one machine.

    Two checks on the most recent tightenings done with the driver's current bit:
      - short-term NG rate (all reasons) over the last BIT_FAIL_WINDOW
        tightenings vs. the fixed limit in BIT_SHORT_TERM_NG_LIMIT;
      - failure-reason NG (BIT_FAILURE_REASONS, e.g. free-spin) vs. that
        bit's own baseline (machines listed there only).
    Returns {driver_id: {...}}; empty when neither check is configured.
    """
    pc_key = pc["pc_key"]
    fail_reasons = BIT_FAILURE_REASONS.get(pc_key) or set()
    driver_ids = [d for d in driver_ids if fail_reasons or _short_term_limit(pc_key, d)]
    if not driver_ids:
        return {}
    installed = {d: _bit_change_for(pc_key, d, current_date) for d in driver_ids}

    def day_flags(work_date):
        """{driver: [(any NG, failure-reason NG) per tightening, in time order]}, new bit only."""
        rows, state, _ = _public_machine_rows_cached(pc, work_date)
        out = defaultdict(list)
        if state != "ok" or not rows:
            return out
        for r in sorted(rows, key=lambda x: x.get("_dt") or ""):
            d = r.get("_driver", "1")
            if d not in installed:
                continue
            ch_date, ch_time = installed[d]
            if work_date < ch_date:
                continue
            if work_date == ch_date and ch_time and (r.get("_dt") or "")[11:19] < ch_time:
                continue
            is_ng = not r["_is_ok"]
            out[d].append((int(is_ng), int(is_ng and r.get("_reason_en") in fail_reasons)))
        return out

    # --- recent tightenings: walk back from current_date until enough rows
    recent = {d: [] for d in driver_ids}
    need = max(BIT_DRIFT_WINDOW, BIT_FAIL_WINDOW) if fail_reasons else BIT_FAIL_WINDOW
    earliest = min(v[0] for v in installed.values()) if installed else current_date
    day = datetime.strptime(current_date, "%Y-%m-%d").date()
    stop = datetime.strptime(earliest, "%Y-%m-%d").date()
    for _ in range(21):  # at most three weeks back
        if day < stop or all(len(v) >= need for v in recent.values()):
            break
        flags = day_flags(day.strftime("%Y-%m-%d"))
        for d in driver_ids:
            if len(recent[d]) < need:
                recent[d] = flags.get(d, []) + recent[d]
        day -= timedelta(days=1)

    # --- baseline: first tightenings of this bit (computed once per bit)
    signals = {}
    base_need = BIT_BASELINE_SKIP + BIT_BASELINE_SCREWS
    for d in driver_ids:
        signal = {}
        # ---- short-term NG rate (all reasons), fixed per-driver limit
        st_limit = _short_term_limit(pc_key, d)
        if st_limit:
            last_all = [f[0] for f in recent[d][-BIT_FAIL_WINDOW:]]
            st_rate = (sum(last_all) / len(last_all) * 100.0
                       if len(last_all) >= BIT_FAIL_WINDOW else None)
            signal.update({
                "short_term_rate": None if st_rate is None else round(st_rate, 2),
                "short_term_window": BIT_FAIL_WINDOW,
                "short_term_limit": st_limit,
                "short_term_alarm": st_rate is not None and st_rate >= st_limit,
            })
        if not fail_reasons:
            signals[d] = signal
            continue

        # ---- failure-reason NG vs. this bit's own baseline
        key = (pc_key, d, installed[d])
        with _row_cache_lock:
            baseline = _bit_baseline_cache.get(key)
        if baseline is None:
            first = []
            bday = datetime.strptime(installed[d][0], "%Y-%m-%d").date()
            end = datetime.strptime(current_date, "%Y-%m-%d").date()
            while bday <= end and len(first) < base_need:
                first += [f[1] for f in day_flags(bday.strftime("%Y-%m-%d")).get(d, [])]
                bday += timedelta(days=1)
            if len(first) >= base_need:
                window = first[BIT_BASELINE_SKIP:base_need]
                baseline = min(BIT_BASELINE_MAX,
                               max(BIT_BASELINE_MIN, sum(window) / len(window) * 100.0))
                with _row_cache_lock:
                    _bit_baseline_cache[key] = baseline
        own_baseline = baseline is not None
        base = baseline if own_baseline else BIT_BASELINE_DEFAULT

        flags = [f[1] for f in recent[d]]
        last = flags[-BIT_FAIL_WINDOW:]
        long = flags[-BIT_DRIFT_WINDOW:]
        fail_rate = sum(last) / len(last) * 100.0 if len(last) >= BIT_FAIL_WINDOW else None
        drift_rate = sum(long) / len(long) * 100.0 if len(long) >= BIT_DRIFT_WINDOW else None
        fail_limit = max(BIT_FAIL_FACTOR * base, base + BIT_FAIL_ADD)
        drift_limit = max(BIT_DRIFT_FACTOR * base, base + BIT_DRIFT_ADD)
        signals[d] = signal
        signal.update({
            "reasons": sorted(fail_reasons),
            "baseline_rate": round(base, 2),
            "baseline_is_own": own_baseline,
            "recent_rate": None if fail_rate is None else round(fail_rate, 2),
            "recent_window": BIT_FAIL_WINDOW,
            "fail_limit": round(fail_limit, 2),
            "failed": fail_rate is not None and fail_rate >= fail_limit,
            "drift_rate": None if drift_rate is None else round(drift_rate, 2),
            "drift_window": BIT_DRIFT_WINDOW,
            "drift_limit": round(drift_limit, 2),
            "drifting": drift_rate is not None and drift_rate >= drift_limit,
        })
    return signals


def _predict_driver_bit(pc: dict, driver_id: str, daily_history: list, today_stats,
                        current_date: str, history_complete: bool,
                        failure_signal: dict = None) -> dict:
    """
    Bit-life prediction for ONE driver, without a composite risk score.

    Method (same as Line 3):
      1. One daily NG rate per production day since this driver's bit change.
      2. Convert daily production into cumulative screw count.
      3. Smooth NG rate with a three-production-day screw-count-weighted rate.
      4. Fit: smoothed NG rate = intercept + slope * cumulative screw count
      5. Solve for the cumulative count where the fitted NG rate reaches
         this driver's replacement threshold (NG_THRESHOLDS).
    """
    change_date = _bit_change_date_for(pc["pc_key"], driver_id, current_date)
    current_dt = datetime.strptime(current_date, "%Y-%m-%d").date()
    change_dt = datetime.strptime(change_date, "%Y-%m-%d").date()
    running_days = max(0, (current_dt - change_dt).days)

    daily_history = [dict(day) for day in daily_history]
    accumulated_count = 0
    for day in daily_history:
        accumulated_count += int(day["daily_count"])
        day["cumulative_count"] = accumulated_count

    today_total = int(today_stats["daily_count"]) if today_stats else 0
    today_ng_rate = float(today_stats["daily_ng_rate"]) if today_stats else 0.0
    today_avg_torque = today_stats.get("daily_avg_torque") if today_stats else None

    prediction_threshold = ng_thresholds(pc["pc_key"], driver_id)[1]

    # Three-production-day screw-count-weighted NG-rate trend.
    trend_points = []
    for idx in range(len(daily_history)):
        window = daily_history[max(0, idx - 2): idx + 1]
        window_total = sum(int(day["daily_count"]) for day in window)
        window_ng = sum(int(day["daily_ng"]) for day in window)
        smoothed = window_ng / window_total * 100.0 if window_total else 0.0
        daily_history[idx]["smoothed_ng_rate"] = smoothed
        trend_points.append({
            "x": float(daily_history[idx]["cumulative_count"]),
            "y": float(smoothed),
        })

    fitted_by_idx = {}
    estimated_bit_life = None
    remaining_life = None
    remaining_life_ratio = None
    predicted_replacement_date = ""
    days_to_replacement = None
    prediction_confidence = 0
    prediction_r_squared = None
    prediction_slope_per_100k = None
    # Known from the first production day, even before a model can be fitted.
    latest_smoothed_ng_rate = round(trend_points[-1]["y"], 4) if trend_points else None
    prediction_status = "COLLECTING DATA"

    if not history_complete:
        prediction_status = "DATA CONNECTION ISSUE"

    elif len(trend_points) >= BIT_MIN_PRODUCTION_DAYS_FOR_PREDICTION:
        xs = [p["x"] for p in trend_points]
        ys = [p["y"] for p in trend_points]
        x_mean = sum(xs) / len(xs)
        y_mean = sum(ys) / len(ys)
        sxx = sum((x - x_mean) ** 2 for x in xs)
        sxy = sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys))

        if sxx > 0:
            slope = sxy / sxx
            intercept = y_mean - slope * x_mean
            fitted = [intercept + slope * x for x in xs]
            fitted_by_idx = {i: v for i, v in enumerate(fitted)}

            ss_res = sum((a - p) ** 2 for a, p in zip(ys, fitted))
            ss_tot = sum((a - y_mean) ** 2 for a in ys)
            r_squared = max(0.0, min(1.0, 1.0 - ss_res / ss_tot)) if ss_tot > 1e-12 else 0.0

            prediction_r_squared = round(r_squared, 4)
            prediction_slope_per_100k = round(slope * 100000.0, 4)
            latest_smoothed_ng_rate = round(ys[-1], 4)

            if ys[-1] >= prediction_threshold:
                estimated_bit_life = accumulated_count
                remaining_life = 0
                remaining_life_ratio = 0.0
                predicted_replacement_date = current_date
                days_to_replacement = 0
                prediction_status = f"{prediction_threshold:g}% THRESHOLD REACHED"

            elif slope > 0:
                crossing_count = (prediction_threshold - intercept) / slope
                crossing_count = max(float(accumulated_count), crossing_count)

                estimated_bit_life = int(round(crossing_count))
                remaining_life = max(0, estimated_bit_life - accumulated_count)
                remaining_life_ratio = (
                    remaining_life / estimated_bit_life if estimated_bit_life > 0 else None
                )
                prediction_status = "PREDICTED"

                # This driver's production pace over the most recent 14 calendar days.
                pace_start = max(change_dt, current_dt - timedelta(days=13))
                pace_days = max(1, (current_dt - pace_start).days + 1)
                recent_count = sum(
                    int(day["daily_count"])
                    for day in daily_history
                    if datetime.strptime(day["date"], "%Y-%m-%d").date() >= pace_start
                )
                recent_calendar_pace = recent_count / pace_days

                if recent_calendar_pace > 0:
                    days_to_replacement = math.ceil(remaining_life / recent_calendar_pace)
                    predicted_replacement_date = (
                        current_dt + timedelta(days=days_to_replacement)
                    ).strftime("%Y-%m-%d")

            else:
                prediction_status = "NO UPWARD NG TREND"

            # Confidence describes model reliability, not failure probability.
            sample_factor = min(1.0, len(trend_points) / 15.0)
            trend_factor = 1.0 if slope > 0 else 0.0
            confidence = 25.0 * sample_factor + 55.0 * r_squared + 20.0 * trend_factor

            if (
                estimated_bit_life is not None
                and accumulated_count > 0
                and estimated_bit_life > accumulated_count * 2.5
            ):
                confidence *= 0.70

            prediction_confidence = max(0, min(95, round(confidence)))

    # ---- Planned replacement (BIT_REPLACE_AT_SCREWS) replaces the trend forecast.
    prediction_mode = "trend"
    replace_at = _bit_replace_target(pc["pc_key"], driver_id)
    if replace_at and history_complete:
        prediction_mode = "scheduled"
        estimated_bit_life = replace_at
        remaining_life = max(0, replace_at - accumulated_count)
        remaining_life_ratio = remaining_life / replace_at
        prediction_confidence = 100      # a plan, not an estimate
        if remaining_life <= 0:
            prediction_status = f"PLANNED LIFE REACHED ({replace_at:,} screws)"
            predicted_replacement_date = current_date
            days_to_replacement = 0
        else:
            prediction_status = f"PLANNED AT {replace_at:,} SCREWS"
            predicted_replacement_date = ""
            days_to_replacement = None
            # This driver's production pace over the most recent 14 calendar days.
            pace_start = max(change_dt, current_dt - timedelta(days=13))
            pace_days = max(1, (current_dt - pace_start).days + 1)
            recent_count = sum(
                int(day["daily_count"]) for day in daily_history
                if datetime.strptime(day["date"], "%Y-%m-%d").date() >= pace_start
            )
            if recent_count > 0:
                days_to_replacement = math.ceil(remaining_life / (recent_count / pace_days))
                predicted_replacement_date = (
                    current_dt + timedelta(days=days_to_replacement)
                ).strftime("%Y-%m-%d")

    explanation_points = []
    for idx, day in enumerate(daily_history):
        explanation_points.append({
            "date": day["date"],
            "daily_count": int(day["daily_count"]),
            "daily_ng": int(day["daily_ng"]),
            "daily_ng_rate": round(float(day["daily_ng_rate"]), 4),
            "daily_avg_torque": (
                None if day.get("daily_avg_torque") is None
                else round(float(day["daily_avg_torque"]), 4)
            ),
            "cumulative_count": int(day["cumulative_count"]),
            "smoothed_ng_rate": (
                None if day.get("smoothed_ng_rate") is None
                else round(float(day["smoothed_ng_rate"]), 4)
            ),
            "fitted_ng_rate": (
                round(float(fitted_by_idx[idx]), 4) if idx in fitted_by_idx else None
            ),
        })

    return {
        "pc_key": pc["pc_key"],
        "machine": pc["display"],
        "driver_id": driver_id,
        "driver_label": _driver_label(pc["pc_key"], driver_id),
        "installed_date": change_date,
        "installed_time": _bit_change_time_for(pc["pc_key"], driver_id, current_date)[:5],
        "running_days": running_days,
        "running_count": accumulated_count,
        "history_complete": history_complete,
        "today_ng_rate": round(today_ng_rate, 4),
        "today_avg_torque": None if today_avg_torque is None else round(today_avg_torque, 4),
        "current_sample_count": today_total,
        "prediction_threshold_ng_rate": prediction_threshold,
        "latest_smoothed_ng_rate": latest_smoothed_ng_rate,
        "estimated_bit_life": estimated_bit_life,
        "remaining_life": remaining_life,
        "remaining_life_ratio": (
            None if remaining_life_ratio is None else round(remaining_life_ratio, 6)
        ),
        "predicted_replacement_date": predicted_replacement_date,
        "days_to_replacement": days_to_replacement,
        "prediction_confidence": prediction_confidence,
        "prediction_status": prediction_status,
        "prediction_mode": prediction_mode,
        "replace_at_screws": replace_at or None,
        "failure_signal": failure_signal,
        "prediction_production_days": len(daily_history),
        "prediction_r_squared": prediction_r_squared,
        "prediction_slope_per_100k": prediction_slope_per_100k,
        "explanation_points": explanation_points,
        "alert_thresholds": _bit_alert_thresholds(pc["pc_key"], driver_id),
        "prediction_method": (
            "3-production-day screw-count-weighted NG-rate trend "
            "versus cumulative running count"
        ),
    }


def calculate_bit_health(pc: dict, current_date: str) -> dict:
    """
    Bit-life prediction for every driver (電批ID) on one machine.

    Returns a machine bundle:
      {"pc_key", "machine", "history_complete", "drivers": [one prediction per driver]}
    Drivers are discovered from the data, so a machine with 2, 4 or 6
    drivers needs no extra configuration.
    """
    current_date = normalize_to_dash_date(current_date)
    history, today, complete = _collect_driver_history(pc, current_date)
    driver_ids = sorted(history.keys(), key=_driver_sort_key)
    signals = _bit_failure_signals(pc, current_date, driver_ids) if complete else {}
    drivers = [
        _predict_driver_bit(pc, driver_id, history[driver_id], today.get(driver_id),
                            current_date, complete, signals.get(driver_id))
        for driver_id in driver_ids
    ]
    return {
        "pc_key": pc["pc_key"],
        "machine": pc["display"],
        "history_complete": complete,
        "driver_count": len(drivers),
        "drivers": drivers,
    }


def _placeholder_bit_bundle(pc: dict) -> dict:
    """Used when the machine API is offline, so no history can be read."""
    return {
        "pc_key": pc["pc_key"],
        "machine": pc["display"],
        "history_complete": False,
        "driver_count": 0,
        "drivers": [],
    }


BIT_STATUS_MAP = {
    0: {"level": "normal", "status": "RUNNING NORMALLY",
        "recommendation": "Bit Condition Normal"},
    1: {"level": "watch", "status": "MONITOR BIT TREND",
        "recommendation": "Monitor NG Rate and Predicted Life"},
    2: {"level": "attention", "status": "ENGINEERING CHECK REQUIRED",
        "recommendation": "Inspect Bit and Prepare Replacement"},
    3: {"level": "critical", "status": "MAINTENANCE REQUIRED",
        "recommendation": "Replace Bit Soon"},
}


def _ng_rate_severity(tighten_total: int, ng_rate: float, watch: float, replacement: float):
    """
    Today's single-day NG-rate rule, shared by the machine total and each driver.
    One bad day is a reason to inspect (level 2), not to replace the bit:
    replacement (level 3) needs the 3-day smoothed trend, see _driver_severity.
    """
    if tighten_total > PUBLIC_MIN_TIGHTEN_TOTAL and ng_rate >= replacement:
        return 2, (f"Today's NG rate is {ng_rate:.2f}%, above the "
                   f"{replacement:.1f}% replacement threshold for one day.")
    if tighten_total > PUBLIC_MIN_TIGHTEN_TOTAL and ng_rate >= watch:
        return 1, (f"Today's NG rate is {ng_rate:.2f}%, above the "
                   f"{watch:.1f}% watch threshold.")
    return 0, ""


def _driver_severity(bit: dict):
    """
    Direct rules for one driver, using that driver's own thresholds
    (NG_THRESHOLDS). Two independent kinds of evidence:

    NG-rate rules (always active, need no bit-change history):
      Critical  : 3-day smoothed NG >= replacement threshold.
      Attention : today's NG >= replacement threshold (> 80 tightens).
      Watch     : today's NG >= watch threshold (> 80 tightens).

    Prediction rules (only when prediction_confidence >=
    BIT_PREDICTION_ALERT_MIN_CONFIDENCE):
      Critical  : predicted remaining life <= 0 while smoothed NG >= watch.
      Attention : remaining life <= 0 with normal NG, replacement within
                  3 days, or remaining life <= 20%.
      Watch     : replacement within 7 days, or remaining life <= 35%.

    Short-term rule (BIT_SHORT_TERM_NG_LIMIT, every driver):
      Attention : NG rate over the last 300 tightenings >= the driver's limit.

    Planned-life rule (BIT_REPLACE_AT_SCREWS):
      Attention : running count >= planned life.
      Watch     : running count >= BIT_REPLACE_WATCH_RATIO of it.
    """
    thresholds = bit.get("alert_thresholds") or _bit_alert_thresholds(
        bit.get("pc_key", ""), bit.get("driver_id"))
    watch = float(thresholds["watch_ng_rate"])
    replacement = float(thresholds["replacement_ng_rate"])
    smoothed = bit.get("latest_smoothed_ng_rate")
    if smoothed is None and bit.get("explanation_points"):
        # Fewer than BIT_MIN_PRODUCTION_DAYS_FOR_PREDICTION days: no fitted
        # model yet, but the smoothed NG trend is still known.
        smoothed = bit["explanation_points"][-1].get("smoothed_ng_rate")

    trusted = int(bit.get("prediction_confidence") or 0) >= BIT_PREDICTION_ALERT_MIN_CONFIDENCE
    remaining_life = bit.get("remaining_life") if trusted else None
    remaining_ratio = bit.get("remaining_life_ratio") if trusted else None
    days = bit.get("days_to_replacement") if trusted else None

    scheduled = bit.get("prediction_mode") == "scheduled"
    plan_left = bit.get("remaining_life") if scheduled else None
    plan_total = bit.get("replace_at_screws") or 0
    if scheduled:
        # Planned replacement has its own rules (end of this function);
        # the trend-forecast rules below do not apply.
        remaining_life = remaining_ratio = days = None
    signal = bit.get("failure_signal") or {}

    ng_sev, ng_reason = _ng_rate_severity(
        int(bit.get("current_sample_count", 0) or 0),
        float(bit.get("today_ng_rate", 0.0) or 0.0),
        watch, replacement,
    )

    severity = 0
    reasons = []

    life_zero = remaining_life is not None and int(remaining_life) <= 0
    trend_elevated = smoothed is not None and float(smoothed) >= watch

    if smoothed is not None and float(smoothed) >= replacement:
        severity = 3
        reasons.append(f"The 3-day smoothed NG trend is {float(smoothed):.2f}%, "
                       f"reaching the {replacement:.1f}% replacement threshold.")
    if life_zero and trend_elevated:
        severity = 3
        reasons.append("The predicted remaining bit life has reached zero "
                       f"and the smoothed NG trend ({float(smoothed):.2f}%) is above the watch level.")

    if severity < 3:
        if ng_sev == 2:
            severity = 2
            reasons.append(ng_reason)
        if life_zero:
            # The fitted line says end-of-life, but the actual NG trend is
            # still normal. Ask for an inspection instead of a bit change.
            severity = 2
            reasons.append("The trend model predicts end of bit life, but the current "
                           "smoothed NG is still normal. Inspect before replacing.")
        elif days is not None and int(days) <= BIT_REPLACEMENT_ATTENTION_DAYS:
            severity = 2
            reasons.append(f"Predicted replacement is within {int(days)} calendar day(s).")
        elif remaining_ratio is not None and float(remaining_ratio) <= BIT_REMAINING_LIFE_ATTENTION_RATIO:
            severity = 2
            reasons.append(f"Only {float(remaining_ratio) * 100:.1f}% of predicted bit life remains.")

    if severity < 2:
        if ng_sev == 1:
            severity = 1
            reasons.append(ng_reason)
        elif days is not None and int(days) <= BIT_REPLACEMENT_WATCH_DAYS:
            severity = 1
            reasons.append(f"Predicted replacement is within {int(days)} calendar day(s).")
        elif remaining_ratio is not None and float(remaining_ratio) <= BIT_REMAINING_LIFE_WATCH_RATIO:
            severity = 1
            reasons.append(f"{float(remaining_ratio) * 100:.1f}% of predicted bit life remains.")

    # ---- Fast failure detection (free-spin of the last tightenings)
    names = "/".join(signal.get("reasons") or [])
    if signal.get("failed"):
        severity = 3
        reasons.insert(0, f"{names} NG is {signal['recent_rate']:.1f}% over the last "
                          f"{signal['recent_window']} tightenings (this bit's normal level: "
                          f"{signal['baseline_rate']:.1f}%). The bit has most likely failed: replace it now.")
    elif signal.get("drifting") and severity < 1:
        severity = 1
        reasons.append(f"{names} NG is {signal['drift_rate']:.1f}% over the last "
                       f"{signal['drift_window']:,} tightenings, at least twice this bit's "
                       f"normal level ({signal['baseline_rate']:.1f}%).")

    # ---- Short-term NG rate of the last tightenings (BIT_SHORT_TERM_NG_LIMIT)
    if signal.get("short_term_alarm"):
        severity = max(severity, 2)
        reasons.insert(1 if signal.get("failed") else 0, f"NG is {signal['short_term_rate']:.1f}% over the last "
                          f"{signal['short_term_window']} tightenings, at or above this driver's "
                          f"short-term limit of {signal['short_term_limit']:.1f}%. Inspect the bit now.")

    # ---- Planned replacement by screw count
    if scheduled and plan_total:
        used = int(bit.get("running_count", 0) or 0)
        when = bit.get("predicted_replacement_date") or ""
        if plan_left is not None and int(plan_left) <= 0:
            severity = max(severity, 2)
            reasons.append(f"This bit has done {used:,} screws, past its planned life of "
                           f"{plan_total:,}. Replace it at the next opportunity.")
        elif used >= plan_total * BIT_REPLACE_WATCH_RATIO:
            severity = max(severity, 1)
            reasons.append(f"This bit has done {used:,} of its planned {plan_total:,} screws"
                           + (f"; replacement is due around {when}." if when else "."))

    return severity, reasons


def calculate_machine_alert(bundle: dict, machine_result: dict, machine_name: str) -> dict:
    """
    Machine status = the worst of:
      - the machine-wide NG-rate rule (all drivers combined), and
      - every driver's own bit status.
    Each driver's own status is written back into its prediction dict,
    so the driver table and the machine card always agree.
    """
    source_state = str(machine_result.get("source_state") or "")

    if source_state in ("connection_error", "no_data", "historical") or machine_result.get("is_historical"):
        if source_state == "connection_error":
            base = {"level": "offline", "status": "DATA CONNECTION ISSUE",
                    "recommendation": "Contact Automation Engineering", "severity": 3,
                    "reasons": [f"The {machine_name} machine data API cannot be reached."]}
        elif source_state == "no_data":
            base = {"level": "idle", "status": "NO RECENT PRODUCTION DATA",
                    "recommendation": "Wait for valid production data", "severity": 0,
                    "reasons": []}
        else:
            base = {"level": "idle", "status": "NO PRODUCTION DATA TODAY",
                    "recommendation": "Showing latest available production data", "severity": 0,
                    "reasons": []}
        for bit in bundle.get("drivers", []):
            bit["risk_level"] = base["level"]
            bit["synced_status"] = base["status"]
            bit["recommendation"] = base["recommendation"]
            bit["alert_reasons"] = []
        return base

    machine_watch, machine_replacement = ng_thresholds(bundle.get("pc_key", ""))
    machine_sev, machine_reason = _ng_rate_severity(
        int(machine_result.get("tighten_total", 0) or 0),
        float(machine_result.get("ng_rate", 0.0) or 0.0),
        machine_watch, machine_replacement,
    )
    overall = machine_sev
    reasons = [f"Machine total: {machine_reason}"] if machine_sev else []

    for bit in bundle.get("drivers", []):
        severity, driver_reasons = _driver_severity(bit)
        info = BIT_STATUS_MAP[severity]
        bit["risk_level"] = info["level"]
        bit["synced_status"] = info["status"]
        bit["recommendation"] = info["recommendation"]
        bit["alert_reasons"] = driver_reasons
        overall = max(overall, severity)
        reasons.extend(f"{bit['driver_label']}: {r}" for r in driver_reasons)

    return {**BIT_STATUS_MAP[overall], "severity": overall, "reasons": reasons}


def _compute_bit_health_all(dash_date: str, machine_results: dict) -> dict:
    """Run the three machines' history scans in parallel."""
    def work(pc):
        result = machine_results[pc["pc_key"]]
        if result["source_state"] == "connection_error":
            return pc["pc_key"], None
        # No production today -> the card shows the latest production day,
        # so the driver table (Today NG etc.) uses that same day.
        bit_date = result.get("display_date") or dash_date
        try:
            return pc["pc_key"], calculate_bit_health(pc, bit_date)
        except Exception:
            app.logger.exception("Unable to calculate bit health for %s", pc["pc_key"])
            return pc["pc_key"], None

    with ThreadPoolExecutor(max_workers=max(1, len(PC_CONFIG))) as pool:
        return dict(pool.map(work, PC_CONFIG))


def _warm_up_bit_history():
    """
    Fill the row cache in the background at startup so the first page load
    does not have to fetch every day x every machine from the machine APIs.
    """
    today_str = date.today().strftime("%Y-%m-%d")
    for pc in PC_CONFIG:
        try:
            calculate_bit_health(pc, today_str)
        except Exception:
            app.logger.exception("Bit-history warm-up failed for %s", pc["pc_key"])


def _load_public_snapshot():
    try:
        if not PUBLIC_SNAPSHOT_FILE.exists():
            return None
        obj = json.loads(PUBLIC_SNAPSHOT_FILE.read_text(encoding="utf-8"))
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            return None
        payload["is_snapshot"] = True
        payload["snapshot_saved_at"] = obj.get("saved_at", "")
        payload["overall_status"] = "LIVE DATA UNAVAILABLE — SHOWING LATEST SAVED DATA"
        payload["action_required_count"] = 0
        for machine in payload.get("machines", []):
            machine["show_action_note"] = False
        return payload
    except Exception:
        return None


def _save_public_snapshot(payload: dict):
    try:
        PUBLIC_SNAPSHOT_FILE.write_text(json.dumps({
            "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "payload": payload,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        app.logger.exception("Unable to save public dashboard snapshot")


# =========================================================
# PRODUCTION: shifts, boards, UPH, run rate and stops
# =========================================================
# Used by the Line Status TV (current shift) and the Engineering tab
# (events + per-shift table). All figures come from the same tightening rows
# as the pass rates (_public_machine_rows_cached), so nothing extra is read
# from the machines.
#
# Production day runs 07:00 -> 07:00 (Shift 1 -> 2 -> 3). Shift 3 rows sit in
# the NEXT calendar day's CSV; that is handled here.
SHIFTS = [
    {"no": 1, "name": "Shift 1", "start": "07:00", "end": "15:30"},
    {"no": 2, "name": "Shift 2", "start": "15:30", "end": "24:00"},
    {"no": 3, "name": "Shift 3", "start": "00:00", "end": "07:00"},
]
PRODUCTION_DAY_START = "07:00"
# Official breaks.
# Break time is not planned time, and a stop inside a break is not lost time.
BREAK_WINDOWS = [("11:30", "12:00"), ("19:30", "20:00")]
UPH_TARGET = 30            # boards per planned hour (example)
STOP_GAP_MIN = 10          # no tightening for this long = a stop
BOARD_GAP_MIN = 5          # same board SN again after this pause = a new visit (rework)
STATION_UPH_WINDOW_MIN = 60
HOURLY_NG_MIN_TIGHTENS = 30   # hourly NG % is only shown/judged with this many tightens
HOURLY_NG_EVENT_MIN_NG = 3    # an "NG above watch" event needs at least this many NG screws in the hour
# Order of the stations along the conveyor (drawn left to right on the TV).
# The line's output is counted at the last station that has data.
LINE_FLOW = ["PC1", "PC2", "PC3", "PC4", "PC5"]
OUTPUT_PC = "PC5"
STATUS_LOG_FILE = BASE_DIR / "line3_status_log.json"
STATUS_LOG_MAX = 500


def _hm(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def production_day_of(now: datetime) -> date:
    return (now - timedelta(minutes=_hm(PRODUCTION_DAY_START))).date()


def shift_windows(pday: date) -> list:
    """The production day's shifts as datetimes: [{no, name, start, end}]."""
    day0 = datetime.combine(pday, datetime.min.time())
    day_start = _hm(PRODUCTION_DAY_START)
    out = []
    for s in SHIFTS:
        a, b = _hm(s["start"]), _hm(s["end"])
        base = day0 + timedelta(days=1) if a < day_start else day0
        start = base + timedelta(minutes=a)
        end = base + timedelta(minutes=b)
        if end <= start:
            end += timedelta(days=1)
        out.append({"no": s["no"], "name": s["name"], "start": start, "end": end,
                    "label": f"{s['start']}–{'00:00' if s['end'] == '24:00' else s['end']}"})
    return out


def _break_spans(t0: datetime, t1: datetime) -> list:
    spans = []
    d = t0.date() - timedelta(days=1)
    while d <= t1.date():
        d0 = datetime.combine(d, datetime.min.time())
        for a, b in BREAK_WINDOWS:
            s, e = d0 + timedelta(minutes=_hm(a)), d0 + timedelta(minutes=_hm(b))
            if s < t1 and e > t0:
                spans.append((s, e))
        d += timedelta(days=1)
    return spans


def _break_minutes(t0: datetime, t1: datetime) -> float:
    if t1 <= t0:
        return 0.0
    return sum(max(0.0, (min(t1, e) - max(t0, s)).total_seconds() / 60)
               for s, e in _break_spans(t0, t1))


def _planned_minutes(t0: datetime, t1: datetime) -> float:
    if t1 <= t0:
        return 0.0
    return (t1 - t0).total_seconds() / 60 - _break_minutes(t0, t1)


def _station_rows(pc: dict, t0: datetime, t1: datetime, now: datetime):
    """
    One station's tightening rows in [t0, t1), sorted, as
    (time, board SN, is_ok). Reads every calendar-day CSV the span touches,
    but never a day after `now`. state: ok / no_data / connection_error.
    """
    out, states = [], []
    d = t0.date()
    last = min((t1 - timedelta(microseconds=1)).date(), now.date())
    while d <= last:
        rows, state, _ = _public_machine_rows_cached(pc, d.strftime("%Y-%m-%d"))
        states.append(state)
        for r in rows:
            s = r.get("_dt")
            if not s:
                continue
            try:
                t = datetime.fromisoformat(s)
            except ValueError:
                continue
            if t0 <= t < t1 and t <= now:
                out.append((t, r.get("_board_sn") or "", bool(r["_is_ok"])))
        d += timedelta(days=1)
    out.sort(key=lambda x: x[0])
    if "ok" in states:
        state = "ok"
    elif states and all(s == "connection_error" for s in states):
        state = "connection_error"
    else:
        state = "no_data"
    return out, state


def _board_visits(rows: list) -> list:
    """
    Start time of every board visit. A new visit starts when the board SN
    changes, or when the same SN comes back after BOARD_GAP_MIN (rework:
    counted again on purpose). Counting SN *changes* (not rows) matters:
    every screw of a board is one row.
    """
    starts, prev_sn, prev_t = [], None, None
    gap = timedelta(minutes=BOARD_GAP_MIN)
    for t, sn, _ok in rows:
        if prev_t is None or sn != prev_sn or (t - prev_t) >= gap:
            starts.append(t)
        prev_sn, prev_t = sn, t
    return starts


def _stops(times: list, t0: datetime, t1: datetime) -> list:
    """
    Gaps of STOP_GAP_MIN or more between tightenings inside [t0, t1).
    The shift start and `t1` count as boundaries, so idle time at the start
    of a shift (or right up to now) is a stop too. `lost` = gap minus break.
    """
    pts = [t0] + [t for t in times if t0 <= t < t1] + [t1]
    out = []
    for a, b in zip(pts, pts[1:]):
        gap = (b - a).total_seconds() / 60
        if gap < STOP_GAP_MIN:
            continue
        brk = _break_minutes(a, b)
        out.append({"start": a, "end": b, "minutes": round(gap, 1),
                    "break_minutes": round(brk, 1), "lost": round(max(0.0, gap - brk), 1),
                    "at_start": a == t0, "open": b == t1})
    return out


def _fmt_t(t: datetime) -> str:
    return t.strftime("%H:%M")


def _shift_metrics(win: dict, now: datetime, out_rows: list, visits: list,
                   station_rows: dict) -> dict:
    s0, s1 = win["start"], win["end"]
    e = min(now, s1)
    started = now > s0
    done = now >= s1
    planned_full = _planned_minutes(s0, s1)
    planned = _planned_minutes(s0, e) if started else 0.0
    stops = _stops([r[0] for r in out_rows], s0, e) if started else []
    stop_min = sum(x["lost"] for x in stops)
    running = max(0.0, planned - stop_min)
    boards = sum(1 for t in visits if s0 <= t < e)
    actual = boards / (planned / 60) if planned >= 5 else None
    run_rate = boards / (running / 60) if running >= 5 else None
    target_now = UPH_TARGET * planned / 60
    target_shift = UPH_TARGET * planned_full / 60
    remaining = max(0.0, planned_full - planned)
    projected = boards + (actual or 0) * remaining / 60 if started else None

    # clock hours of the shift
    hours = []
    h = s0.replace(minute=0, second=0, microsecond=0)
    while h < s1:
        a, b = max(h, s0), min(h + timedelta(hours=1), s1)
        state = "future" if now <= a else ("now" if now < b else "done")
        pm = _planned_minutes(a, b)
        bb = min(b, now)
        item = {
            "hour": h.strftime("%H:00"), "start": _fmt_t(a), "end": _fmt_t(b),
            "start_at": a.strftime("%Y-%m-%d %H:%M"),
            "state": state, "planned_minutes": round(pm, 1),
            "break_minutes": round(_break_minutes(a, b), 1),
            "target": round(UPH_TARGET * pm / 60, 1),
            "boards": None if state == "future" else sum(1 for t in visits if a <= t < bb),
            "ng": {},
        }
        if state != "future":
            for key, rows in station_rows.items():
                part = [r for r in rows if a <= r[0] < bb]
                n = len(part)
                ng = sum(1 for r in part if not r[2])
                item["ng"][key] = {"tightens": n, "ng": ng,
                                   "ng_rate": round(ng / n * 100, 2) if n >= HOURLY_NG_MIN_TIGHTENS else None}
        hours.append(item)
        h += timedelta(hours=1)

    return {
        "no": win["no"], "name": win["name"], "label": win["label"],
        "start": win["start"].strftime("%Y-%m-%d %H:%M"),
        "end": win["end"].strftime("%Y-%m-%d %H:%M"),
        "started": started, "done": done,
        "elapsed_ratio": round(min(1.0, max(0.0, (e - s0).total_seconds() / (s1 - s0).total_seconds())), 4) if started else 0.0,
        "breaks": [{"start": _fmt_t(max(a, s0)), "end": _fmt_t(min(b, s1)),
                    "from": round((max(a, s0) - s0).total_seconds() / (s1 - s0).total_seconds(), 4),
                    "to": round((min(b, s1) - s0).total_seconds() / (s1 - s0).total_seconds(), 4)}
                   for a, b in _break_spans(s0, s1)],
        "planned_minutes": round(planned, 1),
        "planned_minutes_full": round(planned_full, 1),
        "stop_minutes": round(stop_min, 1),
        "stop_count": len(stops),
        "running_minutes": round(running, 1),
        "running_pct": round(running / planned * 100, 1) if planned >= 5 else None,
        "boards": boards,
        "actual_uph": round(actual, 1) if actual is not None else None,
        "run_rate": round(run_rate, 1) if run_rate is not None else None,
        "target_uph": UPH_TARGET,
        "target_by_now": round(target_now),
        "target_shift": round(target_shift),
        "vs_target": boards - round(target_now),
        "projected_boards": round(projected) if projected is not None else None,
        "hours": hours,
        "_stops": stops,
    }


def build_production(now: datetime, shift_no: int = None) -> dict:
    """Production-day block for the Line Status page."""
    pday = production_day_of(now)
    wins = shift_windows(pday)
    day0, day1 = wins[0]["start"], wins[-1]["end"]
    flow = [k for k in LINE_FLOW if k in PC_BY_KEY] + [k for k in PC_BY_KEY if k not in LINE_FLOW]

    rows_by_pc, state_by_pc = {}, {}

    def work(key):
        return key, _station_rows(PC_BY_KEY[key], day0, day1, now)

    with ThreadPoolExecutor(max_workers=max(1, len(flow))) as pool:
        for key, (rows, state) in pool.map(work, flow):
            rows_by_pc[key], state_by_pc[key] = rows, state

    # Output station: OUTPUT_PC, or the last station along the line with data.
    candidates = [OUTPUT_PC] + [k for k in reversed(flow) if k != OUTPUT_PC]
    out_pc = next((k for k in candidates if k in rows_by_pc and rows_by_pc[k]), None)
    out_rows = rows_by_pc.get(out_pc, []) if out_pc else []
    out_visits = _board_visits(out_rows)

    current = next((w for w in wins if w["start"] <= now < w["end"]), None)
    if shift_no:
        shown = next((w for w in wins if w["no"] == shift_no), current or wins[0])
    else:
        shown = current or wins[0]
    metrics = _shift_metrics(shown, now, out_rows, out_visits, rows_by_pc)
    metrics.pop("_stops", None)

    # per-station figures for the production day so far
    w60 = now - timedelta(minutes=STATION_UPH_WINDOW_MIN)
    stations = []
    tot_n = tot_ng = 0
    for key in flow:
        rows = rows_by_pc[key]
        n = len(rows)
        ng = sum(1 for r in rows if not r[2])
        visits = _board_visits(rows)
        tot_n += n
        tot_ng += ng
        last = rows[-1][0] if rows else None
        stations.append({
            "pc_key": key, "machine": PC_BY_KEY[key]["display"],
            "kind": PC_BY_KEY[key].get("kind", "screw"),
            "source_state": state_by_pc[key],
            "tightens": n, "ng": ng,
            "pass_rate": round((n - ng) / n * 100, 2) if n else None,
            "ng_rate": round(ng / n * 100, 2) if n else None,
            "boards": len(visits),
            "uph_60": sum(1 for t in visits if w60 <= t <= now),
            "last_tighten": last.strftime("%H:%M") if last else "",
            "idle_minutes": round((now - last).total_seconds() / 60) if last else None,
            "is_output": key == out_pc,
            "screw_map": key in SCREW_MAP,
        })

    # previous production day: line pass rate for the "vs yesterday" delta
    prev_wins = shift_windows(pday - timedelta(days=1))
    p0, p1 = prev_wins[0]["start"], prev_wins[-1]["end"]
    pn = png = 0
    with ThreadPoolExecutor(max_workers=max(1, len(flow))) as pool:
        prev = list(pool.map(lambda k: _station_rows(PC_BY_KEY[k], p0, p1, now)[0], flow))
    for rows in prev:
        pn += len(rows)
        png += sum(1 for r in rows if not r[2])
    line_pass = round((tot_n - tot_ng) / tot_n * 100, 2) if tot_n else None
    prev_pass = round((pn - png) / pn * 100, 2) if pn else None

    return {
        "now": now.strftime("%Y-%m-%d %H:%M:%S"),
        "production_day": pday.strftime("%Y-%m-%d"),
        "production_day_label": f"{pday.strftime('%Y-%m-%d')} {PRODUCTION_DAY_START} to "
                                f"{(pday + timedelta(days=1)).strftime('%Y-%m-%d')} {PRODUCTION_DAY_START}",
        "shifts": [{"no": w["no"], "name": w["name"], "label": w["label"],
                    "state": "done" if now >= w["end"] else ("now" if now >= w["start"] else "future")}
                   for w in wins],
        "current_shift_no": current["no"] if current else None,
        "shift": metrics,
        "output_station": out_pc,
        "output_machine": PC_BY_KEY[out_pc]["display"] if out_pc else "",
        "line": {"tightens": tot_n, "ng": tot_ng, "pass_rate": line_pass,
                 "prev_pass_rate": prev_pass,
                 "delta_vs_prev": round(line_pass - prev_pass, 2) if line_pass is not None and prev_pass is not None else None},
        "stations": stations,
        "settings": {"uph_target": UPH_TARGET, "stop_gap_min": STOP_GAP_MIN,
                     "breaks": [f"{a}–{b}" for a, b in BREAK_WINDOWS],
                     "line_flow": flow},
    }


# ---------------------------------------------------------
# Status log: when did a machine or a bit change state? (live only)
# ---------------------------------------------------------
_status_log_lock = threading.Lock()


def _load_status_log() -> dict:
    try:
        if STATUS_LOG_FILE.exists():
            obj = json.loads(STATUS_LOG_FILE.read_text(encoding="utf-8"))
            if isinstance(obj, dict):
                return obj
    except Exception:
        pass
    return {"last": {}, "events": []}


def _record_status_changes(machines: list):
    """Append an event whenever a machine level or a bit alarm changes."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _status_log_lock:
        log = _load_status_log()
        last = log.setdefault("last", {})
        events = log.setdefault("events", [])
        changed = False
        for m in machines:
            key = m.get("pc_key")
            if m.get("is_snapshot"):
                continue
            lv = m.get("level")
            old = last.get(key)
            if old != lv:
                if old is not None:
                    events.append({"time": now, "type": "status", "pc_key": key,
                                   "machine": m.get("machine"), "from": old, "to": lv,
                                   "text": f"{m.get('machine')}: {old} → {lv}"
                                           + (f" ({m['alert_reasons'][0]})" if m.get("alert_reasons") else "")})
                last[key] = lv
                changed = True
            for d in (m.get("bit_health") or {}).get("drivers", []):
                sig = d.get("failure_signal") or {}
                flag_key = f"{key}:{d.get('driver_id')}"
                state = "failed" if sig.get("failed") else ("short_term" if sig.get("short_term_alarm") else "")
                old = last.get(flag_key, "")
                if state != old:
                    if state:
                        if state == "failed":
                            txt = (f"{m.get('machine')} {d.get('driver_label')}: "
                                   f"{'/'.join(sig.get('reasons') or [])} {sig.get('recent_rate')}% over the last "
                                   f"{sig.get('recent_window')} screws (normal {sig.get('baseline_rate')}%). Bit failed.")
                        else:
                            txt = (f"{m.get('machine')} {d.get('driver_label')}: NG {sig.get('short_term_rate')}% over the last "
                                   f"{sig.get('short_term_window')} screws (limit {sig.get('short_term_limit')}%).")
                        events.append({"time": now, "type": "bit_failure", "pc_key": key,
                                       "machine": m.get("machine"), "text": txt})
                    last[flag_key] = state
                    changed = True
        if changed:
            log["events"] = events[-STATUS_LOG_MAX:]
            try:
                STATUS_LOG_FILE.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
            except Exception:
                app.logger.exception("Unable to save the status log")


def build_line_events(now: datetime) -> dict:
    """
    Everything that happened on one production day, for the Engineering tab:
    shift starts, stops (break / no production), hours with NG above the
    machine's watch threshold, bit changes, and the live status log.
    Also one summary row per shift.
    """
    pday = production_day_of(now)
    wins = shift_windows(pday)
    day0, day1 = wins[0]["start"], wins[-1]["end"]
    flow = [k for k in LINE_FLOW if k in PC_BY_KEY] + [k for k in PC_BY_KEY if k not in LINE_FLOW]
    rows_by_pc = {}
    with ThreadPoolExecutor(max_workers=max(1, len(flow))) as pool:
        for key, (rows, _state) in pool.map(lambda k: (k, _station_rows(PC_BY_KEY[k], day0, day1, now)), flow):
            rows_by_pc[key] = rows
    candidates = [OUTPUT_PC] + [k for k in reversed(flow) if k != OUTPUT_PC]
    out_pc = next((k for k in candidates if rows_by_pc.get(k)), None)
    out_rows = rows_by_pc.get(out_pc, []) if out_pc else []
    visits = _board_visits(out_rows)

    events, shifts = [], []
    for w in wins:
        if now <= w["start"]:
            continue
        m = _shift_metrics(w, now, out_rows, visits, rows_by_pc)
        first = next((r[0] for r in out_rows if w["start"] <= r[0] < w["end"]), None)
        late = int((first - w["start"]).total_seconds() // 60) if first else None
        events.append({"time": w["start"].strftime("%Y-%m-%d %H:%M"), "type": "shift",
                       "text": f"{w['name']} started" + (
                           f"; first board at {_fmt_t(first)} ({late} min after the start)" if first else
                           "; no board yet")})
        for st in m["_stops"]:
            mins = round(st["minutes"])
            if st["break_minutes"] >= 1:
                over = round(st["lost"])
                kind = "Break" + (f", +{over} min over" if over >= 1 else "")
            else:
                kind = "No production"
            end_txt = "now" if st["open"] and not m["done"] else _fmt_t(st["end"])
            events.append({"time": st["start"].strftime("%Y-%m-%d %H:%M"), "type": "stop",
                           "minutes": mins, "lost": st["lost"],
                           "text": f"{kind}: {_fmt_t(st['start'])}–{end_txt} ({mins} min, {round(st['lost'])} min lost)"})
        for h in m["hours"]:
            if h["state"] == "future":
                continue
            for key, x in h["ng"].items():
                if x["ng_rate"] is None or x["ng"] < HOURLY_NG_EVENT_MIN_NG:
                    continue
                watch, repl = ng_thresholds(key)
                if x["ng_rate"] >= watch:
                    lvl = "replacement" if x["ng_rate"] >= repl else "watch"
                    events.append({"time": h["start_at"], "type": "ng", "pc_key": key,
                                   "text": f"{PC_LABEL[key]} NG {x['ng_rate']:.1f}% in the {h['hour']} hour "
                                           f"({x['ng']} of {x['tightens']}; {lvl} level {watch if lvl == 'watch' else repl:g}%)"})
        shifts.append({k: v for k, v in m.items() if k not in ("_stops", "hours")})

    # bit changes recorded in BIT_CHANGE_DATES during this production day
    for key, drivers in BIT_CHANGE_DATES.items():
        for drv, value in (drivers or {}).items():
            if drv == "default":
                continue
            for v in _bit_change_values(value):
                d, t = _parse_bit_change(v)
                try:
                    when = datetime.strptime(f"{d} {(t or '00:00')[:5]}", "%Y-%m-%d %H:%M")
                except ValueError:
                    continue
                if day0 <= when < min(day1, now + timedelta(seconds=1)):
                    events.append({"time": when.strftime("%Y-%m-%d %H:%M"), "type": "bit_change", "pc_key": key,
                                   "text": f"{PC_LABEL.get(key, key)} {_driver_label(key, drv)}: bit changed"})

    # live status log
    for e in _load_status_log().get("events", []):
        try:
            t = datetime.strptime(e["time"], "%Y-%m-%d %H:%M:%S")
        except (KeyError, ValueError):
            continue
        if day0 <= t < day1 and t <= now:
            events.append({**e, "time": t.strftime("%Y-%m-%d %H:%M")})

    events.sort(key=lambda x: x["time"])
    return {
        "production_day": pday.strftime("%Y-%m-%d"),
        "now": now.strftime("%Y-%m-%d %H:%M:%S"),
        "output_machine": PC_LABEL.get(out_pc, "") if out_pc else "",
        "settings": {"uph_target": UPH_TARGET, "stop_gap_min": STOP_GAP_MIN,
                     "breaks": [f"{a}–{b}" for a, b in BREAK_WINDOWS]},
        "shifts": shifts,
        "events": events,
    }


def resolve_now(raw_date: str = None, raw_time: str = None) -> datetime:
    """
    The moment the page is showing.
      no date            -> now
      ?date=today        -> now
      ?date=past day     -> end of that production day (07:00 next morning)
      ?date=..&time=HH:MM -> that moment (replay / review)
    """
    real = datetime.now()
    if not raw_date:
        return real
    d = datetime.strptime(normalize_to_dash_date(raw_date), "%Y-%m-%d").date()
    if raw_time:
        m = _RE_CLOCK_ONLY.match(raw_time.strip())
        if not m:
            raise ValueError("time must be HH:MM")
        return datetime.combine(d, datetime.min.time()) + timedelta(
            hours=int(m.group(1)), minutes=int(m.group(2)), seconds=int(m.group(3) or 0))
    if d >= real.date():
        return real
    return datetime.combine(d + timedelta(days=1), datetime.min.time()) + timedelta(
        minutes=_hm(PRODUCTION_DAY_START)) - timedelta(seconds=1)


# Red "ACTION REQUIRED" only for bit replacement or a dead machine API.
# "attention" (inspect) gets its own, softer line-level message.
ACTION_LEVELS = {"critical", "offline"}
CHECK_LEVELS = {"attention"}


def build_public_line_status(dash_date: str, now: datetime = None, shift_no: int = None,
                             live: bool = True) -> dict:
    snapshot = _load_public_snapshot()
    snapshot_by_pc = {
        m.get("pc_key"): m for m in (snapshot or {}).get("machines", [])
    }

    machine_results = {
        pc["pc_key"]: _public_machine_with_fallback(pc, dash_date)
        for pc in PC_CONFIG
    }
    bit_by_pc = _compute_bit_health_all(dash_date, machine_results)
    machines = []

    for pc in PC_CONFIG:
        key = pc["pc_key"]
        x = machine_results[key]

        # Individual API outage: keep showing that machine's last saved values.
        if x["source_state"] == "connection_error" and key in snapshot_by_pc:
            old = dict(snapshot_by_pc[key])
            old["is_snapshot"] = True
            old["live_connection_available"] = False
            old["status"] = "SHOWING LATEST SAVED DATA"
            old["level"] = "idle"
            old["show_action_note"] = False
            machines.append(old)
            continue

        bit = bit_by_pc.get(key) or _placeholder_bit_bundle(pc)
        alert = calculate_machine_alert(bit, x, pc["display"])

        # The machine card and its driver table always show the same status.
        bit["risk_level"] = alert["level"]
        bit["synced_status"] = alert["status"]
        bit["recommendation"] = alert["recommendation"]
        bit["alert_reasons"] = alert["reasons"]

        machines.append({
            "pc_key": key, "machine": pc["display"],
            "level": alert["level"], "status": alert["status"],
            "action": alert["recommendation"],
            "alert_reasons": alert["reasons"],
            "show_action_note": alert["level"] in {"attention", "critical"},
            "board_total_today": x["board_total"],
            "tighten_total_today": x["tighten_total"],
            "ng_screws_today": x["ng"],
            "ng_rate": x["ng_rate"],
            "avg_torque_today": x.get("avg_torque"),
            "fasten_pass_rate": x["fasten_pass_rate"],
            "display_date": x["display_date"],
            "is_historical": x.get("is_historical", False),
            "days_old": x.get("days_old", 0),
            "today_has_data": x.get("today_has_data", False),
            "live_connection_available": x["source_state"] != "connection_error",
            "bit_health": bit,
        })

    latest = _public_latest_production(dash_date)
    action_count = sum(1 for m in machines if m["level"] in ACTION_LEVELS)
    current_count = sum(1 for m in machines if m.get("today_has_data"))
    historical_count = sum(1 for m in machines if m.get("is_historical"))

    check_count = sum(1 for m in machines if m["level"] in CHECK_LEVELS)

    if action_count:
        overall = "ACTION REQUIRED"
    elif check_count:
        overall = "ENGINEERING CHECK REQUIRED"
    elif current_count:
        overall = "ALL ACTIVE MACHINES NORMAL"
    elif historical_count:
        overall = "NO PRODUCTION DATA TODAY — SHOWING RECENT HISTORY"
    else:
        overall = "NO RECENT PRODUCTION DATA — WAITING FOR THE NEXT VALID JSON"

    try:
        production = build_production(now or datetime.now(), shift_no)
    except Exception:
        app.logger.exception("Unable to build the production block")
        production = None
    if live:
        _record_status_changes(machines)

    payload = {
        "date": dash_date, "overall_status": overall,
        "production": production,
        "bit_changes": {"source": _bit_changes_state["source"],
                        "loaded_at": _bit_changes_state["loaded_at"],
                        "error": _bit_changes_state["error"]},
        "action_required_count": action_count, "machines": machines,
        "latest_production_summary": latest,
        "last_updated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "is_snapshot": False,
    }

    if any(m["tighten_total_today"] > 0 for m in machines) or latest.get("exists"):
        _save_public_snapshot(payload)
    return payload


@app.get("/api/bit_health")
def api_bit_health():
    """
    Debug one machine's bit-life prediction.
    Example: /api/bit_health?pc=PC1&date=2026-09-29
    """
    pc_key = (request.args.get("pc") or "PC1").strip().upper()
    raw_date = request.args.get("date") or date.today().strftime("%Y-%m-%d")
    if pc_key not in PC_BY_KEY:
        return jsonify({"error": f"pc must be one of {', '.join(PC_BY_KEY)}"}), 400
    try:
        dash_date = normalize_to_dash_date(raw_date)
        return jsonify(calculate_bit_health(PC_BY_KEY[pc_key], dash_date))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400



# =========================================================
# PROBE (setup helper): what does one machine's raw CSV look like?
# =========================================================
@app.get("/api/probe")
def api_probe():
    """
    Raw view of one machine/day, BEFORE exclude_screws / rework filtering.
    Use it to fill in PC_CONFIG (index_base, exclude_screws) and to check
    driver IDs.  Example: /api/probe?pc=PC3&date=2026-10-01

    Per raw 螺絲序號 it reports: count, NG, torque min/avg/max, how many
    rows have torque 0, and which drivers tighten it. A position whose
    torque is always 0 and never NG is an angle-only program -> exclude it.
    """
    pc_key = (request.args.get("pc") or "PC1").strip().upper()
    raw_date = request.args.get("date") or date.today().strftime("%Y-%m-%d")
    if pc_key not in PC_BY_KEY:
        return jsonify({"error": f"pc must be one of {', '.join(PC_BY_KEY)}"}), 400
    try:
        dash_date = normalize_to_dash_date(raw_date)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    pc = PC_BY_KEY[pc_key]
    data = fetch_from_pc(pc_key, pc["url"], dash_date, pc.get("date_style", "dash"))
    if data.get("state") != "ok":
        return jsonify({"pc": pc_key, "machine": pc["display"], "date": dash_date,
                        "state": data.get("state"), "error": data.get("error")})

    rows = [normalize_row_keys(r) for r in data.get("rows", [])]
    columns = sorted({k for r in rows for k in r if k != "_raw"})
    per_index = defaultdict(lambda: {"count": 0, "ng": 0, "torques": [], "zero_torque": 0,
                                     "drivers": Counter(), "rounds": Counter(), "programs": Counter()})
    drivers = Counter()
    for r in rows:
        idx = parse_int_safe(pick_field(r, COL_SCREW_NO_CANDIDATES))
        res = normalize_result(pick_field(r, COL_RESULT_CANDIDATES))
        drv = _normalize_driver_id(pick_field(r, COL_DRIVER_CANDIDATES))
        tq = parse_float_safe(pick_field(r, COL_TORQUE_CANDIDATES))
        drivers[drv] += 1
        b = per_index[idx if idx is not None else "?"]
        b["count"] += 1
        b["ng"] += 1 if res and res != "OK" else 0
        b["drivers"][drv] += 1
        b["rounds"][pick_field(r, COL_ROUND_CANDIDATES) or "-"] += 1
        b["programs"][pick_field(r, COL_PROGRAM_CANDIDATES) or "-"] += 1
        if tq is not None:
            b["torques"].append(tq)
            b["zero_torque"] += 1 if abs(tq) < 1e-9 else 0

    def sk(k):
        return (0, k) if isinstance(k, int) else (1, 0)

    positions = []
    for idx in sorted(per_index, key=sk):
        b = per_index[idx]
        t = b["torques"]
        positions.append({
            "raw_index": idx,
            "count": b["count"],
            "ng": b["ng"],
            "ng_rate": round(b["ng"] / b["count"] * 100.0, 3) if b["count"] else None,
            "torque_min": round(min(t), 4) if t else None,
            "torque_avg": round(sum(t) / len(t), 4) if t else None,
            "torque_max": round(max(t), 4) if t else None,
            "zero_torque_rows": b["zero_torque"],
            "looks_angle_only": bool(t) and b["zero_torque"] == len(t) and b["ng"] == 0,
            "currently_excluded": idx in pc.get("exclude_screws", set()),
            "drivers": dict(b["drivers"]),
            "rounds": dict(b["rounds"]),
            "programs": dict(b["programs"]),
        })

    return jsonify({
        "pc": pc_key, "machine": pc["display"], "date": dash_date,
        "requested_date_value": data.get("requested_date_value"),
        "state": "ok", "row_count": len(rows), "columns": columns,
        "drivers": dict(sorted(drivers.items(), key=lambda kv: _driver_sort_key(kv[0]))),
        "positions": positions,
        "sample_rows": [r.get("_raw") for r in rows[:3]],
    })


@app.route("/api/public_line_status")
def api_public_line_status():
    raw = request.args.get("date") or date.today().strftime("%Y-%m-%d")
    raw_time = request.args.get("time") or ""
    shift = request.args.get("shift") or ""
    try:
        dash_date = normalize_to_dash_date(raw)
        now = resolve_now(dash_date, raw_time)
        live = not raw_time and dash_date == date.today().strftime("%Y-%m-%d")
        return jsonify(build_public_line_status(
            dash_date, now=now, shift_no=int(shift) if shift.isdigit() else None, live=live))
    except Exception as exc:
        app.logger.exception("Unable to build public line status")
        snap = _load_public_snapshot()
        if snap:
            return jsonify(snap)
        return jsonify({"error": str(exc)}), 500


def _station_full_rows(pc: dict, t0: datetime, t1: datetime, now: datetime):
    """
    Like _station_rows, but keeps every field of the normalized rows
    (screw index, reason, torque, driver). Same filtering, same cache.
    Returns (rows sorted by time, state); each row gets "_t" (datetime).
    """
    out, states = [], []
    d = t0.date()
    last = min((t1 - timedelta(microseconds=1)).date(), now.date())
    while d <= last:
        rows, state, _ = _public_machine_rows_cached(pc, d.strftime("%Y-%m-%d"))
        states.append(state)
        for r in rows:
            s = r.get("_dt")
            if not s:
                continue
            try:
                t = datetime.fromisoformat(s)
            except ValueError:
                continue
            if t0 <= t < t1 and t <= now:
                out.append({**r, "_t": t})
        d += timedelta(days=1)
    out.sort(key=lambda x: x["_t"])
    if "ok" in states:
        state = "ok"
    elif states and all(s == "connection_error" for s in states):
        state = "connection_error"
    else:
        state = "no_data"
    return out, state


def build_screw_map(pc_key: str, now: datetime) -> dict:
    """
    NG per screw position for one machine, for the Line Status zoom-in view.
    Same window as the station cards on the Line Status page: the production
    day that `now` falls in, from 07:00 up to `now`.
    """
    pc = PC_BY_KEY[pc_key]
    smap = SCREW_MAP[pc_key]
    pday = production_day_of(now)
    wins = shift_windows(pday)
    day0, day1 = wins[0]["start"], wins[-1]["end"]
    end = min(now, day1)
    rows, state = _station_full_rows(pc, day0, day1, now)

    # clock hours of the production day up to now
    hours = []
    h = day0.replace(minute=0, second=0, microsecond=0)
    while h < end:
        hours.append(h)
        h += timedelta(hours=1)

    per = defaultdict(lambda: {"n": 0, "ng": 0, "torques": [], "reasons": Counter(),
                               "drivers": Counter(), "hour_n": Counter(), "hour_ng": Counter()})
    for r in rows:
        b = per[r["_logical_index"]]
        b["n"] += 1
        hk = r["_t"].replace(minute=0, second=0, microsecond=0)
        b["hour_n"][hk] += 1
        if r.get("_torque") is not None:
            b["torques"].append(r["_torque"])
        if r.get("_driver"):
            b["drivers"][r["_driver"]] += 1
        if not r["_is_ok"]:
            b["ng"] += 1
            b["hour_ng"][hk] += 1
            b["reasons"][r.get("_reason_en") or "Unknown"] += 1

    total_n = len(rows)
    total_ng = sum(1 for r in rows if not r["_is_ok"])

    def screw_item(idx, pos):
        b = per.get(idx)
        n = b["n"] if b else 0
        ng = b["ng"] if b else 0
        drv = b["drivers"].most_common(1)[0][0] if b and b["drivers"] else ""
        t = b["torques"] if b else []
        hourly = []
        for hk in hours:
            hn = b["hour_n"][hk] if b else 0
            hng = b["hour_ng"][hk] if b else 0
            hourly.append({"tightens": hn, "ng": hng,
                           "ng_rate": round(hng / hn * 100, 2) if hn >= SCREW_HOURLY_MIN_TIGHTENS else None})
        return {
            "index": idx,
            "label": display_screw_label(pc_key, idx),
            "x": pos[0] if pos else None, "y": pos[1] if pos else None,
            "side": pos[2] if pos and len(pos) > 2 else "",
            "tightens": n, "ng": ng,
            "ng_rate": round(ng / n * 100, 2) if n else None,
            "share_of_ng": round(ng / total_ng * 100, 1) if total_ng else None,
            "avg_torque": round(sum(t) / len(t), 3) if t else None,
            "driver": drv,
            "driver_label": _driver_label(pc_key, drv) if drv else "",
            "reasons": [{"reason": k, "count": v} for k, v in (b["reasons"].most_common() if b else [])],
            "hourly": hourly,
        }

    screws = [screw_item(i, pos) for i, pos in smap["screws"].items()]
    # Rows at a position that has no place on the drawing: reported so a
    # missing SCREW_MAP entry is noticed, never silently dropped.
    unmapped = [screw_item(i, None) for i in sorted(per) if i not in smap["screws"]]

    return {
        "pc_key": pc_key, "machine": pc["display"], "kind": pc.get("kind", "screw"),
        "stage": smap["stage"], "view": smap["view"], "board": {"w": 765, "h": 634},
        "bands": SCREW_NG_BANDS,
        "source_state": state,
        "now": now.strftime("%Y-%m-%d %H:%M:%S"),
        "window": {"production_day": pday.strftime("%Y-%m-%d"),
                   "from": day0.strftime("%Y-%m-%d %H:%M"), "to": end.strftime("%Y-%m-%d %H:%M"),
                   "label": f"{day0.strftime('%H:%M')}–{end.strftime('%H:%M')}"},
        "hours": [x.strftime("%H:00") for x in hours],
        "totals": {"tightens": total_n, "ng": total_ng,
                   "ng_rate": round(total_ng / total_n * 100, 2) if total_n else None},
        "screws": screws,
        "unmapped": unmapped,
    }


@app.route("/api/screw_map")
def api_screw_map():
    """
    NG per screw position for one machine (Line Status -> tap a machine).
    Example: /api/screw_map?pc=PC1
             /api/screw_map?pc=PC1&date=2026-12-03&time=14:30   (review)
    """
    pc_key = (request.args.get("pc") or "").strip().upper()
    if pc_key not in SCREW_MAP or pc_key not in PC_BY_KEY:
        return jsonify({"error": f"pc must be one of {', '.join(k for k in SCREW_MAP if k in PC_BY_KEY)}"}), 400
    try:
        now = resolve_now(request.args.get("date") or "", request.args.get("time") or "")
        return jsonify(build_screw_map(pc_key, now))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        app.logger.exception("Unable to build the screw map")
        return jsonify({"error": str(exc)}), 500


@app.route("/api/bit_changes")
def api_bit_changes():
    """What the dashboard is using right now. /api/bit_changes?reload=1 re-reads the file."""
    reload_bit_changes(force=request.args.get("reload") == "1")
    return jsonify({**_bit_changes_state, "file": str(BIT_CHANGES_FILE or ""),
                    "default": DEFAULT_BIT_CHANGE_DATE, "bit_change_dates": BIT_CHANGE_DATES})


@app.route("/api/line_events")
def api_line_events():
    """
    Production-day events and per-shift summary for the Engineering tab.
    Example: /api/line_events?date=2026-11-03   (whole production day)
             /api/line_events?date=2026-11-03&time=14:30
    """
    try:
        now = resolve_now(request.args.get("date") or "", request.args.get("time") or "")
        return jsonify(build_line_events(now))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        app.logger.exception("Unable to build line events")
        return jsonify({"error": str(exc)}), 500


@app.route("/api/public_last_snapshot")
def api_public_last_snapshot():
    snap = _load_public_snapshot()
    if snap:
        return jsonify(snap)
    return jsonify({"error": "No saved snapshot available"}), 404


@app.route("/")
@app.route("/dashboard")
@app.route("/line_display")
def public_line_display():
    # asset_version changes whenever dashboard.css / dashboard.js is edited,
    # so line displays load the new files instead of a cached old copy.
    static_dir = BASE_DIR / "static"
    asset_version = int(max(
        (static_dir / name).stat().st_mtime
        for name in ("dashboard.css", "dashboard.js", "scene.js", "screwmap.js")
    ))
    return render_template("line_display.html", asset_version=asset_version,
                           line_name=LINE_NAME, machine_count=len(PC_CONFIG),
                           machine_names=[PC_BY_KEY[k]["display"] for k in LINE_FLOW if k in PC_BY_KEY])

if __name__ == "__main__":
    # Pre-load bit-prediction history so the first page load is fast.
    threading.Thread(target=_warm_up_bit_history, daemon=True).start()
    # To run a second dashboard on the same PC: set DASHBOARD_PORT=5056.
    port = int(os.environ.get("DASHBOARD_PORT", "5053"))
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)