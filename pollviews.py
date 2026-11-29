"""Fetch current view counts for all Google My Maps listed in maps.json and log to views.csv."""
import csv
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

BASE_DIR = Path(__file__).resolve().parent
MAPS_FILE = BASE_DIR / "maps.json"
CSV_FILE = BASE_DIR / "views.csv"


def get_view_count(page, map_id):
    label = re.search(r"""\bid=["']view-count["'][^>]*>\s*([\d,]+)\s+views?\b""", page)
    if label:
        return int(label[1].replace(",", ""))

    start = re.search(r"\bvar\s+_pageData\s*=\s*", page)
    if start:
        encoded, _ = json.JSONDecoder().raw_decode(page, start.end())
        data = json.loads(encoded) if isinstance(encoded, str) else encoded
        kml_prefix = f"https://www.google.com/maps/d/kml?mid={map_id}"

        def find_count(node):
            if isinstance(node, list):
                for index, item in enumerate(node):
                    if isinstance(item, str) and item.split("&")[0] == kml_prefix:
                        if index + 1 < len(node) and type(node[index + 1]) is int:
                            return node[index + 1]
                    count = find_count(item)
                    if count is not None:
                        return count
            return None

        count = find_count(data)
        if count is not None:
            return count

    raise ValueError("Google returned a page without a recognizable map view count.")


def fetch_views(map_id):
    url = f"https://www.google.com/maps/d/viewer?mid={map_id}&hl=en"
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"})
    with urlopen(request, timeout=30) as response:
        return get_view_count(response.read().decode("utf-8"), map_id)


def main():
    with open(MAPS_FILE, "r", encoding="utf-8") as f:
        maps = json.load(f)

    if not maps:
        sys.exit("maps.json contains no maps to track.")

    write_header = not CSV_FILE.exists() or CSV_FILE.stat().st_size == 0
    success_count = 0

    with open(CSV_FILE, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if write_header:
            writer.writerow(["timestamp", "map_id", "views"])

        for index, entry in enumerate(maps):
            if index > 0:
                time.sleep(2)  # Pause briefly between requests

            map_id = entry["id"].strip()
            name = entry.get("name", map_id)
            timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

            try:
                count = fetch_views(map_id)
                writer.writerow([timestamp, map_id, count])
                print(f"[{timestamp}] {name} ({map_id}): {count:,} views")
                success_count += 1
            except (OSError, ValueError) as error:
                print(f"ERROR reading {name} ({map_id}): {error}", file=sys.stderr)

    if success_count == 0:
        sys.exit("Could not read view counts for any map.")


if __name__ == "__main__":
    main()
