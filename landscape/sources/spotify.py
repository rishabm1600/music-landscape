"""Spotify data export (optional).

Request at spotify.com/account/privacy -> "Extended streaming history" (takes a few days).
Point `import-spotify` at the unzipped folder. Reads both formats:
  - Extended:  Streaming_History_Audio_*.json  (ts, ms_played, master_metadata_* ...)
  - Basic:     StreamingHistory_music_*.json   (endTime, artistName, trackName, msPlayed)
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from ..normalize import artist_key, track_key
from .lastfm import insert_plays

MIN_MS = 30_000  # Spotify and Last.fm both treat <30s as not a real listen


def _iso_to_unix(s: str) -> int:
    return int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def parse_extended(entries: list[dict]) -> list[dict]:
    plays = []
    for e in entries:
        name = e.get("master_metadata_track_name")
        artist = e.get("master_metadata_album_artist_name")
        ms = int(e.get("ms_played") or 0)
        if not name or not artist or ms < MIN_MS:
            continue  # podcasts, audiobooks, skips
        end = _iso_to_unix(e["ts"])  # Spotify's ts is when playback STOPPED
        plays.append({
            "origin": "spotify_history", "ts": end - ms // 1000,
            "artist": artist, "track": name,
            "album": e.get("master_metadata_album_album_name"),
            "artist_key": artist_key(artist), "track_key": track_key(name), "ms_played": ms,
        })
    return plays


def parse_basic(entries: list[dict]) -> list[dict]:
    plays = []
    for e in entries:
        ms = int(e.get("msPlayed") or 0)
        if ms < MIN_MS or not e.get("trackName"):
            continue
        end = int(datetime.strptime(e["endTime"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp())
        plays.append({
            "origin": "spotify_history", "ts": end - ms // 1000,
            "artist": e["artistName"], "track": e["trackName"], "album": None,
            "artist_key": artist_key(e["artistName"]), "track_key": track_key(e["trackName"]),
            "ms_played": ms,
        })
    return plays


def ingest(conn: sqlite3.Connection, folder: Path) -> int:
    files = sorted(folder.rglob("Streaming_History_Audio_*.json")) or sorted(folder.rglob("StreamingHistory_music_*.json")) \
        or sorted(folder.rglob("StreamingHistory*.json"))
    if not files:
        raise SystemExit(f"No Spotify streaming history JSON found under {folder}")
    added = 0
    for f in files:
        entries = json.loads(f.read_text(encoding="utf-8"))
        parse = parse_extended if entries and "master_metadata_track_name" in entries[0] else parse_basic
        added += insert_plays(conn, parse(entries))
        print(f"  {f.name}: {len(entries)} entries", flush=True)
    conn.commit()
    return added
