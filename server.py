#!/usr/bin/env python3
"""Web dashboard server for Pikud HaOref alert tracking."""
import json
import logging
import queue
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import requests
from flask import Flask, Response, jsonify, render_template

from alerts import (
    CATEGORIES,
    _enrich_cities,
    _load_lamas,
    _now_il,
    _standardize,
    extract_duration_minutes,
    fetch_alert,
    fetch_history,
)

LAMAS_PATH = Path(__file__).parent / 'data/cities.json'
ALERT_LOG_PATH = Path(__file__).parent / 'alert_log.json'
ALERT_ARCHIVE_PATH = Path(__file__).parent / 'alert_archive.jsonl'
POLL_INTERVAL = 2.0
KEEPALIVE_INTERVAL = 15
ALERT_DISPLAY_MINUTES = 15
TZ = ZoneInfo('Asia/Jerusalem')

logging.basicConfig(
    format='%(asctime)s %(levelname)s %(message)s',
    datefmt='%H:%M:%S',
    level=logging.INFO,
)
log = logging.getLogger('waralerts')

app = Flask(__name__)
app.config['TEMPLATES_AUTO_RELOAD'] = True
lamas: Dict[str, Any] = {}

# --- SSE subscriber registry ---

_subscribers: list = []
_subscribers_lock = threading.Lock()
_last_alert_id: Optional[str] = None
_current_alert: Optional[Dict[str, Any]] = None

# --- Alert log (persistence) ---

_alert_log: List[Dict[str, Any]] = []
_alert_log_lock = threading.Lock()


def _now_iso() -> str:
    return datetime.now(TZ).isoformat()


def _load_alert_log() -> List[Dict[str, Any]]:
    if ALERT_LOG_PATH.exists():
        try:
            with open(ALERT_LOG_PATH, encoding='utf-8') as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return []
    return []


def _save_alert_log() -> None:
    cutoff = (datetime.now(TZ) - timedelta(hours=24)).isoformat()
    with _alert_log_lock:
        _alert_log[:] = [a for a in _alert_log if a.get('received_at', '') > cutoff]
        with open(ALERT_LOG_PATH, 'w', encoding='utf-8') as f:
            json.dump(_alert_log, f, ensure_ascii=False)


def _archive_alert(payload: dict) -> None:
    """Append alert to permanent JSONL archive (never pruned)."""
    line = json.dumps(payload, ensure_ascii=False)
    with open(ALERT_ARCHIVE_PATH, 'a', encoding='utf-8') as f:
        f.write(line + '\n')


def _alert_within_minutes(minutes: int) -> bool:
    """Check if the most recent logged alert is within N minutes."""
    with _alert_log_lock:
        if not _alert_log:
            return False
        last = _alert_log[-1]
    try:
        received = datetime.fromisoformat(last['received_at'])
        return datetime.now(TZ) - received < timedelta(minutes=minutes)
    except (KeyError, ValueError):
        return False


def _broadcast(event_type: str, data: Dict[str, Any]) -> None:
    payload = f'event: {event_type}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n'
    with _subscribers_lock:
        dead = []
        for q in _subscribers:
            try:
                q.put_nowait(payload)
            except queue.Full:
                dead.append(q)
        for q in dead:
            _subscribers.remove(q)


# --- Alert payload builder ---

def _build_alert_payload(alert: Dict[str, Any]) -> Dict[str, Any]:
    cat = alert.get('cat', 0)
    cities_raw = alert.get('data', [])
    if isinstance(cities_raw, str):
        cities_raw = [cities_raw]

    cat_name, cat_emoji = CATEGORIES.get(
        int(cat) if str(cat).isdigit() else -1,
        ('Unknown', '\u2757'),
    )
    enriched, regions, coords = _enrich_cities(cities_raw, lamas)
    duration = extract_duration_minutes(alert.get('desc', ''))

    return {
        'id': str(alert.get('id', '')),
        'cat': str(cat),
        'cat_name': cat_name,
        'cat_emoji': cat_emoji,
        'title': alert.get('title', ''),
        'desc': alert.get('desc', ''),
        'cities': enriched,
        'regions': sorted(regions),
        'coords': coords,
        'duration_min': duration,
        'timestamp': _now_il(),
    }


