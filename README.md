# Screw Fastening Monitor

A smart-factory dashboard for an automated screw-fastening line: two screw gantries and three collaborative robots (cobots) that fasten CPU sockets and heat sinks onto server boards. It turns raw machine logs into a live line view, shift throughput, per-screw NG hot spots and a **life prediction for every screwdriver bit**, so engineers can replace bits before they start producing defects.

> Built for and deployed on a production line. All data in this repo is **synthetic**: IPs, paths, serial numbers, the board layout and all thresholds are placeholders or examples.

![Line status](docs/line-status.png)

## Why

Each fastening machine writes a CSV log for every screw on its own PC, and in practice nobody reads those logs. As a result:

- a worn screwdriver bit is noticed only after it has caused a run of NG boards
- finding *which* screw position fails, *when*, and *why* means digging through files by hand on each machine
- the raw logs contain noise (positioning steps, cobot pre-run rounds, rework re-hits, barcode read failures) that makes naive pass rates wrong
- nobody can see at a glance whether the line is on target for the shift

This dashboard collects the logs from all five machines automatically, cleans them, and shows the whole line on one TV screen with plain-English alerts.

## Try it in one command (no machines needed)

```bash
pip install flask requests
python simulate.py --live
```

Then open **http://127.0.0.1:5055/**.

`simulate.py` generates about 45 days of synthetic machine logs in the machines' exact CSV formats. The real data readers and the real dashboard then run on those logs. The simulated line runs three shifts with breaks and random stops, and includes bit wear, sudden bit breaks, bit replacements, barcode failures, rework and positioning / pre-run rows that must be filtered out. In `--live` mode the line keeps running in real time (about one board every 2 minutes) and the page refreshes itself every 30 seconds.

| Option | Meaning |
|---|---|
| `--days 60` | days of history (default 45) |
| `--seed 7` | a different random line (same seed = same data) |
| `--port 5055` | dashboard port |
| `--generate-only` | only write the CSVs to `sim_data/` |

Review mode: add `?date=2026-11-20&time=14:30` to the URL to see the TV exactly as it looked at that moment.

## Features

- **Line status (TV view, 1920×1080, scales to any screen)**: a 3D line with one card per station (pass rate, NG, boards in the last hour), line pass rate vs yesterday, and a clear status per machine (Normal / Watch / Check / Act now) with the reason behind every alert
- **Shift throughput**: actual UPH vs target, run rate, running time with breaks excluded, shift progress, and boards per hour with each station's NG % overlaid
- **Inside a machine**: tap a station to see the board with every screw position coloured by its NG rate, plus NG reasons and hourly trend per screw

  ![Screw map](docs/screwmap.png)

- **Predictive maintenance**: life, replacement date and confidence for each screwdriver bit, with the bits that are due listed by date
- **Bit prediction tab**: every step of each driver's prediction shown with charts
- **Engineering tab**: per-shift table, production events (stops, NG hours, bit changes, status changes), hourly NG by machine, top NG positions, a position × hour heatmap, torque per board, and board serial-number lookup across machines
- **Data cleaning**: removes positioning steps and cobot pre-run rounds, removes rework re-hits, repairs rows broken by barcode-scanner failures, merges split log files after a software restart, and treats unreadable serial numbers as unknown boards
- **Resilient**: falls back to earlier days when there is no production, keeps a last-good snapshot if a machine goes offline, and its readers handle locked or half-written files. Bit changes are recorded in `bit_changes.json` and picked up without a restart

![NG heatmap](docs/ng-heatmap.png)

*Screw1 NG rate by position and hour (simulated data). The hottest rows (S1-5 to S1-8) are all tightened by Driver 4, the driver whose bit is past its planned screw count and is flagged "Check now" on the Line Status page.*

## How the bit-life prediction works

Each screwdriver's bit wears independently, so every driver gets its own model:

1. **Daily NG rate** since the bit was installed
2. **3-day smoothing**, weighted by screw count, so one bad day does not drive the prediction
3. **Linear trend** of smoothed NG rate against the cumulative screws tightened with that bit
4. **Remaining life** = the point where the trend crosses that driver's replacement threshold, converted to a date using the driver's recent pace
5. **Confidence score** (history length, R², upward trend). Life and date alerts fire only when confidence is high enough.

Back-testing on production data showed that bits often fail *suddenly* rather than gradually. Three extra checks therefore run beside the trend model:

- **Planned replacement** at a fixed screw count, per driver, set where that driver's NG-vs-bit-age curve starts to rise
- **Short-term failure check**: the NG rate over the last 300 tightenings, compared with a per-driver limit
- **Failure-reason check**: the free-spin rate of the current bit, compared with that bit's own normal level

Thresholds are set per driver from that driver's own normal NG level, because drivers on the same machine can differ a lot.

![Bit prediction](docs/bits.png)

## Architecture

```
Machine PCs (×5)                              Dashboard PC
Screw1, Screw2, Cobot1-3                      ┌──────────────────────────┐
┌───────────────────────────┐   HTTP/JSON    │ app.py (Flask)           │
│ machine software → CSV    │ ─────────────▶ │  cleaning, KPIs, shifts, │
│ client_reader_*.py        │                │  bit-life prediction     │
│ guard_reader_*.ahk        │                │ templates/ + static/     │
│  (restarts the reader)    │                │  (TV page, no internet   │
└───────────────────────────┘                │   needed: fonts bundled) │
                                             └──────────────────────────┘
```

**Tech stack:** Python, Flask, Requests, vanilla JavaScript + Canvas/SVG charts, AutoHotkey (watchdog on the machine PCs)

## Deploying on a real line

1. **On each machine PC:** run `client_reader/client_reader_*.py`, either with `start_reader_*.bat` or with `guard_reader_*.ahk`, which keeps the reader alive. Set the CSV location in the CONFIG block at the top of the file, or with the `TOP_PARENT` / `TOP_PREFIX` / `CSV_DIR` environment variables.
2. **On the dashboard PC:**
   ```bash
   set SCREW1_URL=http://<screw1-ip>:9001/api/get_csv_by_date
   set SCREW2_URL=http://<screw2-ip>:9001/api/get_csv_by_date
   set COBOT1_URL=http://<cobot1-ip>:9101/api/get_csv_by_date
   set COBOT2_URL=http://<cobot2-ip>:9102/api/get_csv_by_date
   set COBOT3_URL=http://<cobot3-ip>:9103/api/get_csv_by_date
   python app.py          # http://<this-pc>:5053/
   ```
3. **Tune for your line:** re-derive `NG_THRESHOLDS`, `BIT_REPLACE_AT_SCREWS` and `BIT_SHORT_TERM_NG_LIMIT` in `app.py` from your own history (the comments there explain how), set `SHIFTS`, `BREAK_WINDOWS` and `UPH_TARGET`, and add a line to `bit_changes.json` every time a bit is replaced.

`run_line3_replay.py` replays CSV folders copied from the machines through the same pipeline. Its `--backtest` mode compares predicted bit changes with the real ones.

## Project layout

```
app.py                  dashboard backend: data cleaning, KPIs, shifts, bit-life prediction
templates/, static/     dashboard page (HTML / CSS / JS: line view, screw map, charts)
client_reader/          per-machine CSV readers + AutoHotkey watchdogs
run_line3_replay.py     replay CSV folders through the real readers + dashboard
simulate.py             synthetic data generator + one-command demo
```
