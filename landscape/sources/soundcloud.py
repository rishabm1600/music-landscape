"""SoundCloud likes and reposts as taste signals.

SoundCloud has no public play-history API, so this pulls what's public on your profile:
likes and reposts. It uses SoundCloud's web API (api-v2) with the client_id their own
site uses. That's unofficial and the id rotates, so it's scraped fresh unless you set
SOUNDCLOUD_CLIENT_ID. If SoundCloud changes their site, this is the file to fix.

To count SoundCloud *plays*, install the Web Scrobbler browser extension so they
land in Last.fm, where attribution tags them as SoundCloud.
"""
from __future__ import annotations

import re
import sqlite3
import time
from datetime import datetime
from typing import Iterator

import requests

from ..normalize import artist_key, split_soundcloud_title, track_key

API = "https://api-v2.soundcloud.com"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131 Safari/537.36"}


def scrape_client_id() -> str:
    html = requests.get("https://soundcloud.com", headers=UA, timeout=30).text
    scripts = re.findall(r'<script crossorigin src="(https://a-v2\.sndcdn\.com/assets/[^"]+\.js)"', html)
    for src in reversed(scripts):  # the id usually lives in one of the last bundles
        m = re.search(r'client_id\s*[:=]\s*"([a-zA-Z0-9]{32})"', requests.get(src, headers=UA, timeout=30).text)
        if m:
            return m.group(1)
    raise RuntimeError("Couldn't find a SoundCloud client_id. Set SOUNDCLOUD_CLIENT_ID in .env "
                       "(DevTools > Network on soundcloud.com, copy client_id from any api-v2 request).")


def _get(endpoint: str, client_id: str, **params) -> dict:
    params["client_id"] = client_id
    for attempt in range(4):
        r = requests.get(endpoint, params=params, headers=UA, timeout=30)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(2 ** attempt)
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError(f"SoundCloud request kept failing: {endpoint}")


def _paginate(url: str, client_id: str) -> Iterator[dict]:
    data = _get(url, client_id, limit=200, linked_partitioning=1)
    while True:
        yield from data.get("collection", [])
        nxt = data.get("next_href")
        if not nxt:
            return
        data = _get(nxt, client_id)
        time.sleep(0.3)


def _ts(s: str | None) -> int | None:
    return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()) if s else None


def parse_item(item: dict, kind: str) -> dict | None:
    """One likes/reposts collection entry -> signal row. Playlists are skipped."""
    track = item.get("track")
    if not track:
        return None
    uploader = (track.get("user") or {}).get("username", "")
    meta_artist = (track.get("publisher_metadata") or {}).get("artist")
    # Uploaders often fill publisher_metadata.artist with their own account name. Ignore it then.
    if meta_artist and artist_key(meta_artist) == artist_key(uploader):
        meta_artist = None
    if meta_artist:
        artist, title = meta_artist, track.get("title", "")
        if title.lower().startswith(meta_artist.lower() + " - "):
            title = title[len(meta_artist) + 3:]
    else:
        # Never fall back to the uploader's username: most uploads are fan or leak accounts, not the artist.
        # With no "Artist - Title" in the title either, the artist stays unknown ("").
        raw_title = track.get("title", "")
        artist, title = split_soundcloud_title(raw_title, uploader)
        if " - " not in raw_title or not raw_title.split(" - ", 1)[0].strip():
            artist = ""
    return {
        "platform": "soundcloud", "kind": kind, "ts": _ts(item.get("created_at")), "uploader": uploader,
        "artist": artist, "track": title,
        "artist_key": artist_key(artist), "track_key": track_key(title),
        "genre": (track.get("genre") or "").strip().lower() or None,
        "duration_ms": track.get("duration"), "url": track.get("permalink_url", ""),
    }


def sync(conn: sqlite3.Connection, username: str, client_id: str = "") -> int:
    client_id = client_id or scrape_client_id()
    user = _get(f"{API}/resolve", client_id, url=f"https://soundcloud.com/{username}")
    uid = user["id"]
    rows = []
    for item in _paginate(f"{API}/users/{uid}/track_likes", client_id):
        if (row := parse_item(item, "like")):
            rows.append(row)
    for item in _paginate(f"{API}/stream/users/{uid}/reposts", client_id):
        if item.get("type") == "track-repost" and (row := parse_item(item, "repost")):
            rows.append(row)
    conn.executemany(
        """INSERT OR REPLACE INTO signals (platform, kind, ts, artist, track, artist_key, track_key, genre,
                                          duration_ms, url, uploader)
           VALUES (:platform, :kind, :ts, :artist, :track, :artist_key, :track_key, :genre, :duration_ms, :url,
                   :uploader)""", rows)
    conn.commit()
    return len(rows)
