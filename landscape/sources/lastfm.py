"""Last.fm: full scrobble history (Spotify + local files + anything else that scrobbles).

Needs a free API key: https://www.last.fm/api/account/create
Sync is incremental: after the first run it only fetches scrobbles newer than the last one stored.
"""
from __future__ import annotations

import sqlite3
import time
from typing import Iterable, Iterator

import requests

from ..db import get_state, set_state
from ..normalize import artist_key, track_key

API = "https://ws.audioscrobbler.com/2.0/"
PAGE_SIZE = 200


def _call(api_key: str, method: str, **params) -> dict:
    params.update(method=method, api_key=api_key, format="json")
    for attempt in range(5):
        resp = requests.get(API, params=params, timeout=30)
        if resp.status_code in (429, 500, 502, 503, 504):
            time.sleep(2 ** attempt)
            continue
        resp.raise_for_status()
        data = resp.json()
        if "error" in data:
            if data["error"] in (8, 16, 29):  # transient / rate limit
                time.sleep(2 ** attempt)
                continue
            raise RuntimeError(f"Last.fm error {data['error']}: {data.get('message')}")
        return data
    raise RuntimeError(f"Last.fm {method} kept failing after retries")


def parse_recent_tracks(payload: dict) -> list[dict]:
    """recenttracks JSON page -> normalized play dicts. Skips the 'now playing' entry."""
    raw = payload.get("recenttracks", {}).get("track", [])
    if isinstance(raw, dict):
        raw = [raw]
    plays = []
    for t in raw:
        if t.get("@attr", {}).get("nowplaying") == "true" or "date" not in t:
            continue
        artist = t["artist"].get("#text") or t["artist"].get("name", "")
        name = t.get("name", "")
        plays.append({
            "origin": "lastfm",
            "ts": int(t["date"]["uts"]),
            "artist": artist,
            "track": name,
            "album": (t.get("album") or {}).get("#text") or None,
            "artist_key": artist_key(artist),
            "track_key": track_key(name),
            "ms_played": None,
        })
    return plays


def iter_scrobbles(api_key: str, user: str, since_ts: int = 0) -> Iterator[list[dict]]:
    page, total_pages = 1, 1
    while page <= total_pages:
        data = _call(api_key, "user.getrecenttracks", user=user, limit=PAGE_SIZE,
                     page=page, **({"from": since_ts + 1} if since_ts else {}))
        total_pages = int(data["recenttracks"]["@attr"]["totalPages"] or 0)
        yield parse_recent_tracks(data)
        print(f"  last.fm page {page}/{total_pages}", flush=True)
        page += 1
        time.sleep(0.25)


def insert_plays(conn: sqlite3.Connection, plays: Iterable[dict]) -> int:
    cur = conn.executemany(
        """INSERT OR IGNORE INTO plays(origin, ts, artist, track, album, artist_key, track_key, ms_played)
           VALUES (:origin, :ts, :artist, :track, :album, :artist_key, :track_key, :ms_played)""",
        list(plays),
    )
    return cur.rowcount


def sync(conn: sqlite3.Connection, api_key: str, user: str) -> int:
    if not api_key:
        raise SystemExit("Set LASTFM_API_KEY in .env (free key: https://www.last.fm/api/account/create)")
    since = int(get_state(conn, "lastfm_last_ts", "0"))
    added = 0
    for batch in iter_scrobbles(api_key, user, since):
        added += insert_plays(conn, batch)
        conn.commit()
    newest = conn.execute("SELECT MAX(ts) FROM plays WHERE origin='lastfm'").fetchone()[0]
    if newest:
        set_state(conn, "lastfm_last_ts", str(newest))
    conn.commit()
    return added


# ---- genre tags -------------------------------------------------------------

def parse_top_tags(payload: dict, min_weight: int = 10, limit: int = 6) -> list[tuple[str, int]]:
    tags = payload.get("toptags", {}).get("tag", [])
    if isinstance(tags, dict):
        tags = [tags]
    out = []
    for t in tags:
        name = t.get("name", "").strip().lower()
        weight = int(t.get("count", 0))
        if name and weight >= min_weight and name not in {"seen live", "favorites", "favourite"}:
            out.append((name, weight))
    return out[:limit]


def enrich_tags(conn: sqlite3.Connection, api_key: str, top_n: int = 300) -> int:
    """Fetch genre tags for your top N artists that don't have them yet."""
    rows = conn.execute(
        """SELECT artist_key, MIN(artist) AS artist, COUNT(*) AS n FROM plays
           WHERE artist_key NOT IN (SELECT artist_key FROM tagged_artists)
           GROUP BY artist_key ORDER BY n DESC LIMIT ?""", (top_n,)).fetchall()
    for i, r in enumerate(rows, 1):
        try:
            tags = parse_top_tags(_call(api_key, "artist.gettoptags", artist=r["artist"], autocorrect=1))
        except RuntimeError:
            tags = []
        conn.executemany("INSERT OR REPLACE INTO artist_tags VALUES (?,?,?)",
                         [(r["artist_key"], t, w) for t, w in tags])
        conn.execute("INSERT OR IGNORE INTO tagged_artists VALUES (?)", (r["artist_key"],))
        if i % 25 == 0:
            conn.commit()
            print(f"  tagged {i}/{len(rows)} artists", flush=True)
        time.sleep(0.2)
    conn.commit()
    return len(rows)
