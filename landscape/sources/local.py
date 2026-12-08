"""Index your local music files so scrobbles of them get tagged as 'local'.

Reads ID3/MP4/FLAC tags with mutagen and falls back to the filename when tags are missing,
e.g. '17 Hardest Thing (prod. Midi Ma.mp3' -> 'Hardest Thing'.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from ..normalize import artist_key, split_artist_title, title_from_filename, track_key

AUDIO = {".mp3", ".m4a", ".aac", ".flac", ".wav", ".aiff", ".aif", ".ogg", ".opus", ".alac"}


def read_file(path: Path) -> dict:
    artist = album = title = None
    duration = None
    try:
        import mutagen  # optional dependency
        f = mutagen.File(path, easy=True)
        if f is not None:
            tags = f.tags or {}
            first = lambda k: (tags.get(k) or [None])[0]
            artist, title, album = first("artist"), first("title"), first("album")
            duration = getattr(f.info, "length", None)
    except Exception:
        pass
    title = title or title_from_filename(path.stem)
    # 'Artist - Title' files: trust the title over a missing or wrong tag (e.g. an uploader name)
    split = split_artist_title(title)
    if split and (not artist or artist_key(artist) not in artist_key(split[0] + " " + split[1])):
        artist, title = split
    return {
        "path": str(path), "artist": artist, "track": title, "album": album,
        "artist_key": artist_key(artist) if artist else None,
        "track_key": track_key(title), "duration_s": duration,
    }


def scan(conn: sqlite3.Connection, folders: list[Path]) -> int:
    rows = []
    for folder in folders:
        for p in folder.expanduser().rglob("*"):
            if p.suffix.lower() in AUDIO and p.is_file():
                rows.append(read_file(p))
    conn.executemany(
        """INSERT OR REPLACE INTO local_tracks VALUES
           (:path, :artist, :track, :album, :artist_key, :track_key, :duration_s)""", rows)
    conn.commit()
    return len(rows)
