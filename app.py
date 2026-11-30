r"""
Line 4 Public Pass Rate Monitor  (Line 3 TEST engine, converted to Line 4)

Machines (3):
- Screw1       PC1   <Screw1 IP>:9001       (D:\MachineApp\vision\ScrewApp_*)
- Screw2       PC2   <Screw2 IP>:9001       (same layout as Screw1)
- Six Screws   PC3   <Six Screws IP>:9101   (SixScrewProgram: L1-L6, R1-R6, U1-U4)

Features:
- Full-color status cards + circular fasten pass-rate gauges
- LATEST PRODUCTION line summary
- Bit-life prediction for every screwdriver (電批), per-driver thresholds
- Optional planned replacement by screw count + fast failure detection
  (BIT_REPLACE_AT_SCREWS / BIT_FAILURE_REASONS, off for Line 4 until tuned)
- Bit Prediction Method tab + Engineering Analysis tab
- Six-Screw Torque Detail tab (torque per position, L/R/U)
- Auto refresh every 30 s, historical and saved-snapshot fallback

CONFIG:
  - PC_CONFIG: ports, date format, index base, positions to skip
  - Machine URLs: set SCREW1_URL / SCREW2_URL / SIXSCREW_URL environment
    variables (the defaults are placeholder addresses)
  - NG_THRESHOLDS, BIT_REPLACE_AT_SCREWS, BIT_SHORT_TERM_NG_LIMIT: example
    values per driver; re-derive them from your own production data
  - DEFAULT_BIT_CHANGE_DATE / BIT_CHANGE_DATES: set to the real dates
  Machine readers: client_reader/ (one script + .bat + .ahk per machine PC).
  Helper: /api/probe?pc=PC1&date=YYYY-MM-DD  shows one machine/day's raw
  columns, positions, drivers, rounds and programs (no filtering).

Folder layout (copy the whole folder when deploying):
    line4_dashboard/
    ├── app.py
    ├── templates/
    │   └── line_display.html
    └── static/
        ├── dashboard.css
        └── dashboard.js

Run:
    pip install flask requests
    python app.py

Open:
    http://<server-ip>:5044/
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
LINE_NAME = "Line 4"

# Every machine runs a client reader (client_reader/ folder) that answers
#     GET <url>?date=<date>   ->  {"exists": true, "rows": [...]}
# fetch_from_pc() tries `date_style` first and falls back to the other format
# (YYYY-MM-DD <-> YYYY_MM_DD); the Line 4 readers accept both anyway.
#
# Per-machine options (all checked against Jul-Sep 2026 CSVs):
#   index_base      "zero": 螺丝序号 starts at 0 (shown +1), "one": starts at 1
#   label_prefix    position name: "S1-" -> S1-1 ...
#   label_mode      "six": Six Screws machine. 螺絲序號 1/2 = left/right heat
#                   sink, combined with 電批ID 1-6 -> positions 101-106 (L1-L6)
#                   and 201-206 (R1-R6); 3-6 = upper screws U1-U4.
#   exclude_screws  RAW CSV positions that are not real tightenings
#   count_programs  keep only rows whose 程序號 is in this set (None = all)
#   count_rounds    keep only rows whose 輪數 is in this set   (None = all)
#   sn_fill_down    True: only a board's first row has PCB板SN (Cobots / Six Screws), so the
#                   SN is copied down. False: every row has its own SN (Screws).
#
# Unreadable board SNs ("ER,LON,23", "Disable", ...) are treated as unknown,
# see is_valid_board_sn(). The rows still count for pass rate / bit life.
# Line 4 machine IPs: replace the <...> placeholders with the real addresses
# (ipconfig on each machine), then open
#   http://<ip>:<port>/api/get_csv_by_date?date=<today>
# from the dashboard PC before going live.
PC_CONFIG = [
    {
        # D:\MachineApp\vision\ScrewApp_*\...\CSVFile\YYYY-MM-DD\YYYY-MM-DD.csv, client_reader_L4screw1.py
        "pc_key": "PC1",
        "display": "Screw1",
        "url": os.getenv("SCREW1_URL", "http://192.0.2.81:9001/api/get_csv_by_date"),
        "group": "A",
        "date_style": "dash",
        "index_base": "zero",
        "label_prefix": "S1-",
        # Raw CSV index (0-based). #4/#15 (程序號 1) and #11/#12 (程序號 4) run an
        # angle-only program: torque always 0 and never NG, so they would
        # inflate pass rate.
        # #18 is NOT excluded: it appears on some days only and is a real
        # torque check that can NG.
        # NOTE: when a new board model runs, check /api/probe on that day
        # before trusting this list for it.
        "exclude_screws": {4, 11, 12, 15},
        "count_programs": None,
        "count_rounds": None,
        "sn_fill_down": False,
    },
    {
        # Same folder layout as Screw1, client_reader_L4screw2.py
        "pc_key": "PC2",
        "display": "Screw2",
        "url": os.getenv("SCREW2_URL", "http://192.0.2.82:9001/api/get_csv_by_date"),
        "group": "A",
        "date_style": "dash",
        "index_base": "zero",
        "label_prefix": "S2-",
        # Raw CSV index (0-based). #0/#1/#5/#6 are angle-only (3 turns, torque 0,
        # 0 NG). On Line 4 Screw2 程序號 0 is used by both angle-only and torque
        # positions, so exclusion is by position, NOT by program
        # (do not copy Line 3's count_programs {"1"} here).
        "exclude_screws": {0, 1, 5, 6},
        "count_programs": None,
        "count_rounds": None,
        "sn_fill_down": False,
    },
    {
        # D:\MachineApp_Logs\ScrewResult\SixScrewProgram, client_reader_L4sixscrew.py
        "pc_key": "PC3",
        "display": "Six Screws",
        "url": os.getenv("SIXSCREW_URL", "http://192.0.2.85:9101/api/get_csv_by_date"),
        "group": "B",
        "date_style": "underscore",
        "index_base": "one",
        "label_mode": "six",
        "label_prefix": "",
        # All 16 positions measure torque; nothing to exclude.
        "exclude_screws": set(),
        "count_programs": None,
        "count_rounds": None,
        # Only the left heat sink's first row carries the board SN.
        "sn_fill_down": True,
    },
]

PC_LABEL = {x["pc_key"]: x["display"] for x in PC_CONFIG}
PC_BY_KEY = {x["pc_key"]: x for x in PC_CONFIG}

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
    pc = PC_BY_KEY.get(pc_key, {})
    if pc.get("label_mode") == "six":
        # 101-106 -> L1-L6, 201-206 -> R1-R6, 3-6 -> U1-U4
        # (same naming as the repair station's screw_side_server.py)
        if 101 <= logical_index <= 106:
            return f"L{logical_index - 100}"
        if 201 <= logical_index <= 206:
            return f"R{logical_index - 200}"
        if 3 <= logical_index <= 6:
            return f"U{logical_index - 2}"
        return f"X{logical_index}"
    prefix = pc.get("label_prefix") or f"{pc_key}-"
    return f"{prefix}{logical_index}"


def screw_sort_key(pc_key: str, logical_index: int) -> int:
    """Display order. Six Screws: L1-L6, R1-R6, U1-U4. Others: by number."""
    if PC_BY_KEY.get(pc_key, {}).get("label_mode") == "six":
        if 101 <= logical_index <= 106:
            return logical_index - 100          # 1-6
        if 201 <= logical_index <= 206:
            return logical_index - 200 + 6      # 7-12
        if 3 <= logical_index <= 6:
            return logical_index - 2 + 12       # 13-16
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
                    # (e.g. Line 5 Screw1/Screw2) reject the alternate format with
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
PUBLIC_SNAPSHOT_FILE = BASE_DIR / "line4_public_last_good_status.json"
_public_cache_lock = threading.Lock()
_public_cache = {}

# ---------------------------------------------------------
# Bit-life prediction config (same rules as Line 3)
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
# Line 4 start point: bits were changed before this date without a record,
# so older history would mix several bits into one trend line. Prediction
# history therefore starts at the dashboard go-live date. Until a driver has
# BIT_MIN_PRODUCTION_DAYS_FOR_PREDICTION production days it shows
# "COLLECTING DATA"; NG-rate alerts (NG_THRESHOLDS) work from day one.
# From now on, add an entry here every time a bit is replaced.
# The per-driver times below are example values.
DEFAULT_BIT_CHANGE_DATE = "2026-10-01"   # Line 4 dashboard go-live: set to the real day
BIT_CHANGE_DATES = {
    "PC1": {"default": DEFAULT_BIT_CHANGE_DATE,
            "1": ["2026-08-17 21:37"],    # Inferred
            "2": ["2026-06-15 15:00"],    # Inferred
            "4": ["2026-09-04 12:07"]},   # Inferred                 # Screw1
    "PC2": {"default": DEFAULT_BIT_CHANGE_DATE,
            "1": ["2026-09-18 20:03"],    # Inferred
            "3": ["2026-09-03 14:48"]},   # Inferred                 # Screw2
    "PC3": {"default": DEFAULT_BIT_CHANGE_DATE,
            "4": ["2026-06-24 02:20"]},   # Inferred                 # Six Screws
}

# Display names for drivers (position names as shown on the dashboard).
# Six Screws: driver n tightens L<n> and R<n>; drivers 4 and 6 also tighten
# the upper screws (U2/U4 and U1/U3).
DRIVER_LABELS = {
    "PC1": {},
    "PC2": {},
    "PC3": {"1": "Driver 1 (L1, R1)", "2": "Driver 2 (L2, R2)", "3": "Driver 3 (L3, R3)",
            "4": "Driver 4 (L4, R4, U2, U4)", "5": "Driver 5 (L5, R5)",
            "6": "Driver 6 (L6, R6, U1, U3)"},
}

# ---------------------------------------------------------
# Line 4 NG-rate thresholds (percent), per machine and per driver
# ---------------------------------------------------------
# Drivers can run at very different normal NG levels, so one shared
# threshold either never fires on the good drivers or fires every day on the
# high-baseline ones. Each driver is therefore judged against ITS OWN normal
# level.
#
# How to derive them from your own production history (cleaned rows, same
# exclude_screws / rework rules as this app):
#   baseline    = median of the driver's 3-production-day smoothed NG rate
#   watch       = max(1.5, 2.5 x baseline)   rounded up to 0.5
#   replacement = max(3.0, 4.0 x baseline)   rounded up to 0.5
# If a driver's history is dominated by worn bits, its median is too high;
# set its thresholds by hand instead.
# "machine" = all drivers of that machine combined.
# The values below are EXAMPLES; re-derive them for your line.
#
#   (watch %, replacement %)
NG_THRESHOLDS = {
    "PC1": {                       # Screw1
        "machine": (9.0, 14.0),
        "1": (13.0, 18.0),         # set by hand
        "2": (1.5, 3.0),
        "3": (5.0, 7.5),
        "4": (1.5, 3.0),
    },
    "PC2": {                       # Screw2
        "machine": (5.5, 9.0),
        "1": (2.0, 3.0),
        "2": (5.0, 7.5),
        "3": (2.5, 4.0),
        "4": (8.0, 13.0),
    },
    "PC3": {                       # Six Screws
        "machine": (1.5, 3.0),
        "1": (1.5, 3.0),
        "2": (1.5, 3.0),
        "3": (1.5, 3.0),
        "4": (2.5, 4.0),           # also tightens U2/U4
        "5": (1.5, 3.0),
        "6": (3.0, 4.5),           # also tightens U1/U3
    },
}

# Real screwdrivers per machine. Rows from any other 電批ID still count for the
# machine pass rate, but get no bit-life prediction row.
BIT_DRIVERS = {
    "PC1": {"1", "2", "3", "4"},
    "PC2": {"1", "2", "3", "4"},
    "PC3": {"1", "2", "3", "4", "5", "6"},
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
# Why: in back-tests bits mostly failed suddenly, so the NG trend line could
# rarely predict the failure. What did work:
#   1. Replace on a screw count, which gave a lower overall NG rate than
#      running each bit to failure.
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
# Goal used here: keep every driver's NG below a target by forcing a bit change
# on a screw count (the smoothed-NG thresholds in NG_THRESHOLDS stay as they
# are). Derive the counts from NG rate by bit age (screws since the bit change)
# in your own history. Only drivers whose NG rises with bit age get a count;
# drivers that stay below the target are not listed and keep the NG-trend
# prediction and alerts. The values below are EXAMPLES.
BIT_REPLACE_AT_SCREWS = {
    "PC1": {              # Screw1
        "1": 6000,
        "4": 35000,
    },
    "PC2": {              # Screw2
        "1": 10000,       # sudden breaks: mainly caught by BIT_SHORT_TERM_NG_LIMIT
        "3": 5000,
        "4": 25000,
    },
    "PC3": {              # Six Screws: change only when needed
        "4": 35000,
        "6": 35000,       # same job as driver 4 (L/R + upper screws)
    },
}
BIT_REPLACE_WATCH_RATIO = 0.80

# BIT_FAILURE_REASONS: NG reasons (English names from NG_MAP) that mean "the
# bit no longer grips the screw". Machines not listed have no fast detection.
# Line 4: OFF (same reason). Enable per machine, e.g. "PC1": {"Free-spin"}.
BIT_FAILURE_REASONS = {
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
# <= 1 false alarm per month in normal production. The window of 300
# tightenings should cover roughly one production day per driver.
# The values below are EXAMPLES; re-derive them for your line.
#   (limit %)        = NG count in 300
BIT_SHORT_TERM_NG_LIMIT = {
    "PC1": {"1": 25.0,    # 75 / 300   high: NG_THRESHOLDS covers worn bits
            "2": 4.7,     # 14 / 300
            "3": 7.7,     # 23 / 300
            "4": 4.3},    # 13 / 300
    "PC2": {"1": 9.3,     # 28 / 300
            "2": 7.7,     # 23 / 300
            "3": 3.0,     #  9 / 300
            "4": 8.0},    # 24 / 300
    "PC3": {"1": 2.7,     #  8 / 300
            "2": 2.3,     #  7 / 300
            "3": 2.3,     #  7 / 300
            "4": 3.7,     # 11 / 300
            "5": 3.0,     #  9 / 300
            "6": 4.0},    # 12 / 300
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
        if pc.get("label_mode") == "six" and logical_index in (1, 2):
            # Six Screws: 螺絲序號 1/2 = left/right heat sink; each has 6 screws
            # told apart by 電批ID 1-6 -> 101-106 / 201-206.
            drv = parse_int_safe(pick_field(row, COL_DRIVER_CANDIDATES))
            if drv is None or not (1 <= drv <= 6):
                continue
            logical_index = logical_index * 100 + drv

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

    result = _public_normalize_rows(pc, dash_date)

    if is_live and result[1] in ("ok", "no_data"):
        with _row_cache_lock:
            _live_rows_cache.clear()  # keeps only the newest machine-days
            _live_rows_cache[cache_key] = (time.time(), result)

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


# Red "ACTION REQUIRED" only for bit replacement or a dead machine API.
# "attention" (inspect) gets its own, softer line-level message.
ACTION_LEVELS = {"critical", "offline"}
CHECK_LEVELS = {"attention"}


def build_public_line_status(dash_date: str) -> dict:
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

    payload = {
        "date": dash_date, "overall_status": overall,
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


# One entry per physical screw position, keyed by _logical_index
# (see _public_normalize_rows): 101-106 = left HS drivers 1-6,
# 201-206 = right HS drivers 1-6, 3-6 = the four upper screws.
# Insertion order = display order on the Six-Screw Torque tab.
SIX_SCREW_POSITION_LABELS = {}
for _d in range(1, 7):
    SIX_SCREW_POSITION_LABELS[100 + _d] = {
        "group": "Left HS", "name": f"L{_d}",
        "label": f"L{_d} — Left HS, Driver {_d}"}
for _d in range(1, 7):
    SIX_SCREW_POSITION_LABELS[200 + _d] = {
        "group": "Right HS", "name": f"R{_d}",
        "label": f"R{_d} — Right HS, Driver {_d}"}
for _u, (_pos, _drv) in enumerate([(3, 6), (4, 4), (5, 6), (6, 4)], start=1):
    SIX_SCREW_POSITION_LABELS[_pos] = {
        "group": "Upper 4", "name": f"U{_u}",
        "label": f"U{_u} — Upper Screw {_u} (CSV 螺絲序號 {_pos}, Driver {_drv})"}


def calculate_six_screw_torque_detail(requested_date: str) -> dict:
    """Return per-position torque statistics for the Line 4 Six Screws machine."""
    pc = PC_BY_KEY["PC3"] if "PC_BY_KEY" in globals() else next(
        x for x in PC_CONFIG if x["pc_key"] == "PC3"
    )

    fallback = _public_machine_with_fallback(pc, requested_date)
    display_date = fallback.get("display_date", requested_date)

    if fallback.get("source_state") in {"connection_error", "no_data"}:
        return {
            "exists": False,
            "requested_date": requested_date,
            "display_date": display_date,
            "is_historical": False,
            "points": [],
            "message": fallback.get("error") or "No Six-Screw production data available.",
        }

    rows, state, error = _public_machine_rows_cached(pc, display_date)
    if state != "ok":
        return {
            "exists": False,
            "requested_date": requested_date,
            "display_date": display_date,
            "is_historical": bool(fallback.get("is_historical")),
            "points": [],
            "message": error or "Unable to load Six-Screw torque data.",
        }

    # Same cleaned rows as every other page (rework re-hits already removed).
    # Rows are already split per position (each left/right driver is its own
    # position), so every point below is one physical screw.
    # Torque stats use OK records only; NG records are counted in ng/ng_rate.
    by_position = {position: [] for position in SIX_SCREW_POSITION_LABELS}
    tightens = {position: 0 for position in SIX_SCREW_POSITION_LABELS}
    ngs = {position: 0 for position in SIX_SCREW_POSITION_LABELS}
    for row in rows:
        position = row["_logical_index"]
        if position not in by_position:
            continue
        tightens[position] += 1
        if not row["_is_ok"]:
            ngs[position] += 1
            continue  # NG torque (e.g. stripped ~0) would drag avg/min down
        if row["_torque"] is not None:
            by_position[position].append(float(row["_torque"]))

    points = []
    for position, meta in SIX_SCREW_POSITION_LABELS.items():
        values = by_position[position]
        total = tightens[position]
        points.append({
            "position": position,
            "name": meta["name"],
            "group": meta["group"],
            "label": meta["label"],
            "avg_torque": round(sum(values) / len(values), 4) if values else None,
            "min_torque": round(min(values), 4) if values else None,
            "max_torque": round(max(values), 4) if values else None,
            "sample_count": len(values),
            "tighten_total": total,
            "ng": ngs[position],
            "ng_rate": round(ngs[position] / total * 100.0, 3) if total else None,
        })

    return {
        "exists": any(point["sample_count"] > 0 for point in points),
        "requested_date": requested_date,
        "display_date": display_date,
        "is_historical": bool(fallback.get("is_historical")),
        "days_old": int(fallback.get("days_old", 0) or 0),
        "machine": pc.get("display", "Six Screws"),
        "points": points,
        "message": "",
    }


@app.get("/api/six_screw_torque_detail")
def api_six_screw_torque_detail():
    raw_date = request.args.get("date") or date.today().strftime("%Y-%m-%d")
    try:
        dash_date = normalize_to_dash_date(raw_date)
        return jsonify(calculate_six_screw_torque_detail(dash_date))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        app.logger.exception("Unable to build Six-Screw torque detail")
        return jsonify({"error": f"Unable to build torque detail: {exc}"}), 500


@app.route("/api/public_line_status")
def api_public_line_status():
    raw = request.args.get("date") or date.today().strftime("%Y-%m-%d")
    try:
        dash_date = normalize_to_dash_date(raw)
        return jsonify(build_public_line_status(dash_date))
    except Exception as exc:
        app.logger.exception("Unable to build public line status")
        snap = _load_public_snapshot()
        if snap:
            return jsonify(snap)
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
        for name in ("dashboard.css", "dashboard.js")
    ))
    return render_template("line_display.html", asset_version=asset_version,
                           line_name=LINE_NAME, machine_count=len(PC_CONFIG))

if __name__ == "__main__":
    # Pre-load bit-prediction history so the first page load is fast.
    threading.Thread(target=_warm_up_bit_history, daemon=True).start()
    # Line 4 = 5044, Line 5 = 5045. If two dashboards run on the same PC, give
    # each its own port: set DASHBOARD_PORT=<port> before starting.
    port = int(os.environ.get("DASHBOARD_PORT", "5044"))
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)