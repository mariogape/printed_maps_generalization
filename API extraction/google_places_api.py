import requests
import csv

# ==========================================
# CONFIGURATION
# ==========================================

# 🔑 Your API key – replace this with your real key.
# (Don’t commit it to GitHub or share it publicly.)
API_KEY = "AIzaSyDbXSKig1u7efvFivL3dFFdND1MwQ7vjzc"

# Lucerne city centre coordinates (approx)
# Source: public coordinate listings for Luzern (47.0505, 8.30635)
CENTER_LAT = 47.0505
CENTER_LNG = 8.30635

# Radius in meters (15 km, must be <= 50000 according to the docs)
RADIUS_METERS = 15000.0

# Max results for Nearby Search (New) must be between 1 and 20
MAX_RESULTS = 20

# Output CSV file
OUTPUT_CSV = "lucerne_churches_google.csv"

# Places API Nearby Search (New) endpoint
ENDPOINT = "https://places.googleapis.com/v1/places:searchNearby"


def fetch_churches():
    """
    Call Places API Nearby Search (New) to get churches around Lucerne.
    Returns a list of dicts with name, lat, lng, rating, user_rating_count.
    """

    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": API_KEY,
        # Field mask: which fields we want back in the response
        # No spaces allowed in this header value.
        "X-Goog-FieldMask": (
            "places.displayName,"
            "places.location,"
            "places.rating,"
            "places.userRatingCount"
        ),
    }

    body = {
        "includedTypes": ["church"],   # Google place type
        "maxResultCount": MAX_RESULTS,
        "locationRestriction": {
            "circle": {
                "center": {
                    "latitude": CENTER_LAT,
                    "longitude": CENTER_LNG,
                },
                "radius": RADIUS_METERS,
            }
        },
        # Optional: rank by popularity (default) or distance
        "rankPreference": "POPULARITY",
    }

    print("Sending request to Google Places Nearby Search (New)...")
    response = requests.post(ENDPOINT, headers=headers, json=body)

    # Raise an exception if HTTP status is not 2xx
    try:
        response.raise_for_status()
    except requests.HTTPError as e:
        print("HTTP error from Places API:")
        print(e)
        print("Response text:")
        print(response.text)
        raise

    data = response.json()
    places = data.get("places", [])

    results = []
    for p in places:
        display_name = p.get("displayName", {})
        name = display_name.get("text")

        location = p.get("location", {})
        lat = location.get("latitude")
        lng = location.get("longitude")

        rating = p.get("rating")
        user_rating_count = p.get("userRatingCount")

        results.append(
            {
                "name": name,
                "lat": lat,
                "lng": lng,
                "rating": rating,
                "user_rating_count": user_rating_count,
            }
        )

    return results


def save_to_csv(rows, path):
    """
    Save list of dicts to a CSV file.
    """
    fieldnames = ["name", "lat", "lng", "rating", "user_rating_count"]

    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def main():
    # Sanity check: warn if API key still placeholder
    if API_KEY == "YOUR_API_KEY_HERE":
        print("⚠️  Please set your API key in the API_KEY variable before running.")
        return

    churches = fetch_churches()

    print(f"Found {len(churches)} churches (max {MAX_RESULTS}).")
    for c in churches:
        print(
            f"- {c['name']} | "
            f"{c['lat']:.6f}, {c['lng']:.6f} | "
            f"rating={c['rating']} | "
            f"n_ratings={c['user_rating_count']}"
        )

    save_to_csv(churches, OUTPUT_CSV)
    print(f"\nSaved results to {OUTPUT_CSV}")


if __name__ == "__main__":
    main()
