#!/usr/bin/env python3
import argparse
import csv
import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

import requests
from zoneinfo import ZoneInfo

URL = 'https://www.oref.org.il/WarningMessages/alert/alerts.json'
HISTORY_URL = 'https://www.oref.org.il/WarningMessages/alert/History/AlertsHistory.json'

HEADERS = {
    'Referer': 'https://www.oref.org.il/',
    'X-Requested-With': 'XMLHttpRequest',
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/110.0.0.0 Safari/537.36',
    'Accept': 'application/json',
    'Accept-Encoding': 'gzip, deflate, br',
    'Accept-Language': 'he,en;q=0.9',
    'Connection': 'keep-alive',
    'Pragma': 'no-cache',
    'Cache-Control': 'no-cache',
}

# Alert categories from Pikud HaOref API.
# Source: https://github.com/idodov/RedAlert
CATEGORIES = {
    0:  ('Unknown',                '❗'),
    1:  ('Rockets',                '🚀'),
    2:  ('Home alert',             '⚠️'),
    3:  ('Earthquake',             '🌍'),
    4:  ('Chemical/Radiological',  '☢️'),
    5:  ('Tsunami',                '🌊'),
    6:  ('Hostile aircraft',       '🛩️'),
    7:  ('Hostile infiltration',   '💀'),
    10: ('Update',                 'ℹ️'),
    13: ('Pre-alert update',       '👹'),
}

# --- Duration parsing ---

DURATION_RE = re.compile(r'(\d+)\s+(דקות|דקה)')


def extract_duration_minutes(desc: str) -> Optional[int]:
    """Extract shelter duration in minutes from Hebrew description."""
    if not desc:
        return None
    m = DURATION_RE.search(desc)
    if m:
        try:
            return int(m.group(1))
        except ValueError:
            return None
    return None


# --- Lamas geodata (city -> area/coordinates) ---

CLEAN_NAME_RE = re.compile(r"[\(\)'\"]+")
_PRESERVE_NAMES = {"ג'ת", "ח'וואלד"}


def _standardize(name: str) -> str:
    """Standardize city name for lookup: strip parens/quotes."""
    name = name.strip()
    if name in _PRESERVE_NAMES:
        return name
    return CLEAN_NAME_RE.sub("", name)


def _load_lamas(path: str) -> Dict[str, Dict[str, Any]]:
    """Build flat city->details map from lamas_data.json."""
    with open(path, encoding='utf-8') as f:
        raw = json.load(f)
    city_map: Dict[str, Dict[str, Any]] = {}
    for area, cities in raw.get("areas", {}).items():
        if not isinstance(cities, dict):
            continue
        for city_name, coords in cities.items():
            if not isinstance(coords, dict):
                continue
            std = _standardize(city_name)
            if std:
                city_map[std] = {
                    "original_name": city_name,
                    "area": area,
                    "lat": coords.get("lat"),
                    "long": coords.get("long"),
                }
    return city_map


def _enrich_cities(cities_raw: List[str], lamas: Dict) -> tuple:
    """Look up cities in lamas data. Returns (enriched_list, regions_set, coords_list)."""
    enriched = []
    regions: Set[str] = set()
    coords = []
    for city in sorted(cities_raw):
        std = _standardize(city)
        details = lamas.get(std, {})
        area = details.get('area', '')
        if area:
            regions.add(area)
            enriched.append(f'{city} [{area}]')
        else:
            enriched.append(city)
        lat, lng = details.get('lat'), details.get('long')
        if lat is not None and lng is not None:
            coords.append({'name': city, 'area': area, 'lat': lat, 'lng': lng})
    return enriched, regions, coords


def _filter_cities(cities_raw: List[str], watch_list: List[str], lamas: Dict) -> List[str]:
    """Filter cities to only those matching the watch list.

    Matches against city name and region name (substring, case-insensitive).
    E.g. watch_list=["ירושלים"] matches "ירושלים - מרכז" and any city in "מחוז ירושלים".
    """
    if not watch_list:
        return cities_raw
    matched = []
    for city in cities_raw:
        std = _standardize(city)
        details = lamas.get(std, {})
        area = details.get('area', '')
        for term in watch_list:
            if term in city or term in area:
                matched.append(city)
                break
    return matched


