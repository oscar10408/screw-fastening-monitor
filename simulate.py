"""
Simulation mode: run the Line 3 dashboard on SYNTHETIC data, no machines needed.

    simulate.py ──writes──> sim_data/  (CSV files in the exact machine formats)
                              │
                 run_line3_replay.py: the 5 real client readers ──HTTP──> app.py

What is simulated (all numbers are invented, not taken from a real line):
  - Boards flow Screw1 -> Screw2 -> Cobot1 -> Cobot2 -> Cobot3, three shifts
    (production day 07:00 -> 07:00) with breaks, Sundays off, a few random
    line stops. The same board SN appears on all five machines.
  - Every screwdriver (電批) has its own bit. The NG rate rises as the bit
    wears; a technician replaces it near the end of its life. Now and then a
    bit breaks suddenly (NG jumps to ~35 %, mostly free-spin, until it is
    replaced). Screw2's bits are short-lived and break most often.
    Every replacement time is saved to sim_data/bit_changes.json, the
    equivalent of bit_changes.json / BIT_CHANGE_DATES in app.py.
  - Rows the dashboard must NOT count: Screw1 positioning steps (程序號 5),
    Screw2 positioning steps (程序號 0) and the Cobot1/2 pre-run round (輪數 1).
  - Barcode read failures ("ER,LON,23" on Screw1, "Disable" on Screw2) and
    rework re-hits (0 turns, NG 浮锁), which the readers / app.py clean up.
  - Cobots write the board SN on the board's first row only.

Usage:
    pip install flask requests
    python simulate.py                 # 45 days of history, then open the page
    python simulate.py --live          # ... and keep producing boards right now,
                                       #     the page updates itself every 30 s
    python simulate.py --days 60 --seed 7 --port 5055
    python simulate.py --generate-only # only write sim_data/, do not start anything

Open http://127.0.0.1:5055/  and stop with Ctrl+C.
"""
import argparse
import json
import random
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent

# ---------------------------------------------------------------------------
# Machine models (match PC_CONFIG in app.py)
# ---------------------------------------------------------------------------
# Screw1 / Screw2: one row per screw, every row has the board SN, 0-based index.
SCREW_HEADER = ["时间", "PCB板SN", "螺丝序号", "電批ID", "程序號", "輪數",
                "扭力值", "圈数", "角度", "结果", "详细原因", "备注"]
# Cobots: only the board's first row has the SN, 1-based 螺絲序號, one driver.
COBOT_HEADER = ["時間", "PCB板SN", "螺絲序號", "電批ID", "輪數", "扭力值", "圈數", "結果", "詳細原因"]


@dataclass
class DriverSpec:
    base_ng: float        # NG % of a fresh bit
    worn_ng: float        # NG % when the bit reaches its life
    life: int             # screws until the bit is normally replaced
    sudden_break: float   # chance per screw that the bit breaks suddenly


@dataclass
class MachineSpec:
    key: str
    name: str
    kind: str             # "screw" or "cobot"
    torque: float
    torque_sd: float
    # list of (raw position, driver id, program, counted)
    positions: list
    drivers: dict = field(default_factory=dict)
    pre_run: bool = False         # cobot logs every screw twice (輪數 1 = pre-run)
    random_reasons: list = None   # NG reasons of a healthy bit
    optional: set = field(default_factory=set)   # positions only some board models have


