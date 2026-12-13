import csv
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from http.client import HTTPException
from urllib.request import Request, urlopen

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MAPS_FILE = os.path.join(BASE_DIR, "maps.json")
CSV_FILE = os.path.join(BASE_DIR, "views.csv")


# handles either a raw map id or someone pasting a full google maps url by mistake
def clean_map_id(raw):
    s = str(raw).strip()
    m = re.search(r"[?&]mid=([^&#]+)", s)
    if m:
        return m.group(1).strip()
    return re.split(r"[&#]", s)[0].strip()


# kept corey's original parsing logic here, just swapped MAP_ID to a parameter
def get_view_count(page, map_id):
    label = re.search(r"""\bid=["']view-count["'][^>]*>\s*([\d,]+)\s+views?\b""", page)
    if label:
        return int(label[1].replace(",", ""))

    # Before JavaScript renders the label, the same count appears immediately
    # after this map's KML download URL in Google's embedded map metadata.
    start = re.search(r"\bvar\s+_pageData\s*=\s*", page)
    if start:
        encoded, _ = json.JSONDecoder().raw_decode(page, start.end())
        data = json.loads(encoded) if isinstance(encoded, str) else encoded

        def find_count(node):
            if isinstance(node, list):
                for index, item in enumerate(node):
                    if isinstance(item, str) and item.split("&")[0] == f"https://www.google.com/maps/d/kml?mid={map_id}":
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


def fetch_map(map_id):
    url = f"https://www.google.com/maps/d/viewer?mid={map_id}&hl=en"
    req = Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"})
    with urlopen(req, timeout=30) as resp:
        html = resp.read().decode("utf-8", errors="replace")
    return get_view_count(html, map_id)


def load_last_counts():
    # grab the latest valid count per map so we can reject bogus 0s or drops
    last = {}
    if not os.path.exists(CSV_FILE):
        return last

    with open(CSV_FILE, "r", newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        next(reader, None)  # skip header
        for row in reader:
            if len(row) < 3:
                continue
            mid = clean_map_id(row[1])
            try:
                val = int(row[2].strip())
            except ValueError:
                continue
            if val > 0 and val >= last.get(mid, 0) * 0.95:
                last[mid] = val
    return last


def ensure_trailing_newline(path):
    # github's web editor sometimes drops the last newline when editing csv manually
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return
    with open(path, "rb+") as f:
        f.seek(-1, os.SEEK_END)
        if f.read(1) != b"\n":
            f.seek(0, os.SEEK_END)
            f.write(b"\n")


def fetch_verified(map_id, prev_count, retries=3):
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            count = fetch_map(map_id)
            # google occasionally returns 0 in _pageData when its counter hiccups
            if count <= 0:
                raise ValueError(f"got invalid count ({count})")
            if prev_count and count < prev_count * 0.95:
                raise ValueError(f"suspicious drop ({count} vs previous {prev_count})")
            return count
        except (OSError, ValueError, HTTPException) as err:
            last_err = err
            if attempt < retries:
                wait = 5 * attempt
                print(f"attempt {attempt} failed for {map_id} ({err}), retrying in {wait}s...", file=sys.stderr)
                time.sleep(wait)
    raise last_err


def run():
    with open(MAPS_FILE, "r", encoding="utf-8") as f:
        maps = json.load(f)

    if not maps:
        sys.exit("maps.json is empty")

    last_counts = load_last_counts()
    needs_header = (not os.path.exists(CSV_FILE)) or os.path.getsize(CSV_FILE) == 0
    if not needs_header:
        ensure_trailing_newline(CSV_FILE)

    seen = set()
    ok = 0

    with open(CSV_FILE, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if needs_header:
            writer.writerow(["timestamp", "map_id", "views"])

        for m in maps:
            map_id = clean_map_id(m.get("id", ""))
            if not map_id or map_id in seen:
                continue

            # small pause so we dont hit google too fast once more maps get added
            if seen:
                time.sleep(2)
            seen.add(map_id)

            name = m.get("name", map_id)
            ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

            try:
                count = fetch_verified(map_id, last_counts.get(map_id))
                writer.writerow([ts, map_id, count])
                print(f"{ts} | {name}: {count} views")
                ok += 1
            except (OSError, ValueError, HTTPException) as err:
                # keep going if one map fails so we still get the rest
                print(f"failed on {name} ({map_id}): {err}", file=sys.stderr)

    if ok == 0:
        sys.exit("all maps failed, nothing written")


if __name__ == "__main__":
    run()