# --- API functions ---

def _decode_response(resp: requests.Response) -> str:
    """Decode response body, stripping BOM."""
    return resp.content.decode('utf-8-sig', errors='replace').strip()


def fetch_alert(timeout_s: float = 10.0) -> Optional[Dict[str, Any]]:
    resp = requests.get(URL, headers=HEADERS, timeout=timeout_s)
    resp.raise_for_status()

    text = _decode_response(resp)
    if not text:
        return None

    if not (text.startswith('{') or text.startswith('[')):
        return None

    payload = json.loads(text)

    if isinstance(payload, dict):
        return payload

    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict):
                return item
        return None

    return None


def fetch_history(timeout_s: float = 10.0) -> List[Dict[str, Any]]:
    resp = requests.get(HISTORY_URL, headers=HEADERS, timeout=timeout_s)
    resp.raise_for_status()

    text = _decode_response(resp)
    if not text:
        return []

    data = json.loads(text)
    return data if isinstance(data, list) else []


# --- Output ---

TZ_IL = ZoneInfo('Asia/Jerusalem')


def _now_il() -> str:
    return datetime.now(tz=TZ_IL).strftime('%Y-%m-%d %H:%M:%S %Z')


def _cat_info(cat: Any) -> tuple:
    """Return (cat_name, cat_emoji) for a category value."""
    return CATEGORIES.get(int(cat) if str(cat).isdigit() else -1,
                          ('Unknown', '❗'))


def pretty_print(alert: Dict[str, Any], lamas: Dict) -> None:
    """Print a single alert (used in simple mode without windowing)."""
    alert_id = alert.get('id', '')
    cat = alert.get('cat', '')
    title = alert.get('title', '')
    cities_raw = alert.get('data', [])
    desc = alert.get('desc', '')

    if isinstance(cities_raw, str):
        cities_raw = [cities_raw]

    cat_name, cat_emoji = _cat_info(cat)
    duration = extract_duration_minutes(desc)

    print(f'{cat_emoji} [{_now_il()}] ALERT id={alert_id} cat={cat} ({cat_name})')
    print(f'  Title: {title}')
    if cities_raw:
        enriched, regions, _ = _enrich_cities(cities_raw, lamas)
        print(f'  Cities:   {", ".join(enriched)}')
        if regions:
            print(f'  Regions:  {", ".join(sorted(regions))}')
    if desc:
        print(f'  Desc:     {desc}')
    if duration is not None:
        print(f'  Shelter:  {duration} min')
    print('-' * 60)


def flush_window(
    alert_id: str,
    cat: str,
    title: str,
    desc: str,
    cities: Set[str],
    lamas: Dict,
    csv_path: Optional[str] = None,
    state_path: Optional[str] = None,
) -> None:
    """Print and persist the accumulated alert window."""
    cat_name, cat_emoji = _cat_info(cat)
    duration = extract_duration_minutes(desc)
    enriched, regions, _ = _enrich_cities(list(cities), lamas)

    print(f'{cat_emoji} [{_now_il()}] ALERT id={alert_id} cat={cat} ({cat_name})')
    print(f'  Title:    {title}')
    if enriched:
        print(f'  Cities:   {", ".join(enriched)}')
    if regions:
        print(f'  Regions:  {", ".join(sorted(regions))}')
    if desc:
        print(f'  Desc:     {desc}')
    if duration is not None:
        print(f'  Shelter:  {duration} min')
    print(f'  Total:    {len(cities)} cities')
    print('-' * 60)

    # Persist
    row = {
        'timestamp': _now_il(),
        'alert_id': alert_id,
        'cat': cat,
        'cat_name': cat_name,
        'title': title,
        'cities': '; '.join(sorted(cities)),
        'regions': '; '.join(sorted(regions)),
        'duration_min': duration or '',
        'desc': desc,
    }
    if csv_path:
        _save_csv(csv_path, row)
    if state_path:
        _save_state(state_path, row)


