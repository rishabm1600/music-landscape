"""Genre and style tags from Discogs. Needs a free personal token (DISCOGS_TOKEN in .env).

Per artist: one release search for that artist, then count the genres and styles on the results. Discogs
allows 60 requests a minute with a token; the sleep below stays under that. parse_* is pure and tested offline.
"""
from __future__ import annotations

import sqlite3
import time
from collections import Counter

import requests

from ..config import CONFIG
from ..normalize import artist_key

API = "https://api.discogs.com"
MAX_TAGS = 12


def parse_release_search(payload: dict, name: str) -> Counter:
    """Genre and style counts from a release search for one artist. Releases by other artists are skipped."""
    want = artist_key(name)
    counts: Counter = Counter()
    for r in payload.get("results", []):
        # titles look like 'Artist - Album'; keep releases whose artist part matches ours
        head = (r.get("title") or "").split(" - ", 1)[0]
        if artist_key(head) != want:
            continue
        for g in r.get("genre", []) or []:
            counts[g.strip().lower()] += 1
        for s in r.get("style", []) or []:
            counts[s.strip().lower()] += 1
    return counts


def _get(path: str, params: dict) -> dict:
    headers = {"User-Agent": "music-landscape/0.1 (personal wrapped project)",
               "Authorization": f"Discogs token={CONFIG.discogs_token}"}
    for attempt in range(4):
        r = requests.get(f"{API}/{path}", params=params, headers=headers, timeout=30)
        if r.status_code == 429 and attempt < 3:
            time.sleep(10 * (attempt + 1))
            continue
        r.raise_for_status()
        time.sleep(1.1)
        return r.json()
    raise RuntimeError("Discogs kept rate-limiting; try again later.")


def enrich_tags(conn: sqlite3.Connection, artists: list[tuple[str, str]]) -> int:
    """artists: [(artist_key, display name)]. Stores the top genre/style counts as artist_tags."""
    if not CONFIG.discogs_token:
        raise SystemExit("discogs-tags needs DISCOGS_TOKEN set in .env (create one in your Discogs settings).")
    tagged = 0
    for key, name in artists:
        counts = parse_release_search(_get("database/search", {"artist": name, "type": "release", "per_page": 50}), name)
        top = counts.most_common(MAX_TAGS)
        if top:
            tagged += 1
            conn.executemany("INSERT OR REPLACE INTO artist_tags VALUES (?,?,?)", [(key, t, n) for t, n in top])
        conn.commit()
    return tagged