# Screw1: driver 2 = raw 0-3 (+12 on model B), driver 4 = raw 4-7,
# raw 8/9 = positioning step (程序號 5, torque ~9, never NG), driver 3 = raw 10-11.
SCREW1 = MachineSpec(
    "PC1", "Screw1", "screw", torque=90.0, torque_sd=1.2,
    positions=[(i, 2, "1", True) for i in range(4)] + [(i, 4, "1", True) for i in range(4, 8)]
              + [(8, 4, "5", False), (9, 4, "5", False)]
              + [(10, 3, "1", True), (11, 3, "1", True), (12, 2, "1", True)],
    optional={12},
    drivers={
        "2": DriverSpec(0.5, 3.0, 50000, 1 / 400000),
        "3": DriverSpec(2.5, 8.0, 15000, 1 / 150000),
        "4": DriverSpec(0.3, 2.5, 60000, 1 / 500000),
    },
)
# Screw2: driver 2 = raw 0-7, driver 4 = raw 8-15. 程序號 0 = positioning step on
# raw 0, 1, 5, 8, 9, 13 (torque 0 on driver 2, ~18 on driver 4); 程序號 1 = real.
_S2_POS = {0, 1, 5, 8, 9, 13}
SCREW2 = MachineSpec(
    "PC2", "Screw2", "screw", torque=60.0, torque_sd=0.9,
    positions=[(i, 2 if i < 8 else 4, "0" if i in _S2_POS else "1", i not in _S2_POS) for i in range(16)],
    drivers={
        "2": DriverSpec(2.0, 8.0, 20000, 1 / 50000),
        "4": DriverSpec(2.5, 9.0, 22000, 1 / 60000),
    },
    random_reasons=[("空轉", 0.75), ("浮鎖", 0.1), ("扭力不良", 0.1), ("位置偏移", 0.05)],
)
COBOT1 = MachineSpec(
    "PC3", "Cobot1", "cobot", torque=13.4, torque_sd=0.08,
    positions=[(i, 1, "", True) for i in range(1, 7)], pre_run=True,
    drivers={"1": DriverSpec(0.03, 0.4, 10**7, 1 / 3000000)},
)
COBOT2 = MachineSpec(
    "PC4", "Cobot2", "cobot", torque=13.4, torque_sd=0.08,
    positions=[(i, 1, "", True) for i in range(1, 7)], pre_run=True,
    drivers={"1": DriverSpec(0.02, 0.4, 10**7, 1 / 3000000)},
)
COBOT3 = MachineSpec(
    "PC5", "Cobot3", "cobot", torque=8.0, torque_sd=0.06,
    positions=[(i, 1, "", True) for i in range(1, 5)],
    drivers={"1": DriverSpec(1.5, 3.0, 10**7, 1 / 3000000)},
    random_reasons=[("滑牙", 0.8), ("扭力不良", 0.1), ("浮鎖", 0.1)],
)
MACHINES = [SCREW1, SCREW2, COBOT1, COBOT2, COBOT3]

WORN_REASONS = [("空轉", 0.6), ("滑牙", 0.25), ("扭力不良", 0.15)]
RANDOM_REASONS = [("浮鎖", 0.45), ("扭力不良", 0.25), ("漏鎖", 0.15), ("位置偏移", 0.15)]

# Production (hours from midnight, boards per hour). Matches SHIFTS and
# BREAK_WINDOWS in app.py: 07:00-15:30, 15:30-24:00, 00:00-07:00,
# breaks 11:30-12:00 and 19:30-20:00. Night shift runs a bit slower.
RUN_WINDOWS = [(0.0, 7.0, 26), (7.0, 11.5, 32), (12.0, 15.5, 32),
               (15.5, 19.5, 30), (20.0, 24.0, 30)]
STOP_CHANCE_PER_BOARD = 1 / 400    # unplanned stop (material, jam, ...)


# ---------------------------------------------------------------------------
# Bit state
# ---------------------------------------------------------------------------
class Bit:
    def __init__(self, spec: DriverSpec, rng: random.Random):
        self.spec, self.rng = spec, rng
        self.reset()

    def reset(self):
        self.count = 0
        self.broken_for = 0              # screws since a sudden break (0 = ok)
        # each bit is a bit different
        self.life = int(self.spec.life * self.rng.uniform(0.85, 1.15))

    def ng_probability(self) -> tuple[float, bool]:
        """(probability of NG, is the NG caused by bit wear)"""
        if self.broken_for:
            return 0.35, True
        s = self.spec
        wear = min(self.count / self.life, 1.4) ** 3
        p_wear = (s.worn_ng - s.base_ng) * wear / 100.0
        return s.base_ng / 100.0 + p_wear, self.rng.random() < p_wear / max(p_wear + s.base_ng / 100.0, 1e-9)

    def tighten(self) -> tuple[bool, bool]:
        """One screw -> (ok, worn_reason)."""
        self.count += 1
        if self.broken_for:
            self.broken_for += 1
        elif self.rng.random() < self.spec.sudden_break:
            self.broken_for = 1
        p, worn = self.ng_probability()
        ok = self.rng.random() >= p
        return ok, worn

    def needs_change(self) -> bool:
        """A technician changes the bit at end of life, or soon after a break."""
        if self.broken_for:
            return self.broken_for > self.rng.randint(150, 600)
        return self.count >= self.life