def print_history(entries: List[Dict], lamas: Dict,
                  watch_list: Optional[List[str]] = None) -> None:
    if not entries:
        print('No alerts in last 24h.')
        return
    count = 0
    for e in entries:
        alert_date = e.get('alertDate', '')
        title = e.get('title', '')
        city_raw = e.get('data', '')
        cat = e.get('cat', e.get('category', ''))

        # Filter by watch list
        if watch_list:
            matched = _filter_cities([city_raw], watch_list, lamas)
            if not matched:
                continue

        cat_name, cat_emoji = _cat_info(cat)
        std = _standardize(city_raw)
        details = lamas.get(std, {})
        area = details.get('area', '')
        area_str = f' [{area}]' if area else ''
        print(f'{cat_emoji} {alert_date} | {cat_name} | {city_raw}{area_str} | {title}')
        count += 1
    if count == 0 and watch_list:
        print(f'No alerts matching {", ".join(watch_list)} in last 24h.')


# --- Persistence ---

CSV_FIELDS = ['timestamp', 'alert_id', 'cat', 'cat_name',
              'title', 'cities', 'regions', 'duration_min', 'desc']


def _save_csv(path: str, row: Dict) -> None:
    file_exists = Path(path).exists()
    with open(path, 'a', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)


def _save_state(path: str, state: Dict) -> None:
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def _load_state(path: str) -> Optional[str]:
    """Load last alert id from state file for dedup on restart."""
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        return str(data.get('alert_id', '')) or None
    except (FileNotFoundError, json.JSONDecodeError, KeyError):
        return None


# --- Main ---

