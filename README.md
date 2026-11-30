# Screw Fastening Monitor

A real-time dashboard for automated screw-fastening machines on an electronics assembly line. It turns raw machine logs into pass rates, NG hot spots and a **life prediction for every screwdriver bit**, so engineers can replace bits before they start producing defects.

> Built for and deployed on a production line. All data in this repo is **synthetic**: IPs, paths, serial numbers and thresholds are placeholders or examples.

![Line status](docs/line.png)

## Why

Each fastening machine writes a CSV log for every screw on a local PC, and in practice nobody reads those logs. As a result:

- a worn screwdriver bit is noticed only after it has caused a run of NG boards
- finding *which* screw position fails, *when*, and *why* means digging through files by hand on each machine
- the raw logs contain noise (angle-only steps, rework re-hits, barcode read failures) that makes naive pass rates wrong

This dashboard collects the logs from all machines automatically, cleans them, and shows the whole line on one page with plain-English alerts.

## Try it in one command (no machines needed)

```bash
pip install flask requests
python simulate.py --live
```

Then open **http://127.0.0.1:5054/**.

`simulate.py` generates about 45 days of synthetic machine logs in the machines' exact CSV formats. The real data readers and the real dashboard then run on those logs. The simulated line includes bit wear, sudden bit breaks, bit replacements, barcode failures and rework. In `--live` mode a new board is added every few seconds, and the page refreshes itself every 30 seconds.

| Option | Meaning |
|---|---|
| `--days 60` | days of history (default 45) |
| `--seed 7` | a different random line (same seed = same data) |
| `--port 5054` | dashboard port |
| `--generate-only` | only write the CSVs to `sim_data/` |

## Features

- **Line status**: a card per machine with a pass-rate gauge and a clear status (Normal / Watch / Engineering Check / Action), plus the reason behind every alert
- **Screw-bit health**: life prediction, replacement date and confidence for each screwdriver
- **Engineering analysis**: hourly NG rate, top NG positions, a position × hour heatmap, torque per board, and board serial-number lookup across machines
- **Data cleaning**: removes angle-only positions and rework re-hits, repairs rows broken by barcode-scanner failures, and treats unreadable serial numbers as unknown boards
- **Resilient**: falls back to earlier days when there is no production, keeps a last-good snapshot if a machine goes offline, and its readers handle locked or half-written files

![NG heatmap](docs/heatmap.png)

*Screw1 NG rate by position and hour (simulated data). The hottest rows (S1-6, S1-7, S1-17, S1-18) are all tightened by Driver 1, the driver whose bit the Screw Bit Health table flags as close to its replacement count.*

## How the bit-life prediction works

Each screwdriver's bit wears independently, so every driver gets its own model:

1. **Daily NG rate** since the bit was installed
2. **3-day smoothing**, weighted by screw count, so one bad day does not drive the prediction
3. **Linear trend** of smoothed NG rate against the cumulative screws tightened with that bit
4. **Remaining life** = the point where the trend crosses that driver's replacement threshold, converted to a date using the driver's recent pace
5. **Confidence score** (history length, R², upward trend). Life and date alerts fire only when confidence is high enough.

Back-testing showed that bits often fail *suddenly* rather than gradually. Two extra checks therefore run beside the trend model:

- **Planned replacement** at a fixed screw count, per driver
- **Short-term failure check**: the NG rate over the last 300 tightenings, compared with a per-driver limit

Thresholds are set per driver from that driver's own normal NG level, because drivers on the same machine can differ a lot. The **Bit Prediction Method** tab in the dashboard walks through every step with charts.

## Architecture

```
Machine PC (×3)                               Dashboard PC
┌───────────────────────────┐   HTTP/JSON    ┌──────────────────────────┐
│ machine software → CSV    │ ─────────────▶ │ app.py (Flask)           │
│ client_reader_*.py        │                │  cleaning, KPIs,         │
│ guard_reader_*.ahk        │                │  bit-life prediction     │
│  (restarts the reader)    │                │ templates/ + static/     │
└───────────────────────────┘                └──────────────────────────┘
```

**Tech stack:** Python, Flask, Requests, vanilla JavaScript + Canvas charts, AutoHotkey (watchdog on the machine PCs)

## Deploying on a real line

1. **On each machine PC:** run `client_reader/client_reader_*.py`, either with `start_reader_*.bat` or with `guard_reader_*.ahk`, which keeps the reader alive. Set the CSV location in the CONFIG block at the top of the file, or with the `TOP_PARENT` / `TOP_PREFIX` / `CSV_DIR` environment variables.
2. **On the dashboard PC:**
   ```bash
   set SCREW1_URL=http://<screw1-ip>:9001/api/get_csv_by_date
   set SCREW2_URL=http://<screw2-ip>:9001/api/get_csv_by_date
   set SIXSCREW_URL=http://<sixscrew-ip>:9101/api/get_csv_by_date
   python app.py          # http://<this-pc>:5044/
   ```
3. **Tune for your line:** re-derive `NG_THRESHOLDS`, `BIT_REPLACE_AT_SCREWS` and `BIT_SHORT_TERM_NG_LIMIT` in `app.py` from your own history (the comments there explain how), and add a `BIT_CHANGE_DATES` entry every time a bit is replaced.

`run_line4_replay.py` replays CSV folders copied from the machines through the same pipeline. Its `--backtest` mode compares predicted bit changes with the real ones.

## Project layout

```
app.py                  dashboard backend: data cleaning, KPIs, bit-life prediction
templates/, static/     dashboard page (HTML / CSS / JS)
client_reader/          per-machine CSV readers + AutoHotkey watchdogs
run_line4_replay.py     replay CSV folders through the real readers + dashboard
simulate.py             synthetic data generator + one-command demo
```
