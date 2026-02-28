# War Alerts

Pikud HaOref (Israel Home Front Command) live alert tracker -- CLI tool and web dashboard.

> **Note:** `CLAUDE.md` is a symlink to this file (`AGENTS.md`). Edit `AGENTS.md` directly.

## Critical rules

**NEVER add AI attribution.** No "Generated with Claude", no "Co-Authored-By", no emojis in commits.

**NEVER start the server.** The user runs `uv run python server.py` manually. Do not start, stop, or restart it.

---

## General guidelines

- When suggesting changes to a file, prefer breaking them into smaller chunks
- Never tell the user "you're absolutely right" or similar affirmations. Assume the user might be wrong and double-check their assumptions before proceeding
- Act autonomously on reversible changes; ask before changing CLI interface, API parsing logic, or persistence format
- **Explicit assumptions:** State assumptions clearly before proceeding. If requirements are ambiguous, ask targeted questions rather than guessing
- **No silent failures:** Surface errors explicitly. Never skip or ignore runtime exceptions. Fix all issues before finishing

## Development commands

### Setup
```bash
uv sync                                        # Install dependencies
```

### CLI
```bash
uv run python alerts.py                        # Live polling (every 2s)
uv run python alerts.py --once -v              # Single check, verbose
uv run python alerts.py --history              # Last 24h from API
uv run python alerts.py --cities ירושלים        # Filter to Jerusalem area
uv run python alerts.py --window 120 --csv alerts.csv --state state.json -v
```

### Web dashboard
```bash
uv run python server.py                        # http://localhost:5004
```

### CLI arguments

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
| `--cities` | all | Filter to matching city/region names (substring) |

## Architecture

### Project structure
```
waralerts/
├── alerts.py                    # CLI tool and shared logic
├── server.py                    # Flask web dashboard with SSE
├── templates/
│   └── index.html               # Dashboard (inline CSS + JS)
├── vendor/RedAlert/             # Reference project (git submodule)
│   └── apps/red_alerts_israel/
│       └── lamas_data.json      # City geodata: name -> area + lat/long (1453 cities)
├── alert_log.json               # Persisted alert log (auto-managed, last 24h)
├── pyproject.toml               # uv project config
├── AGENTS.md
└── CLAUDE.md                    # Symlink -> AGENTS.md
```

### Oref API endpoints

| Endpoint | Purpose |
|----------|---------|
| `oref.org.il/WarningMessages/alert/alerts.json` | Live alerts (polled) |
| `oref.org.il/WarningMessages/alert/History/AlertsHistory.json` | Last 24h history |

Both are undocumented. Responses may include UTF-8 BOM, empty bodies, or non-JSON strings. The code handles all cases defensively.

The live endpoint returns a dict with keys: `id`, `cat`, `title`, `data` (list of city names), `desc`.

The history endpoint returns a flat list with keys: `alertDate`, `title`, `data` (single city), `category` (not `cat`).

### Alert categories

| cat | Type |
|-----|------|
| 1 | Rockets |
| 2 | Home alert |
| 3 | Earthquake |
| 4 | Chemical/Radiological |
| 5 | Tsunami |
| 6 | Hostile aircraft |
| 7 | Hostile infiltration |
| 10 | Update |
| 13 | Pre-alert update |

### CLI components

- **Lamas geodata** -- loads `vendor/RedAlert/.../lamas_data.json` at startup. Maps city names to regions and coordinates
- **Duration parsing** -- regex extracts shelter time in minutes from Hebrew `desc` field
- **Alert windowing** -- `--window N` groups rapid-fire alerts within N seconds
- **City filtering** -- `--cities` does substring matching against city names and region names
- **Persistence** -- CSV appends one row per alert event. JSON state file enables dedup across restarts

### Web dashboard components

- **server.py** -- Flask app. Background thread polls oref API every 10s. SSE endpoint (`/stream`) broadcasts to connected browsers. API routes: `/api/areas`, `/api/cities`, `/api/history`, `/api/current`. Imports shared logic from `alerts.py`. Persists alerts to `alert_log.json` and keeps the current alert displayed for 15 minutes
- **templates/index.html** -- single-page dashboard with inline CSS + JS
  - SSE via `EventSource` for live updates
  - Area filter (31 regions, client-side, persisted in localStorage)
  - City filter (searchable, scoped to selected areas, persisted in localStorage)
  - Sound alerts via Web Audio API (mute toggle)
  - Dark/light theme toggle (localStorage)
  - Category color coding, glass morphism cards, pulse animation
  - CSS cascade layers, BEM naming, design tokens as custom properties

## Code practices

- All times displayed in Israel timezone (`Asia/Jerusalem`)
- Hebrew text preserved as-is from the API
- Vendor code in `vendor/` is reference only, read for data files
- `alerts.py` is both a standalone CLI and the import source for `server.py`
- Frontend: IIFE strict mode, data attributes for JS hooks, no innerHTML with dynamic content, ARIA state updates
- CSS: `@layer reset, base, components, utilities`, logical properties, mobile-first
- Dependencies managed with uv (`pyproject.toml` + `uv.lock`)

## Git standards

- Review changes with `git status` and `git diff` before staging
- Write concise, descriptive commit messages
- Commit after every small step, don't batch changes
- Never add AI attribution or co-authorship markers to commits

## Documentation standards

- Never include line numbers in documentation
- Reference files by path only
- Use sentence case in headings