def _build_history_entry(e: Dict[str, Any]) -> Dict[str, Any]:
    cat = e.get('cat', e.get('category', 0))
    city_raw = e.get('data', '')
    cat_name, cat_emoji = CATEGORIES.get(
        int(cat) if str(cat).isdigit() else -1,
        ('Unknown', '\u2757'),
    )
    std = _standardize(city_raw)
    details = lamas.get(std, {})
    area = details.get('area', '')
    entry = {
        'alertDate': e.get('alertDate', ''),
        'cat': str(cat),
        'cat_name': cat_name,
        'cat_emoji': cat_emoji,
        'title': e.get('title', ''),
        'city': f'{city_raw} [{area}]' if area else city_raw,
        'region': area,
    }
    lat, lng = details.get('lat'), details.get('long')
    if lat is not None and lng is not None:
        entry['lat'] = lat
        entry['lng'] = lng
    return entry


def _build_history_payload(entries: list) -> list:
    return [_build_history_entry(e) for e in entries]


# --- Background poller ---

def _poller() -> None:
    global _last_alert_id, _current_alert
    while True:
        try:
            alert = fetch_alert()
        except requests.RequestException as exc:
            log.warning('Poll failed: %s', exc)
            alert = None

        alert_id = str(alert.get('id', '')) if alert else None

        if alert_id != _last_alert_id:
            if alert:
                _last_alert_id = alert_id
                _current_alert = alert
                payload = _build_alert_payload(alert)
                payload['received_at'] = _now_iso()
                cities = payload.get('cities', [])
                log.info(
                    'NEW ALERT id=%s cat=%s (%s) — %d cities: %s',
                    alert_id, payload.get('cat'), payload.get('cat_name'),
                    len(cities), ', '.join(cities[:5])
                    + (f' (+{len(cities) - 5} more)' if len(cities) > 5 else ''),
                )
                with _alert_log_lock:
                    _alert_log.append(payload)
                _save_alert_log()
                _archive_alert(payload)
                _broadcast('alert', payload)
            elif not _alert_within_minutes(ALERT_DISPLAY_MINUTES):
                _last_alert_id = alert_id
                _current_alert = None
                log.info('Alert cleared')
                _broadcast('clear', {'timestamp': _now_il()})
        elif alert:
            log.debug('Duplicate alert id=%s', alert_id)
        else:
            log.debug('No active alert')

        time.sleep(POLL_INTERVAL)


def _start_poller() -> None:
    t = threading.Thread(target=_poller, daemon=True)
    t.start()


# --- Flask routes ---

@app.route('/')
def index():
    return render_template('index.html')


@app.route('/api/areas')
def api_areas():
    """Return sorted list of all region/area names from lamas data."""
    areas = sorted({v['area'] for v in lamas.values() if v.get('area') and v['area'] != 'ישראל'})
    return jsonify(areas)


@app.route('/api/cities')
def api_cities():
    """Return cities grouped by area from lamas data."""
    grouped: Dict[str, List[str]] = {}
    for details in lamas.values():
        area = details.get('area', '')
        if area and area != 'ישראל':
            original = details.get('original_name', '')
            if original:
                grouped.setdefault(area, []).append(original)
    for area in grouped:
        grouped[area].sort()
    return jsonify(grouped)


def _extract_region(city: str) -> str:
    """Extract region from city string like 'CityName [Region]'."""
    if '[' in city and ']' in city:
        return city[city.rindex('[') + 1:city.rindex(']')]
    return ''


def _normalize_date(date_str: str) -> str:
    """Normalize date strings for consistent sorting.

    Oref uses 'YYYY-MM-DD HH:MM:SS', log uses ISO 8601.
    Convert both to a comparable ISO-like format.
    """
    if not date_str:
        return ''
    if 'T' not in date_str and ' ' in date_str:
        return date_str.replace(' ', 'T', 1)
    return date_str