def pick(rng, weighted):
    r, acc = rng.random(), 0.0
    for value, w in weighted:
        acc += w
        if r < acc:
            return value
    return weighted[-1][0]


# ---------------------------------------------------------------------------
# Row writers
# ---------------------------------------------------------------------------
class Writer:
    def __init__(self, out: Path):
        self.out = out
        self.handles = {}
        self.day = None

    def path(self, machine: MachineSpec, day: str) -> Path:
        if machine.kind == "cobot":
            return self.out / machine.name / f"{day.replace('-', '_')}.csv"
        return self.out / machine.name / "CSVFile" / day / f"{day}.csv"

    def write(self, machine: MachineSpec, day: str, lines: list[str]):
        if day != self.day:                       # a new day closes the old files
            self.close()
            self.day = day
        p = self.path(machine, day)
        key = str(p)
        if key not in self.handles:
            new = not p.exists()
            p.parent.mkdir(parents=True, exist_ok=True)
            fh = open(p, "a", encoding="utf-8-sig" if new else "utf-8", newline="")
            if new:
                header = COBOT_HEADER if machine.kind == "cobot" else SCREW_HEADER
                fh.write(",".join(header) + "\r\n")
            self.handles[key] = fh
        fh = self.handles[key]
        fh.write("".join(line + "\r\n" for line in lines))
        fh.flush()

    def close(self):
        for fh in self.handles.values():
            fh.close()
        self.handles.clear()


