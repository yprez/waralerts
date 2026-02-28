# War Alerts

CLI tool for tracking Pikud HaOref (Israel Home Front Command) live alerts.

---

## What is this

A Python CLI that polls the official Pikud HaOref API for real-time missile alerts, hostile aircraft intrusions, earthquakes, and other civil defense warnings. Outputs enriched alerts with category names, region mapping, and shelter duration.

---

## Quick start

```bash
# Live polling (every 2s)
python3 alerts.py

# Single check
python3 alerts.py --once -v

# Last 24h history
python3 alerts.py --history

# With alert windowing and CSV logging
python3 alerts.py --window 120 --csv alerts.csv --state state.json -v
```

---

## Project structure

```
waralerts/
├── alerts.py                              # Main script (single file)
├── vendor/RedAlert/                       # Reference project (git clone)
│   └── apps/red_alerts_israel/
│       ├── red_alerts_israel.py           # Their HA integration (reference only)
│       ├── lamas_data.json                # City geodata: name -> area + lat/long
│       └── lamas.json                     # Additional data
├── AGENTS.md                              # This file
└── CLAUDE.md                              # Symlink to AGENTS.md
```

---

## API endpoints

| Endpoint | Purpose |
|----------|---------|
| `oref.org.il/WarningMessages/alert/alerts.json` | Live alerts (polled) |
| `oref.org.il/WarningMessages/alert/History/AlertsHistory.json` | Last 24h history |

Both are undocumented. Responses may include UTF-8 BOM, empty bodies, or non-JSON strings. The code handles all these cases defensively.

The live endpoint returns a single dict (or list of dicts) with keys: `id`, `cat`, `title`, `data` (list of city names), `desc`.

The history endpoint returns a flat list where each entry is one city per alert, with keys: `alertDate`, `title`, `data` (single city name), `category` (not `cat`).

---

## Alert categories

| cat | Type | Emoji |
|-----|------|-------|
| 1 | Rockets | rocket |
| 2 | Home alert | warning |
| 3 | Earthquake | globe |
| 4 | Chemical/Radiological | radioactive |
| 5 | Tsunami | wave |
| 6 | Hostile aircraft | plane |
| 7 | Hostile infiltration | skull |
| 13 | Pre-alert update | ogre |

Source: [RedAlert](https://github.com/idodov/RedAlert)

---

## CLI arguments

| Flag | Default | Description |
|------|---------|-------------|
| `--interval` | 2.0 | Polling interval in seconds |
| `--timeout` | 10.0 | HTTP timeout in seconds |
| `--once` | off | Single check, then exit |
| `--cat` | all | Filter by category number |
| `-v` | off | Verbose: print every poll |
| `--history` | off | Fetch last 24h and exit |
| `--window` | 0 | Accumulation window in seconds (0=disabled) |
| `--csv` | none | Append alerts to CSV file |
| `--state` | none | JSON state file for crash recovery |

---

## Key features

**Lamas geodata:** City names from alerts are matched against `vendor/RedAlert/apps/red_alerts_israel/lamas_data.json` (1453 cities) to resolve region names and coordinates. City name standardization strips parens/quotes for matching, with special-case handling for names like `ג'ת`.

**Duration parsing:** Hebrew `desc` field is parsed for shelter time using regex (`(\d+)\s+(דקות|דקה)`).

**Alert windowing:** With `--window N`, rapid-fire alerts with the same ID are grouped within an N-second window. All affected cities accumulate. The summary is printed when the window expires or a new alert ID appears. Ctrl-C flushes any open window.

**CSV persistence:** Each flushed alert (or single alert without windowing) appends a row with: timestamp, alert_id, cat, cat_name, title, cities, regions, duration_min, desc.

**State recovery:** The `--state` file stores the last alert ID. On restart, this prevents re-emitting the same alert.

---

## Dependencies

- Python 3.9+ (for `zoneinfo`)
- `requests`

---

## Conventions

- Single-file script, no package structure
- All times displayed in Israel timezone (`Asia/Jerusalem`)
- Hebrew text preserved as-is from the API
- Vendor code in `vendor/` is reference only, not imported
