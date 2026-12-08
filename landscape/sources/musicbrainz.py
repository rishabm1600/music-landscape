"""Genre tags from MusicBrainz community tags. No API key needed.

Flow per artist: search by name -> take the best match if the name really matches -> fetch its
community tags. MusicBrainz asks for at most one request per second and a descriptive User-Agent.
The parse_* functions are pure and tested offline.
"""
from __future__ import annotations

import sqlite3
import time

import requests

from ..normalize import artist_key

API = "https://musicbrainz.org/ws/2"
HEADERS = {"User-Agent": "music-landscape/0.1 (personal wrapped project)", "Accept": "application/json"}
MIN_SCORE = 90
MAX_TAGS = 10


def parse_search(payload: dict, name: str) -> str | None:
    """Return the MBID of the best search hit whose name matches ours, else None."""
    want = artist_key(name)
    for a in payload.get("artists", []):
        if int(a.get("score", 0)) < MIN_SCORE:
            break  # results are sorted by score
        names = [a.get("name", "")] + [x.get("name", "") for x in a.get("aliases", [])]
        if any(artist_key(n) == want for n in names if n):
            return a.get("id")
    return None


def parse_tags(payload: dict) -> list[tuple[str, int]]:
    """Community tags as (tag, votes), most voted first."""
    tags = [(t["name"].strip().lower(), int(t.get("count", 0))) for t in payload.get("tags", []) if t.get("name")]
    tags = [(n, c) for n, c in tags if c > 0]
    return sorted(tags, key=lambda x: -x[1])[:MAX_TAGS]


def _get(path: str, params: dict) -> dict:
    for attempt in range(4):  # MusicBrainz sometimes answers 503 under load; back off and retry
        r = requests.get(f"{API}/{path}", params={**params, "fmt": "json"}, headers=HEADERS, timeout=30)
        if r.status_code in (429, 503) and attempt < 3:
            time.sleep(5 * 2 ** attempt)
            continue
        r.raise_for_status()
        time.sleep(1.1)  # stay under MusicBrainz's 1 request/second limit
        return r.json()


def enrich_tags(conn: sqlite3.Connection, top_n: int = 500) -> int:
    """Tag your top N artists (by listens) that haven't been checked against MusicBrainz yet."""
    rows = conn.execute(
        """SELECT artist_key, MIN(artist) AS artist, COUNT(*) AS n FROM plays
           WHERE artist_key NOT IN (SELECT artist_key FROM mb_checked)
           GROUP BY artist_key ORDER BY n DESC LIMIT ?""", (top_n,)).fetchall()
    tagged = 0
    for i, r in enumerate(rows, 1):
        try:
            mbid = parse_search(_get("artist/", {"query": f'artist:"{r["artist"]}"', "limit": 5}), r["artist"])
            tags = parse_tags(_get(f"artist/{mbid}", {"inc": "tags"})) if mbid else []
        except requests.RequestException as e:
            print(f"  musicbrainz error on {r['artist']!r}: {e}; stopping, rerun later")
            break
        if tags:
            tagged += 1
            conn.executemany("INSERT OR REPLACE INTO artist_tags VALUES (?,?,?)",
                             [(r["artist_key"], t, w) for t, w in tags])
        conn.execute("INSERT OR REPLACE INTO mb_checked VALUES (?,?)", (r["artist_key"], mbid))
        if i % 25 == 0:
            conn.commit()
            print(f"  checked {i}/{len(rows)} artists", flush=True)
    conn.commit()
    return tagged
