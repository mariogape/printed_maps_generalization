#!/usr/bin/env python3
"""
Query Google Places (Nearby Search, v1) for a single place type around a point or across a bbox grid.
Defaults to a Lucerne bbox grid of churches; configure via CLI flags.

Examples:
  python google_places_api.py --lat 47.0505 --lng 8.30635 --type church --radius-m 15000
  python google_places_api.py --type restaurant --max-results 10 --rank DISTANCE --pages 3
  python google_places_api.py --bbox "7.82,46.72,8.80,47.38" --radius-m 1200 --pages 3 --grid-step-m 1800 --type church --top-n 20

API key priority: --api-key flag, env GOOGLE_PLACES_API_KEY, then secrets.json (google_places_api_key).
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests

ENDPOINT = "https://places.googleapis.com/v1/places:searchNearby"
DEFAULT_LAT = 47.0505  # Lucerne city centre (approx)
DEFAULT_LNG = 8.30635
DEFAULT_RADIUS_METERS = 1200.0
DEFAULT_PLACE_TYPE = "church"
DEFAULT_MAX_RESULTS = 20  # API requires 1–20
DEFAULT_RANK = "POPULARITY"  # or "DISTANCE"
DEFAULT_PAGES = 3
DEFAULT_TOP_N = 0  # 0 = keep all
BBOX_DEFAULT = (7.82, 46.72, 8.80, 47.38)  # matches other scripts (Lucerne area)
GRID_STEP_MULTIPLIER = 1.4  # grid spacing as a multiple of radius (rough coverage)
REQUEST_DELAY_SECONDS = 0.0  # between grid requests
MAX_PAGE_TOKEN_RETRIES = 5
TOKEN_WAIT_SECONDS = 2.0
FIELD_MASK = (
    "places.id,"
    "places.displayName,"
    "places.location,"
    "places.rating,"
    "places.userRatingCount,"
    "places.formattedAddress"
)

OUTPUT_DIR = Path(__file__).resolve().parent / "output"
SECRETS_FILE = Path(__file__).resolve().parent / "secrets.json"
RUN_TIMESTAMP = datetime.now().strftime("%Y%m%d_%H%M%S")


def load_secret(name: str) -> Optional[str]:
    if not SECRETS_FILE.exists():
        return None
    try:
        with open(SECRETS_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        value = data.get(name)
        if isinstance(value, str):
            return value.strip()
    except json.JSONDecodeError:
        print(f"Warning: could not parse {SECRETS_FILE}", file=sys.stderr)
    return None


def resolve_api_key(cli_key: Optional[str]) -> str:
    if cli_key:
        return cli_key.strip()
    env_key = os.getenv("GOOGLE_PLACES_API_KEY")
    if env_key:
        return env_key.strip()
    secret_key = load_secret("google_places_api_key")
    if secret_key:
        return secret_key
    raise ValueError(
        "Google Places API key required. "
        "Pass --api-key, set GOOGLE_PLACES_API_KEY, or add google_places_api_key to secrets.json."
    )


def parse_bbox(raw: str) -> Tuple[float, float, float, float]:
    parts = raw.split(",")
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("bbox must be min_lon,min_lat,max_lon,max_lat")
    try:
        min_lon, min_lat, max_lon, max_lat = [float(x) for x in parts]
    except ValueError as exc:
        raise argparse.ArgumentTypeError("bbox must be numeric") from exc
    if not (-180 <= min_lon <= 180 and -180 <= max_lon <= 180):
        raise argparse.ArgumentTypeError("longitude must be between -180 and 180")
    if not (-90 <= min_lat <= 90 and -90 <= max_lat <= 90):
        raise argparse.ArgumentTypeError("latitude must be between -90 and 90")
    if min_lon >= max_lon or min_lat >= max_lat:
        raise argparse.ArgumentTypeError("bbox must be ordered as min_lon,min_lat,max_lon,max_lat")
    return min_lon, min_lat, max_lon, max_lat


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch places near a point or across a bbox grid using Google Places Nearby Search (v1).")
    parser.add_argument("--api-key", help="Places API key; otherwise uses env GOOGLE_PLACES_API_KEY or secrets.json")
    parser.add_argument("--lat", type=float, default=DEFAULT_LAT, help="Center latitude (default: Lucerne centre)")
    parser.add_argument("--lng", type=float, default=DEFAULT_LNG, help="Center longitude (default: Lucerne centre)")
    parser.add_argument("--radius-m", type=float, default=DEFAULT_RADIUS_METERS, help="Search radius in meters (<= 50000)")
    parser.add_argument("--type", dest="place_type", default=DEFAULT_PLACE_TYPE, help="Place type for includedTypes")
    parser.add_argument("--max-results", type=int, default=DEFAULT_MAX_RESULTS, help="1-20; API enforces this range (per page)")
    parser.add_argument(
        "--pages",
        type=int,
        default=DEFAULT_PAGES,
        help="Number of pages to fetch per grid point (20 results per page max)",
    )
    parser.add_argument(
        "--rank",
        dest="rank_preference",
        choices=["POPULARITY", "DISTANCE"],
        default=DEFAULT_RANK,
        help="Rank by popularity (default) or distance",
    )
    parser.add_argument(
        "--bbox",
        type=parse_bbox,
        default=BBOX_DEFAULT,
        help=f"BBox as min_lon,min_lat,max_lon,max_lat; enables grid search over a grid of circle queries. Default: {BBOX_DEFAULT}",
    )
    parser.add_argument(
        "--no-bbox",
        action="store_true",
        help="Disable grid mode and use a single point (lat/lng).",
    )
    parser.add_argument(
        "--grid-step-m",
        type=float,
        help="Grid spacing in meters (default: radius * 1.4). Only used when --bbox is set.",
    )
    parser.add_argument(
        "--top-n",
        type=int,
        default=DEFAULT_TOP_N,
        help="If >0, keep only the top N unique places by user_rating_count then rating (after dedupe).",
    )
    parser.add_argument(
        "--sleep-s",
        type=float,
        default=REQUEST_DELAY_SECONDS,
        help="Delay between grid requests (seconds).",
    )
    parser.add_argument(
        "--output",
        help="CSV output path (default: output/google_places_<type>_<timestamp>.csv or _bbox_ when using --bbox)",
    )
    args = parser.parse_args(argv)

    if not 1 <= args.max_results <= 20:
        parser.error("--max-results must be between 1 and 20")
    if args.radius_m <= 0 or args.radius_m > 50000:
        parser.error("--radius-m must be > 0 and <= 50000")
    if args.pages < 1:
        parser.error("--pages must be >= 1")
    if args.grid_step_m is not None and args.grid_step_m <= 0:
        parser.error("--grid-step-m must be > 0")
    if args.top_n < 0:
        parser.error("--top-n must be >= 0")
    if args.sleep_s < 0:
        parser.error("--sleep-s must be >= 0")
    return args


def build_headers(api_key: str) -> Dict[str, str]:
    return {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": FIELD_MASK,
    }


def meters_to_lat_deg(distance_m: float) -> float:
    return distance_m / 111_320.0


def meters_to_lon_deg(distance_m: float, at_lat: float) -> float:
    # Avoid divide-by-zero near the poles.
    denom = 111_320.0 * max(0.01, math.cos(math.radians(at_lat)))
    return distance_m / denom


def generate_grid(bbox: Tuple[float, float, float, float], step_m: float) -> List[Tuple[float, float]]:
    min_lon, min_lat, max_lon, max_lat = bbox
    lat_step = meters_to_lat_deg(step_m)
    center_lat = (min_lat + max_lat) / 2
    lon_step = meters_to_lon_deg(step_m, center_lat)
    points: List[Tuple[float, float]] = []
    lat = min_lat
    while lat <= max_lat + 1e-9:
        lon = min_lon
        while lon <= max_lon + 1e-9:
            points.append((lon, lat))
            lon += lon_step
        lat += lat_step
    return points


def build_body(
    lat: float,
    lng: float,
    radius_m: float,
    place_type: str,
    max_results: int,
    rank_preference: str,
) -> Dict[str, object]:
    return {
        "includedTypes": [place_type],
        "maxResultCount": max_results,
        "locationRestriction": {
            "circle": {
                "center": {
                    "latitude": lat,
                    "longitude": lng,
                },
                "radius": radius_m,
            }
        },
        "rankPreference": rank_preference,
    }


def fetch_places(
    api_key: str,
    lat: float,
    lng: float,
    radius_m: float,
    place_type: str,
    max_results: int,
    rank_preference: str,
    max_pages: int,
) -> List[Dict[str, object]]:
    headers = build_headers(api_key)
    body = build_body(lat, lng, radius_m, place_type, max_results, rank_preference)

    results: List[Dict[str, object]] = []
    page = 1
    next_token: Optional[str] = None

    while True:
        if next_token:
            payload = {"pageToken": next_token}
        else:
            payload = body

        print(f"Requesting page {page} from Google Places Nearby Search (v1)...")
        attempt = 1
        while True:
            response = requests.post(ENDPOINT, headers=headers, json=payload, timeout=30)
            try:
                response.raise_for_status()
                break
            except requests.HTTPError as exc:
                text_lower = response.text.lower() if response is not None else ""
                token_not_ready = next_token and (
                    "not ready" in text_lower or "not yet ready" in text_lower or "not activated" in text_lower
                )
                if token_not_ready and attempt < MAX_PAGE_TOKEN_RETRIES:
                    wait = min(TOKEN_WAIT_SECONDS * attempt, 5.0)
                    print(
                        f"Next page token not ready yet (attempt {attempt}/{MAX_PAGE_TOKEN_RETRIES}); "
                        f"waiting {wait:.1f}s...",
                        flush=True,
                    )
                    time.sleep(wait)
                    attempt += 1
                    continue
                print("HTTP error from Places API:", file=sys.stderr)
                print(exc, file=sys.stderr)
                print("Response text:", file=sys.stderr)
                print(response.text, file=sys.stderr)
                raise

        data = response.json()
        places = data.get("places", [])

        for place in places:
            display_name = place.get("displayName", {}) or {}
            location = place.get("location", {}) or {}
            results.append(
                {
                    "place_id": place.get("id"),
                    "name": display_name.get("text"),
                    "lat": location.get("latitude"),
                    "lng": location.get("longitude"),
                    "rating": place.get("rating"),
                    "user_rating_count": place.get("userRatingCount"),
                    "address": place.get("formattedAddress"),
                }
            )

        next_token = data.get("nextPageToken")
        if not next_token or page >= max_pages:
            break

        page += 1
        # Small pause to give the token time to become ready, per API guidance.
        time.sleep(TOKEN_WAIT_SECONDS)

    return results


def dedupe_places(rows: List[Dict[str, object]]) -> List[Dict[str, object]]:
    deduped: Dict[str, Dict[str, object]] = {}
    for row in rows:
        place_id = row.get("place_id")
        lat = row.get("lat")
        lng = row.get("lng")
        name = row.get("name") or ""
        if place_id:
            key = f"id:{place_id}"
        else:
            key = f"name:{name.lower()}:{round(lat or 0, 5)}:{round(lng or 0, 5)}"

        if key in deduped:
            existing = deduped[key]
            # Keep the record with more ratings; tie-breaker on higher rating.
            existing_count = existing.get("user_rating_count") or -1
            new_count = row.get("user_rating_count") or -1
            existing_rating = existing.get("rating") or -1
            new_rating = row.get("rating") or -1
            if (new_count, new_rating) > (existing_count, existing_rating):
                deduped[key] = row
        else:
            deduped[key] = row
    return list(deduped.values())


def sort_by_popularity(rows: List[Dict[str, object]]) -> List[Dict[str, object]]:
    return sorted(
        rows,
        key=lambda r: (
            -(r.get("user_rating_count") or 0),
            -(r.get("rating") or 0),
            (r.get("name") or "").lower(),
        ),
    )


def save_to_csv(rows: List[Dict[str, object]], path: Path) -> None:
    fieldnames = ["place_id", "name", "lat", "lng", "rating", "user_rating_count", "address"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def default_output_path(place_type: str, mode: str = "point") -> Path:
    safe_type = place_type.replace(" ", "_").replace("/", "_")
    return OUTPUT_DIR / f"google_places_{safe_type}_{mode}_{RUN_TIMESTAMP}.csv"


def fmt_coord(value: object) -> str:
    return f"{value:.6f}" if isinstance(value, (int, float)) else "?"


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    try:
        api_key = resolve_api_key(args.api_key)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1

    using_bbox = not args.no_bbox and args.bbox is not None
    mode = "bbox" if using_bbox else "point"
    output_path = Path(args.output) if args.output else default_output_path(args.place_type, mode=mode)

    all_places: List[Dict[str, object]] = []
    grid_points_count = 1

    if using_bbox:
        bbox = args.bbox
        grid_step_m = args.grid_step_m or args.radius_m * GRID_STEP_MULTIPLIER
        grid = generate_grid(bbox, grid_step_m)
        print(
            f"Grid search over bbox {bbox} with step {grid_step_m:.0f} m: {len(grid)} points",
            flush=True,
        )
        grid_points_count = len(grid)
        for idx, (lon, lat) in enumerate(grid, start=1):
            print(f"[{idx}/{len(grid)}] Origin {lat:.5f},{lon:.5f}")
            batch = fetch_places(
                api_key,
                lat,
                lon,
                args.radius_m,
                args.place_type,
                args.max_results,
                args.rank_preference,
                args.pages,
            )
            all_places.extend(batch)
            if args.sleep_s > 0 and idx < len(grid):
                time.sleep(args.sleep_s)
    else:
        all_places = fetch_places(
            api_key,
            args.lat,
            args.lng,
            args.radius_m,
            args.place_type,
            args.max_results,
            args.rank_preference,
            args.pages,
        )

    max_requested = args.max_results * args.pages * grid_points_count
    deduped = dedupe_places(all_places)
    sorted_places = sort_by_popularity(deduped)
    if args.top_n:
        sorted_places = sorted_places[: args.top_n]

    print(
        f"Fetched {len(all_places)} places across calls (max theoretical {max_requested}); "
        f"{len(deduped)} unique after dedupe; writing {len(sorted_places)} rows."
    )
    for p in sorted_places[:30]:
        name = p.get("name") or "<unknown>"
        lat = p.get("lat")
        lng = p.get("lng")
        rating = p.get("rating")
        n_ratings = p.get("user_rating_count")
        print(
            f"- {name} | {fmt_coord(lat)},{fmt_coord(lng)} | "
            f"rating={rating} | n_ratings={n_ratings}"
        )
    if len(sorted_places) > 30:
        print(f"... (showing first 30 of {len(sorted_places)})")

    save_to_csv(sorted_places, output_path)
    print(f"\nSaved results to {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