def main() -> None:
    parser = argparse.ArgumentParser(
        description='Poll Pikud HaOref live alerts.'
    )
    parser.add_argument('--interval', type=float, default=2.0,
                        help='Polling interval in seconds (default: 2)')
    parser.add_argument('--timeout', type=float, default=10.0,
                        help='HTTP request timeout in seconds (default: 10)')
    parser.add_argument('--once', action='store_true',
                        help='Single check, then exit')
    parser.add_argument('--cat', type=str, default='',
                        help='Filter by alert category number')
    parser.add_argument('-v', '--verbose', action='store_true',
                        help='Print every poll attempt, not just alerts')
    parser.add_argument('--history', action='store_true',
                        help='Fetch last 24h of alerts and exit')
    parser.add_argument('--window', type=float, default=0,
                        help='Accumulation window in seconds (0=disabled, default: 0)')
    parser.add_argument('--csv', type=str, default='',
                        help='Path to CSV file for alert logging')
    parser.add_argument('--state', type=str, default='',
                        help='Path to JSON state file for crash recovery')
    parser.add_argument('--cities', type=str, nargs='+', default=[],
                        help='Only show alerts matching these city/region names (substring match)')
    args = parser.parse_args()

    # Load lamas geodata
    lamas_path = Path(__file__).parent / 'vendor/RedAlert/apps/red_alerts_israel/lamas_data.json'
    lamas: Dict[str, Any] = {}
    if lamas_path.exists():
        lamas = _load_lamas(str(lamas_path))
        if args.verbose:
            print(f'[{_now_il()}] loaded {len(lamas)} cities from lamas data')

    # History mode
    if args.history:
        try:
            entries = fetch_history(timeout_s=args.timeout)
        except requests.RequestException as e:
            print(f'Error fetching history: {e}')
            return
        print_history(entries, lamas, watch_list=args.cities or None)
        return

    # Load last alert id from state for dedup across restarts
    last_id: Optional[str] = None
    if args.state:
        last_id = _load_state(args.state)
        if last_id and args.verbose:
            print(f'[{_now_il()}] recovered last alert id={last_id} from state')

    # Windowed mode
    use_window = args.window > 0
    window_id: Optional[str] = None
    window_start: Optional[float] = None
    window_cat: str = ''
    window_title: str = ''
    window_desc: str = ''
    window_cities: Set[str] = set()

    def _flush():
        nonlocal window_id, window_start, window_cities
        if window_id and window_cities:
            flush_window(
                window_id, window_cat, window_title, window_desc,
                window_cities, lamas,
                csv_path=args.csv or None,
                state_path=args.state or None,
            )
        window_id = None
        window_start = None
        window_cities = set()

    try:
        while True:
            try:
                alert = fetch_alert(timeout_s=args.timeout)
            except requests.RequestException as e:
                print(f'[{_now_il()}] request error: {e}')
                alert = None

            if alert:
                alert_id = str(alert.get('id', ''))
                cat = str(alert.get('cat', ''))
                cities_raw = alert.get('data', [])
                if isinstance(cities_raw, str):
                    cities_raw = [cities_raw]

                # City/region filter
                if args.cities:
                    cities_raw = _filter_cities(cities_raw, args.cities, lamas)
                    if not cities_raw:
                        if args.verbose:
                            print(f'[{_now_il()}] alert id={alert_id} has no matching cities, skipping')
                        if args.once:
                            if use_window:
                                _flush()
                            return
                        time.sleep(args.interval)
                        continue

                # Category filter
                if args.cat and cat != args.cat:
                    if args.verbose:
                        print(f'[{_now_il()}] skipped alert id={alert_id} cat={cat} (filter: --cat {args.cat})')

                elif use_window:
                    now = time.monotonic()
                    if window_id is None or alert_id != window_id:
                        # New alert -- flush previous window, start new one
                        _flush()
                        window_id = alert_id
                        window_start = now
                        window_cat = cat
                        window_title = alert.get('title', '')
                        window_desc = alert.get('desc', '')
                        window_cities = set(cities_raw)
                        last_id = alert_id
                        if args.verbose:
                            print(f'[{_now_il()}] window opened id={alert_id} ({len(cities_raw)} cities)')
                    else:
                        # Same alert -- accumulate cities
                        new_cities = set(cities_raw) - window_cities
                        window_cities.update(cities_raw)
                        window_desc = alert.get('desc', window_desc)
                        if args.verbose and new_cities:
                            print(f'[{_now_il()}] window id={alert_id} +{len(new_cities)} cities (total: {len(window_cities)})')

                elif alert_id and alert_id != last_id:
                    last_id = alert_id
                    pretty_print(alert, lamas)
                    if args.csv or args.state:
                        cat_name, _ = _cat_info(cat)
                        duration = extract_duration_minutes(alert.get('desc', ''))
                        _, regions, _ = _enrich_cities(cities_raw, lamas)
                        row = {
                            'timestamp': _now_il(),
                            'alert_id': alert_id,
                            'cat': cat,
                            'cat_name': cat_name,
                            'title': alert.get('title', ''),
                            'cities': '; '.join(sorted(cities_raw)),
                            'regions': '; '.join(sorted(regions)),
                            'duration_min': duration or '',
                            'desc': alert.get('desc', ''),
                        }
                        if args.csv:
                            _save_csv(args.csv, row)
                        if args.state:
                            _save_state(args.state, row)

                elif args.verbose:
                    print(f'[{_now_il()}] duplicate alert id={alert_id}, skipping')

            else:
                # No active alert
                if use_window and window_id is not None:
                    elapsed = time.monotonic() - window_start
                    if elapsed >= args.window:
                        _flush()
                    elif args.verbose:
                        print(f'[{_now_il()}] no active alerts (window open, {elapsed:.0f}s/{args.window:.0f}s)')
                elif args.verbose:
                    print(f'[{_now_il()}] no active alerts')

            if args.once:
                if use_window:
                    _flush()
                return

            time.sleep(args.interval)
    except KeyboardInterrupt:
        if use_window:
            _flush()
        print()


if __name__ == '__main__':
    main()