class Line:
    def __init__(self, out: Path, seed: int):
        self.rng = random.Random(seed)
        self.writer = Writer(out)
        self.bits = {m.key: {d: Bit(s, self.rng) for d, s in m.drivers.items()} for m in MACHINES}
        self.changes = {m.key: {} for m in MACHINES}
        self.board_no = 0
        self.allow_changes = True
        self._pending_gap = 0
        self._model_b = {}        # production day -> runs model B (has S1-13)

    def model_b(self, d: date) -> bool:
        if d not in self._model_b:
            self._model_b[d] = self.rng.random() < 0.3
        return self._model_b[d]

    # -- one board on a screw gantry -----------------------------------------
    def _screw_rows(self, m: MachineSpec, t: datetime, sn_field: str, model_b: bool, rework_ok: set = None):
        """rework_ok: positions that were already OK when the board comes back (None = first pass)."""
        rows, ok_positions, clock = [], set(), t
        for raw, drv, prog, counted in m.positions:
            if raw in m.optional and not model_b:
                continue
            clock += timedelta(seconds=self.rng.uniform(2.0, 3.5))
            hhmmss = clock.strftime("%H:%M:%S")
            if not counted:
                # positioning step: never NG; torque 0 on driver 2, small torque otherwise
                torque = 0.0 if (m.key == "PC2" and drv == 2) else self.rng.gauss(9.0 if m.key == "PC1" else 18.0, 0.3)
                rows.append([hhmmss, sn_field, str(raw), str(drv), prog, "1",
                             f"{torque:.2f}", "1.00", "360", "OK", "", ""])
                continue
            if rework_ok is not None and raw in rework_ok:
                # Board sent through again: tight screws cannot turn -> NG 浮锁, ~0 turns.
                rows.append([hhmmss, sn_field, str(raw), str(drv), prog, "1",
                             f"{m.torque * self.rng.uniform(1.0, 1.1):.2f}", "0.10", "36",
                             "NG", "浮锁", ""])
                continue
            ok, worn = self.bits[m.key][str(drv)].tighten()
            self._maybe_change(m, str(drv), clock)
            torque, turns, reason = self._outcome(m, ok, worn)
            if ok:
                ok_positions.add(raw)
            rows.append([hhmmss, sn_field, str(raw), str(drv), prog, "1",
                         f"{torque:.2f}", f"{turns:.2f}", f"{turns * 360:.0f}",
                         "OK" if ok else "NG", reason, ""])
        n_counted = sum(1 for raw, _, _, c in m.positions if c and (raw not in m.optional or model_b))
        return [",".join(r) for r in rows], ok_positions, n_counted, clock

    # -- one board on a cobot ------------------------------------------------
    def _cobot_rows(self, m: MachineSpec, t: datetime, sn: str):
        rows, clock = [], t
        if m.pre_run:
            # 輪數 1: every screw is run in first (torque 0, never NG)
            for seq, drv, _, _ in m.positions:
                clock += timedelta(seconds=self.rng.uniform(1.2, 1.8))
                rows.append([clock.strftime("%H:%M:%S"), "", str(seq), str(drv), "1",
                             "0.000", f"{self.rng.gauss(4.0, 0.1):.2f}", "OK", ""])
        for seq, drv, _, _ in m.positions:
            clock += timedelta(seconds=self.rng.uniform(1.5, 2.5))
            ok, worn = self.bits[m.key][str(drv)].tighten()
            self._maybe_change(m, str(drv), clock)
            torque, turns, reason = self._outcome(m, ok, worn)
            rows.append([clock.strftime("%H:%M:%S"), "", str(seq), str(drv), "2" if m.pre_run else "1",
                         f"{torque:.3f}", f"{turns:.2f}", "OK" if ok else "NG", reason])
        rows[0][1] = sn            # the SN is written on the board's first row only
        return [",".join(r) for r in rows], clock

    def _outcome(self, m: MachineSpec, ok: bool, worn: bool):
        rng = self.rng
        if ok:
            return rng.gauss(m.torque, m.torque_sd), rng.gauss(5.5, 0.15), ""
        reason = pick(rng, WORN_REASONS if worn else (m.random_reasons or RANDOM_REASONS))
        if reason == "空轉":
            return m.torque * rng.uniform(0.05, 0.3), rng.uniform(6.5, 9.0), reason
        if reason in ("浮鎖", "漏鎖"):
            return m.torque * rng.uniform(0.0, 0.5), rng.uniform(0.5, 3.0), reason
        return m.torque * rng.uniform(0.6, 0.9), rng.gauss(5.4, 0.3), reason

    def _maybe_change(self, m: MachineSpec, drv: str, when: datetime):
        bit = self.bits[m.key][drv]
        if self.allow_changes and bit.needs_change():
            change_at = when + timedelta(seconds=1)
            bit.reset()
            self.changes[m.key].setdefault(drv, []).append(change_at.strftime("%Y-%m-%d %H:%M:%S"))
            self._pending_gap = max(self._pending_gap, 600)   # the line stops ~10 min for the change

    # -- one board through the whole line ----------------------------------
    def board(self, t: datetime, prod_day: date):
        self._pending_gap = 0
        self.board_no += 1
        sn = f"SIM{prod_day:%y%m%d}{self.board_no % 100000:05d}"
        model_b = self.model_b(prod_day)

        # Screw1: occasional barcode read failure, written unquoted like the machine does.
        sn1 = "ER,LON,23" if self.rng.random() < 0.004 else sn
        lines, ok1, n1, clock = self._screw_rows(SCREW1, t, sn1, model_b)
        self.writer.write(SCREW1, f"{t:%Y-%m-%d}", lines)

        sn2 = "Disable" if self.rng.random() < 0.003 else sn
        lines, _ok2, _n2, clock = self._screw_rows(SCREW2, clock + timedelta(seconds=15), sn2, model_b)
        self.writer.write(SCREW2, f"{clock:%Y-%m-%d}", lines)

        for m in (COBOT1, COBOT2, COBOT3):
            lines, clock = self._cobot_rows(m, clock + timedelta(seconds=12), sn)
            self.writer.write(m, f"{clock:%Y-%m-%d}", lines)

        # A few NG boards are sent through Screw1 again after repair.
        if len(ok1) < n1 and sn1 == sn and self.rng.random() < 0.15:
            lines, _, _, c2 = self._screw_rows(SCREW1, clock + timedelta(seconds=30), sn, model_b, rework_ok=ok1)
            self.writer.write(SCREW1, f"{c2:%Y-%m-%d}", lines)

        if self.rng.random() < STOP_CHANCE_PER_BOARD:
            self._pending_gap = max(self._pending_gap, self.rng.uniform(12, 45) * 60)
        return self._pending_gap

    # -- production schedule ---------------------------------------------------
    @staticmethod
    def production_day(t: datetime) -> date:
        return (t - timedelta(hours=7)).date()

    def next_start(self, t: datetime) -> datetime:
        """First moment >= t when the line runs (inside a run window, not on a Sunday production day)."""
        for _ in range(16):
            midnight = datetime.combine(t.date(), datetime.min.time())
            for start, end, _uph in RUN_WINDOWS:
                ws, we = midnight + timedelta(hours=start), midnight + timedelta(hours=end)
                candidate = max(t, ws)
                if candidate < we and self.production_day(candidate).weekday() != 6:
                    return candidate
            t = midnight + timedelta(days=1)
        return t

    def uph_at(self, t: datetime) -> float:
        h = t.hour + t.minute / 60
        for start, end, uph in RUN_WINDOWS:
            if start <= h < end:
                return uph
        return RUN_WINDOWS[0][2]

    def run(self, t: datetime, until: datetime) -> datetime:
        """Produce boards from t until `until`; returns the start time of the next board."""
        t = self.next_start(t)
        while t < until:
            gap = self.board(t, self.production_day(t))
            t = self.next_start(t + timedelta(seconds=3600 / self.uph_at(t) * self.rng.uniform(0.7, 1.3) + gap))
        return t

    def save_changes(self, path: Path):
        path.write_text(json.dumps(self.changes, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Run the Line 3 dashboard on synthetic data")
    ap.add_argument("--days", type=int, default=45, help="days of history before today (default 45)")
    ap.add_argument("--seed", type=int, default=3, help="random seed (same seed = same data)")
    ap.add_argument("--out", default=str(HERE / "sim_data"), help="output folder (deleted and rewritten)")
    ap.add_argument("--port", type=int, default=5055, help="dashboard port")
    ap.add_argument("--live", action="store_true",
                    help="keep the line running in real time after the history (new boards appear as they finish)")
    ap.add_argument("--generate-only", action="store_true", help="write sim_data/ and exit")
    args = ap.parse_args()

    out = Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    line = Line(out, args.seed)
    # A board takes ~3 min to pass all five stations. Boards are only written
    # once their last row is in the past, so nothing has a future timestamp.
    lag = timedelta(minutes=4)
    now = datetime.now()
    first = Line.production_day(now) - timedelta(days=args.days)
    print(f"Generating production days {first} .. {Line.production_day(now)} (up to {now:%Y-%m-%d %H:%M}) into {out} ...")
    t0 = time.time()
    next_board = line.run(datetime.combine(first, datetime.min.time()) + timedelta(hours=7), now - lag)
    line.writer.close()
    changes_file = out / "bit_changes.json"
    line.save_changes(changes_file)
    n_changes = sum(len(v) for per in line.changes.values() for v in per.values())
    print(f"  {line.board_no:,} boards, {n_changes} bit changes, {time.time() - t0:.0f} s")

    if args.generate_only:
        return

    cmd = [sys.executable, str(HERE / "run_line3_replay.py"),
           "--screw1", str(out / "Screw1" / "CSVFile"),
           "--screw2", str(out / "Screw2" / "CSVFile"),
           "--cobot1", str(out / "Cobot1"),
           "--cobot2", str(out / "Cobot2"),
           "--cobot3", str(out / "Cobot3"),
           "--bit-start", first.isoformat(),
           "--bit-changes", str(changes_file),
           "--port", str(args.port)]
    proc = subprocess.Popen(cmd)
    print(f"\n>>> Dashboard: http://127.0.0.1:{args.port}/   (Ctrl+C to stop)\n")
    try:
        if not args.live:
            proc.wait()
            return
        print("Live mode: the line keeps running at its normal pace (about one board every 2 min).")
        # The dashboard reads bit changes only at start, so live boards keep
        # wearing the current bits (alerts can escalate while you watch).
        line.allow_changes = False
        while proc.poll() is None:
            time.sleep(5)
            next_board = line.run(next_board, datetime.now() - lag)
    except KeyboardInterrupt:
        pass
    finally:
        line.writer.close()
        if proc.poll() is None:
            proc.terminate()


if __name__ == "__main__":
    main()
