#!/usr/bin/env python3
"""Web dashboard server for Pikud HaOref alert tracking."""
import json
import queue
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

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

LAMAS_PATH = Path(__file__).parent / 'vendor/RedAlert/apps/red_alerts_israel/lamas_data.json'
POLL_INTERVAL = 10.0
KEEPALIVE_INTERVAL = 15

app = Flask(__name__)
app.config['TEMPLATES_AUTO_RELOAD'] = True
lamas: Dict[str, Any] = {}

# --- SSE subscriber registry ---

_subscribers: list = []
_subscribers_lock = threading.Lock()
_last_alert_id: Optional[str] = None
_current_alert: Optional[Dict[str, Any]] = None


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
    enriched, regions = _enrich_cities(cities_raw, lamas)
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
        'duration_min': duration,
        'timestamp': _now_il(),
    }


def _build_history_payload(entries: list) -> list:
    result = []
    for e in entries:
        cat = e.get('cat', e.get('category', 0))
        city_raw = e.get('data', '')
        cat_name, cat_emoji = CATEGORIES.get(
            int(cat) if str(cat).isdigit() else -1,
            ('Unknown', '\u2757'),
        )
        std = _standardize(city_raw)
        details = lamas.get(std, {})
        area = details.get('area', '')
        city_display = f'{city_raw} [{area}]' if area else city_raw
        result.append({
            'alertDate': e.get('alertDate', ''),
            'cat': str(cat),
            'cat_name': cat_name,
            'cat_emoji': cat_emoji,
            'title': e.get('title', ''),
            'city': city_display,
            'region': area,
        })
    return result


# --- Background poller ---

def _poller() -> None:
    global _last_alert_id, _current_alert
    while True:
        try:
            alert = fetch_alert()
        except requests.RequestException:
            alert = None

        alert_id = str(alert.get('id', '')) if alert else None

        if alert_id != _last_alert_id:
            _last_alert_id = alert_id
            _current_alert = alert
            if alert:
                _broadcast('alert', _build_alert_payload(alert))
            else:
                _broadcast('clear', {'timestamp': _now_il()})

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


@app.route('/api/history')
def api_history():
    try:
        entries = fetch_history()
    except requests.RequestException as e:
        return jsonify({'error': str(e)}), 502
    return jsonify(_build_history_payload(entries))


@app.route('/api/current')
def api_current():
    if _current_alert:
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
        print(f'Loaded {len(lamas)} cities from lamas data')
    _start_poller()
    print('Starting dashboard at http://localhost:5004')
    app.run(host='127.0.0.1', port=5004, debug=False, threaded=True)
