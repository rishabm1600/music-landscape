"""Import a Last.fm scrobble CSV instead of using the API (no API key needed).

Get one from https://lastfm.ghan.nl/export/ (enter your Last.fm username, pick CSV).
Also reads the header-less 4-column format from benjaminbenben's lastfm-to-csv:
artist, album, track, "03 Dec 2026 23:45".
"""
from __future__ import annotations

import csv
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from ..normalize import artist_key, track_key
from .lastfm import insert_plays

_DATE_FORMATS = ("%d %b %Y %H:%M", "%d %b %Y, %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M")


def _parse_date(s: str) -> int | None:
    s = (s or "").strip().replace("Z", "")
    if s.isdigit():
        return int(s)
    for fmt in _DATE_FORMATS:
        try:
            return int(datetime.strptime(s, fmt).replace(tzinfo=timezone.utc).timestamp())
        except ValueError:
            pass
    return None


def _row(artist: str, track: str, album: str | None, ts: int | None) -> dict | None:
    if not artist or not track or not ts:
        return None
    return {"origin": "lastfm", "ts": ts, "artist": artist, "track": track, "album": album or None,
            "artist_key": artist_key(artist), "track_key": track_key(track), "ms_played": None}


def parse_csv(text: str) -> list[dict]:
    lines = text.lstrip("﻿").splitlines()
    if not lines:
        return []
    first = [c.strip().lower() for c in next(csv.reader([lines[0]]))]
    plays = []
    if {"artist", "track"} <= set(first) or {"artist", "name"} <= set(first):
        for r in csv.DictReader(lines, fieldnames=first):
            if r is None or r.get("artist", "").lower() == "artist":
                continue
            ts = _parse_date(r.get("uts") or r.get("timestamp") or r.get("utc_time") or r.get("date") or "")
            row = _row(r.get("artist", ""), r.get("track") or r.get("name", ""), r.get("album"), ts)
            if row:
                plays.append(row)
    else:  # header-less: artist, album, track, date
        for r in csv.reader(lines):
            if len(r) >= 4 and (row := _row(r[0], r[2], r[1], _parse_date(r[3]))):
                plays.append(row)
    return plays


def ingest(conn: sqlite3.Connection, path: Path) -> int:
    plays = parse_csv(path.read_text(encoding="utf-8"))
    if not plays:
        raise SystemExit(f"No scrobbles parsed from {path}. Check it's a Last.fm CSV export.")
    added = insert_plays(conn, plays)
    conn.commit()
    return added
