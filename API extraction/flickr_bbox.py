#!/usr/bin/env python3
"""
Fetch Flickr photos and optional place details within a bounding box.

Usage:
  python flickr_bbox.py --bbox "-122.45,37.70,-122.35,37.80" --pages 2 --per-page 200 --output flickr.json
Environment:
  FLICKR_API_KEY must be set.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Tuple

import requests

FLICKR_ENDPOINT = "https://api.flickr.com/services/rest/"
OUTPUT_DIR = Path(__file__).resolve().parent / "output"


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


def choose_url(photo: Dict[str, str]) -> str | None:
    for key in ("url_o", "url_l", "url_c", "url_m", "url_s"):
        url = photo.get(key)
        if url:
            return url
    return None


def normalize_photo(photo: Dict[str, str]) -> Dict[str, object]:
    tags = photo.get("tags", "")
    tag_list = tags.split() if tags else []
    lat = float(photo["latitude"]) if photo.get("latitude") else None
    lon = float(photo["longitude"]) if photo.get("longitude") else None
    return {
        "id": photo.get("id"),
        "title": photo.get("title"),
        "owner": photo.get("owner"),
        "ownername": photo.get("ownername"),
        "datetaken": photo.get("datetaken"),
        "tags": tag_list,
        "latitude": lat,
        "longitude": lon,
        "place_id": photo.get("place_id"),
        "woeid": photo.get("woeid"),
        "accuracy": photo.get("accuracy"),
        "license": photo.get("license"),
        "page_url": f"https://www.flickr.com/photos/{photo.get('owner')}/{photo.get('id')}",
        "image_url": choose_url(photo),
    }


def fetch_places(api_key: str, place_ids: Iterable[str]) -> Dict[str, Dict[str, object]]:
    """Fetch place metadata for the provided place_ids."""
    info: Dict[str, Dict[str, object]] = {}
    for place_id in place_ids:
        params = {
            "method": "flickr.places.getInfo",
            "api_key": api_key,
            "place_id": place_id,
            "format": "json",
            "nojsoncallback": 1,
        }
        resp = requests.get(FLICKR_ENDPOINT, params=params, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        if data.get("stat") != "ok" or "place" not in data:
            continue
        place = data["place"]
        lat = float(place["latitude"]) if place.get("latitude") else None
        lon = float(place["longitude"]) if place.get("longitude") else None
        info[place_id] = {
            "place_id": place.get("place_id"),
            "woeid": place.get("woeid"),
            "name": place.get("name"),
            "timezone": place.get("timezone"),
            "latitude": lat,
            "longitude": lon,
            "place_url": place.get("place_url"),
        }
    return info


def fetch_photos(
    api_key: str,
    bbox: Tuple[float, float, float, float],
    tags: List[str],
    max_pages: int,
    per_page: int,
    place_details: bool,
) -> Dict[str, object]:
    min_lon, min_lat, max_lon, max_lat = bbox
    photos: List[Dict[str, object]] = []
    extras = (
        "geo,date_taken,owner_name,place_url,place_id,url_o,url_l,url_c,url_m,url_s,"
        "tags,license,accuracy"
    )
    base_params = {
        "method": "flickr.photos.search",
        "api_key": api_key,
        "bbox": f"{min_lon},{min_lat},{max_lon},{max_lat}",
        "has_geo": 1,
        "format": "json",
        "nojsoncallback": 1,
        "extras": extras,
        "content_type": 1,
        "per_page": per_page,
        "tag_mode": "all",
    }
    if tags:
        base_params["tags"] = ",".join(tags)

    for page in range(1, max_pages + 1):
        params = dict(base_params, page=page)
        resp = requests.get(FLICKR_ENDPOINT, params=params, timeout=30)
        resp.raise_for_status()
        payload = resp.json()
        if payload.get("stat") != "ok":
            message = payload.get("message", "Flickr API error")
            raise RuntimeError(message)
        page_info = payload.get("photos", {})
        batch = page_info.get("photo", [])
        for photo in batch:
            photos.append(normalize_photo(photo))
        if page >= page_info.get("pages", 0) or not batch:
            break

    places: Dict[str, Dict[str, object]] = {}
    if place_details:
        place_ids = {p["place_id"] for p in photos if p.get("place_id")}
        if place_ids:
            places = fetch_places(api_key, place_ids)

    return {"bbox": bbox, "count": len(photos), "photos": photos, "places": places}


def to_geojson(photos: List[Dict[str, object]], bbox: Tuple[float, float, float, float]) -> Dict[str, object]:
    features = []
    for p in photos:
        lat = p.get("latitude")
        lon = p.get("longitude")
        if lat is None or lon is None:
            continue
        props = {k: v for k, v in p.items() if k not in ("latitude", "longitude")}
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [lon, lat]},
                "properties": props,
            }
        )
    return {
        "type": "FeatureCollection",
        "bbox": bbox,
        "features": features,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Pull Flickr photos within a bounding box.")
    parser.add_argument("--bbox", required=True, type=parse_bbox, help="min_lon,min_lat,max_lon,max_lat")
    parser.add_argument(
        "--tags",
        default="",
        help="Comma-separated tags to filter photos. If omitted, no tag filter is applied.",
    )
    parser.add_argument("--pages", type=int, default=1, help="Maximum pages to fetch (default: 1).")
    parser.add_argument(
        "--per-page",
        type=int,
        default=250,
        help="Photos per page (1-500, default: 250).",
    )
    parser.add_argument(
        "--place-details",
        action="store_true",
        help="Resolve Flickr place metadata for unique place_ids.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=OUTPUT_DIR / "flickr.json",
        help="Path to write JSON output (default: output/flickr.json).",
    )
    parser.add_argument(
        "--geojson",
        type=Path,
        default=OUTPUT_DIR / "flickr.geojson",
        help="Path to write GeoJSON point layer (default: output/flickr.geojson).",
    )

    args = parser.parse_args()
    api_key = os.getenv("FLICKR_API_KEY")
    if not api_key:
        sys.exit("FLICKR_API_KEY environment variable is required.")
    if args.per_page < 1 or args.per_page > 500:
        sys.exit("per-page must be between 1 and 500")
    tag_list = [t.strip() for t in args.tags.split(",") if t.strip()]

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.geojson:
        args.geojson.parent.mkdir(parents=True, exist_ok=True)

    result = fetch_photos(
        api_key=api_key,
        bbox=args.bbox,
        tags=tag_list,
        max_pages=args.pages,
        per_page=args.per_page,
        place_details=args.place_details,
    )

    if args.geojson:
        geojson = to_geojson(result["photos"], bbox=args.bbox)
        with open(args.geojson, "w", encoding="utf-8") as fh:
            json.dump(geojson, fh, indent=2)
        print(f"Wrote {len(geojson['features'])} features to {args.geojson}")

    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=2)
        print(f"Wrote {len(result['photos'])} photos to {args.output}")


if __name__ == "__main__":
    main()