def _log_to_history_rows() -> list:
    """Convert alert log entries to per-city history rows, deduped per wave.

    Multiple poller snapshots for the same wave produce duplicate
    per-city entries.  Dedup resets when consecutive entries are more
    than 2 minutes apart so the same city can reappear in later waves.
    """
    with _alert_log_lock:
        log_copy = list(_alert_log)

    seen: set = set()
    rows: list = []
    prev_time: Optional[datetime] = None

    for entry in log_copy:
        date = entry.get('received_at', entry.get('timestamp', ''))

        # Reset dedup when there's a gap > 2 minutes (new wave)
        try:
            curr_time = datetime.fromisoformat(date)
            if prev_time and (curr_time - prev_time) > timedelta(minutes=2):
                seen.clear()
            prev_time = curr_time
        except (ValueError, TypeError):
            pass

        base = {
            'alertDate': date,
            'cat': entry.get('cat', ''),
            'cat_name': entry.get('cat_name', ''),
            'cat_emoji': entry.get('cat_emoji', ''),
            'title': entry.get('title', ''),
        }
        for city in entry.get('cities', []):
            if city in seen:
                continue
            seen.add(city)
            row = dict(base)
            row['city'] = city
            row['region'] = _extract_region(city)
            std = _standardize(city.split(' [')[0] if ' [' in city else city)
            details = lamas.get(std, {})
            if details.get('lat') is not None and details.get('long') is not None:
                row['lat'] = details['lat']
                row['lng'] = details['long']
            rows.append(row)
    return rows


@app.route('/api/history')
def api_history():
    try:
        oref_entries = fetch_history()
    except requests.RequestException:
        oref_entries = []

    log_rows = _log_to_history_rows()

    # Log is primary source.  Use oref only for the period before
    # the log started so we don't duplicate what the poller captured.
    oref_rows = _build_history_payload(oref_entries)
    if log_rows:
        earliest_log = min(r.get('alertDate', '') for r in log_rows)
        oref_rows = [
            r for r in oref_rows
            if _normalize_date(r.get('alertDate', '')) < earliest_log
        ]

    combined = log_rows + oref_rows
    combined.sort(
        key=lambda r: _normalize_date(r.get('alertDate', '')), reverse=True,
    )
    return jsonify(combined)


@app.route('/api/current')
def api_current():
    if _current_alert:
        # Log entries are already built payloads (have received_at)
        if 'received_at' in _current_alert:
            return jsonify(_current_alert)
        return jsonify(_build_alert_payload(_current_alert))
    return jsonify(None)


@app.route('/stream')
def stream():
    client_queue: queue.Queue = queue.Queue(maxsize=50)
    with _subscribers_lock:
        _subscribers.append(client_queue)

    def generate():
        try:
            yield ': connected\n\n'
            while True:
                try:
                    msg = client_queue.get(timeout=KEEPALIVE_INTERVAL)
                    yield msg
                except queue.Empty:
                    yield ': keepalive\n\n'
        finally:
            with _subscribers_lock:
                try:
                    _subscribers.remove(client_queue)
                except ValueError:
                    pass

    return Response(
        generate(),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no',
        },
    )


if __name__ == '__main__':
    if LAMAS_PATH.exists():
        lamas.update(_load_lamas(str(LAMAS_PATH)))
        log.info('Loaded %d cities from lamas data', len(lamas))

    _alert_log.extend(_load_alert_log())
    if _alert_log:
        log.info('Loaded %d alerts from log', len(_alert_log))
        if _alert_within_minutes(ALERT_DISPLAY_MINUTES):
            last = _alert_log[-1]
            _last_alert_id = last.get('id')
            _current_alert = last
            log.info('Restored active alert: %s (%s)', last.get('cat_name'), last.get('id'))

    _start_poller()
    log.info('Starting dashboard at http://localhost:5004')
    app.run(host='127.0.0.1', port=5004, debug=False, threaded=True)
