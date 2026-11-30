"""
Simulation mode: run the Line 4 dashboard on SYNTHETIC data, no machines needed.

    simulate.py ──writes──> sim_data/  (CSV files in the exact machine formats)
                              │
                 run_line4_replay.py: the 3 real client readers ──HTTP──> app.py

What is simulated (all numbers are invented, not taken from a real line):
  - Boards flow through Screw1 -> Screw2 -> Six Screws, two shifts a day,
    Sundays off. The same board SN appears on all three machines.
  - Every screwdriver (電批) has its own bit. The NG rate rises as the bit
    wears; a technician replaces it near the end of its life. Now and then a
    bit breaks suddenly (NG jumps to ~35 % until it is replaced).
    Every replacement time is saved to sim_data/bit_changes.json, the
    equivalent of BIT_CHANGE_DATES in app.py.
  - Angle-only positions (torque 0, always OK) that exclude_screws filters out.
  - Barcode read failures ("ER,LON,23" on Screw1, "Disable" on Screw2) and
    rework re-hits (0 turns, NG 浮锁), which the readers / app.py clean up.

Usage:
    pip install flask requests
    python simulate.py                 # 45 days of history, then open the page
    python simulate.py --live          # ... and keep producing boards right now,
                                       #     the page updates itself every 30 s
    python simulate.py --days 60 --seed 7 --port 5054
    python simulate.py --generate-only # only write sim_data/, do not start anything

Open http://127.0.0.1:5054/  and stop with Ctrl+C.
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
# Six Screws: only the board's first row has the SN, 1-based 螺絲序號.
SIX_HEADER = ["時間", "PCB板SN", "螺絲序號", "電批ID", "扭力值", "圈數", "結果", "詳細原因"]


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
    torque: float
    torque_sd: float
    # list of (raw position, driver id, angle_only)
    positions: list
    drivers: dict = field(default_factory=dict)


def _screw_positions(n, angle_only, driver_of):
    return [(i, driver_of(i), i in angle_only) for i in range(n)]


SCREW1 = MachineSpec(
    "PC1", "Screw1", torque=90.0, torque_sd=1.2,
    positions=_screw_positions(
        18, {4, 11, 12, 15},
        lambda i: 1 if i in (5, 6, 16, 17) else 2 if i < 5 else 3 if i < 11 else 4),
    drivers={
        "1": DriverSpec(2.0, 14.0, 7000, 1 / 60000),
        "2": DriverSpec(0.4, 3.0, 30000, 1 / 200000),
        "3": DriverSpec(1.5, 8.0, 18000, 1 / 120000),
        "4": DriverSpec(0.3, 2.5, 36000, 1 / 250000),
    },
)
SCREW2 = MachineSpec(
    "PC2", "Screw2", torque=60.0, torque_sd=0.9,
    positions=_screw_positions(
        12, {0, 1, 5, 6},
        lambda i: 1 if i in (2, 3) else 2 if i in (4, 7) else 3 if i in (8, 9) else 4),
    drivers={
        "1": DriverSpec(0.6, 4.0, 12000, 1 / 20000),
        "2": DriverSpec(1.8, 7.0, 20000, 1 / 150000),
        "3": DriverSpec(0.8, 6.0, 6000, 1 / 40000),
        "4": DriverSpec(3.0, 9.0, 26000, 1 / 60000),
    },
)
# 螺絲序號 1/2 = left/right heat sink (drivers 1-6 each), 3-6 = upper screws U1-U4.
SIX = MachineSpec(
    "PC3", "Six Screws", torque=13.4, torque_sd=0.08,
    positions=[(1, d, False) for d in range(1, 7)] + [(2, d, False) for d in range(1, 7)]
              + [(3, 6, False), (4, 4, False), (5, 6, False), (6, 4, False)],
    drivers={
        "1": DriverSpec(0.05, 1.0, 40000, 1 / 400000),
        "2": DriverSpec(0.05, 1.0, 40000, 1 / 400000),
        "3": DriverSpec(0.05, 1.0, 40000, 1 / 400000),
        "4": DriverSpec(0.8, 5.0, 36000, 1 / 150000),
        "5": DriverSpec(0.05, 1.0, 40000, 1 / 400000),
        "6": DriverSpec(1.0, 5.5, 36000, 1 / 150000),
    },
)
MACHINES = [SCREW1, SCREW2, SIX]

WORN_REASONS = [("空轉", 0.6), ("滑牙", 0.25), ("扭力不良", 0.15)]
RANDOM_REASONS = [("浮鎖", 0.45), ("扭力不良", 0.25), ("漏鎖", 0.15), ("位置偏移", 0.15)]

# Production: two shifts with breaks. (start hour, end hour, boards per hour)
SHIFTS = [(6.5, 11.5, 34), (12.0, 15.0, 34), (15.0, 18.0, 30), (18.5, 23.0, 30)]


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

    def path(self, machine: MachineSpec, day: str) -> Path:
        if machine.key == "PC3":
            return self.out / "SixScrew" / f"{day.replace('-', '_')}.csv"
        return self.out / machine.name / "CSVFile" / day / f"{day}.csv"

    def write(self, machine: MachineSpec, day: str, lines: list[str]):
        p = self.path(machine, day)
        key = str(p)
        if key not in self.handles:
            for k in list(self.handles):         # a new day closes the old files
                self.handles.pop(k).close()
            new = not p.exists()
            p.parent.mkdir(parents=True, exist_ok=True)
            fh = open(p, "a", encoding="utf-8-sig" if new else "utf-8", newline="")
            if new:
                header = SIX_HEADER if machine.key == "PC3" else SCREW_HEADER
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

    # -- one board on one machine ------------------------------------------
    def _screw_rows(self, m: MachineSpec, t: datetime, sn_field: str, rework_ok: set = None):
        """rework_ok: positions that were already OK when the board comes back (None = first pass)."""
        rows, ok_positions, clock = [], set(), t
        for raw, drv, angle_only in m.positions:
            clock += timedelta(seconds=self.rng.uniform(2.0, 3.5))
            hhmmss = clock.strftime("%H:%M:%S")
            prog = "1" if angle_only else "0"
            if angle_only:
                rows.append([hhmmss, sn_field, str(raw), str(drv), prog, "1",
                             "0.00", "3.00", "1080", "OK", "", ""])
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
        return [",".join(r) for r in rows], ok_positions, clock

    def _six_rows(self, m: MachineSpec, t: datetime, sn: str):
        rows, clock = [], t
        for i, (seq, drv, _) in enumerate(m.positions):
            clock += timedelta(seconds=self.rng.uniform(1.5, 2.5))
            ok, worn = self.bits[m.key][str(drv)].tighten()
            self._maybe_change(m, str(drv), clock)
            torque, turns, reason = self._outcome(m, ok, worn)
            rows.append([clock.strftime("%H:%M:%S"), sn if i == 0 else "", str(seq), str(drv),
                         f"{torque:.3f}", f"{turns:.2f}", "OK" if ok else "NG", reason])
        return [",".join(r) for r in rows], clock

    def _outcome(self, m: MachineSpec, ok: bool, worn: bool):
        rng = self.rng
        if ok:
            return rng.gauss(m.torque, m.torque_sd), rng.gauss(5.5, 0.15), ""
        reason = pick(rng, WORN_REASONS if worn else RANDOM_REASONS)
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
            self._pending_gap = 120   # the line stops ~2 min for the change

    # -- one board through the whole line ----------------------------------
    def board(self, t: datetime):
        self._pending_gap = 0
        day = t.strftime("%Y-%m-%d")
        self.board_no += 1
        sn = f"SIM{t:%y%m%d}{self.board_no % 100000:05d}"

        # Screw1: occasional barcode read failure, written unquoted like the machine does.
        sn1 = "ER,LON,23" if self.rng.random() < 0.004 else sn
        n1 = sum(1 for _, _, a in SCREW1.positions if not a)
        lines, ok1, clock = self._screw_rows(SCREW1, t, sn1)
        self.writer.write(SCREW1, day, lines)

        sn2 = "Disable" if self.rng.random() < 0.003 else sn
        lines, _ok2, clock = self._screw_rows(SCREW2, clock + timedelta(seconds=20), sn2)
        self.writer.write(SCREW2, day, lines)

        lines, clock = self._six_rows(SIX, clock + timedelta(seconds=20), sn)
        self.writer.write(SIX, day, lines)

        # A few NG boards are sent through Screw1 again after repair.
        if len(ok1) < n1 and sn1 == sn and self.rng.random() < 0.15:
            lines, _, _ = self._screw_rows(SCREW1, clock + timedelta(seconds=30), sn, rework_ok=ok1)
            self.writer.write(SCREW1, day, lines)
        return self._pending_gap

    # -- whole days ---------------------------------------------------------
    def day(self, d: date, until: datetime = None):
        if d.weekday() == 6:      # Sunday off
            return
        for start, end, per_hour in SHIFTS:
            t = datetime.combine(d, datetime.min.time()) + timedelta(hours=start)
            stop = datetime.combine(d, datetime.min.time()) + timedelta(hours=end)
            while t < stop:
                if until and t >= until:
                    return
                gap = self.board(t)
                t += timedelta(seconds=3600 / per_hour * self.rng.uniform(0.7, 1.3) + gap)

    def save_changes(self, path: Path):
        path.write_text(json.dumps(self.changes, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Run the Line 4 dashboard on synthetic data")
    ap.add_argument("--days", type=int, default=45, help="days of history before today (default 45)")
    ap.add_argument("--seed", type=int, default=4, help="random seed (same seed = same data)")
    ap.add_argument("--out", default=str(HERE / "sim_data"), help="output folder (deleted and rewritten)")
    ap.add_argument("--port", type=int, default=5054, help="dashboard port")
    ap.add_argument("--live", action="store_true",
                    help="keep adding boards to today's files in real time (one every few seconds)")
    ap.add_argument("--live-interval", type=float, default=4.0, help="seconds between live boards")
    ap.add_argument("--generate-only", action="store_true", help="write sim_data/ and exit")
    args = ap.parse_args()

    out = Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    line = Line(out, args.seed)
    today = date.today()
    first = today - timedelta(days=args.days)
    now = datetime.now()
    print(f"Generating {first} .. {today} (today up to {now:%H:%M}) into {out} ...")
    t0 = time.time()
    d = first
    while d <= today:
        line.day(d, until=now if d == today else None)
        d += timedelta(days=1)
    line.writer.close()
    changes_file = out / "bit_changes.json"
    line.save_changes(changes_file)
    n_changes = sum(len(v) for per in line.changes.values() for v in per.values())
    print(f"  {line.board_no:,} boards, {n_changes} bit changes, {time.time() - t0:.0f} s")

    if args.generate_only:
        return

    cmd = [sys.executable, str(HERE / "run_line4_replay.py"),
           "--screw1", str(out / "Screw1" / "CSVFile"),
           "--screw2", str(out / "Screw2" / "CSVFile"),
           "--sixscrew", str(out / "SixScrew"),
           "--bit-start", first.isoformat(),
           "--bit-changes", str(changes_file),
           "--port", str(args.port)]
    proc = subprocess.Popen(cmd)
    print(f"\n>>> Dashboard: http://127.0.0.1:{args.port}/   (Ctrl+C to stop)\n")
    try:
        if not args.live:
            proc.wait()
            return
        print(f"Live mode: a new board every ~{args.live_interval:g} s on today's files.")
        # The dashboard reads bit changes only at start, so live boards keep
        # wearing the current bits (alerts can escalate while you watch).
        line.allow_changes = False
        while proc.poll() is None:
            time.sleep(args.live_interval * line.rng.uniform(0.6, 1.4))
            line.board(datetime.now())
    except KeyboardInterrupt:
        pass
    finally:
        line.writer.close()
        if proc.poll() is None:
            proc.terminate()


if __name__ == "__main__":
    main()
