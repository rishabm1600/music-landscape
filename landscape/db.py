"""SQLite storage. One file, rebuilt incrementally by each `sync`/`import` command."""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
-- Every play event from any source, one row each.
CREATE TABLE IF NOT EXISTS plays (
    id          INTEGER PRIMARY KEY,
    origin      TEXT NOT NULL,        -- where the row came from: 'lastfm' | 'spotify_history'
    ts          INTEGER NOT NULL,     -- unix seconds, UTC, start of play
    artist      TEXT NOT NULL,
    track       TEXT NOT NULL,
    album       TEXT,
    artist_key  TEXT NOT NULL,
    track_key   TEXT NOT NULL,
    ms_played   INTEGER,              -- known for Spotify history, NULL for Last.fm
    source      TEXT,                 -- attributed platform: 'spotify' | 'local' | 'soundcloud' | 'unknown'
    attribution TEXT,                 -- why: 'spotify_history_match' | 'local_file' | 'soundcloud_like' | 'default' ...
    est_ms      INTEGER,              -- best-known listen length (Spotify ms, file length, or default)
    duplicate_of INTEGER,             -- on spotify_history rows: id of the Last.fm scrobble of the same listen
    UNIQUE(origin, ts, artist_key, track_key)
);
CREATE INDEX IF NOT EXISTS plays_ts ON plays(ts);
CREATE INDEX IF NOT EXISTS plays_song ON plays(artist_key, track_key);

-- Taste signals that are not plays (SoundCloud likes and reposts).
CREATE TABLE IF NOT EXISTS signals (
    platform    TEXT NOT NULL,
    kind        TEXT NOT NULL,        -- 'like' | 'repost'
    ts          INTEGER,
    artist      TEXT NOT NULL,
    track       TEXT NOT NULL,
    artist_key  TEXT NOT NULL,
    track_key   TEXT NOT NULL,
    genre       TEXT,
    duration_ms INTEGER,
    url         TEXT NOT NULL,
    PRIMARY KEY(platform, kind, url)
);

-- Your local music files (the stuff Spotify Wrapped never counts).
CREATE TABLE IF NOT EXISTS local_tracks (
    path        TEXT PRIMARY KEY,
    artist      TEXT,
    track       TEXT NOT NULL,
    album       TEXT,
    artist_key  TEXT,
    track_key   TEXT NOT NULL,
    duration_s  REAL
);

-- Last.fm community tags per artist, used for genres.
CREATE TABLE IF NOT EXISTS artist_tags (
    artist_key  TEXT NOT NULL,
    tag         TEXT NOT NULL,
    weight      INTEGER NOT NULL,
    PRIMARY KEY(artist_key, tag)
);
CREATE TABLE IF NOT EXISTS tagged_artists (artist_key TEXT PRIMARY KEY);
-- Artists already looked up on MusicBrainz (mbid NULL = no confident match, so don't retry).
CREATE TABLE IF NOT EXISTS mb_checked (artist_key TEXT PRIMARY KEY, mbid TEXT);

CREATE TABLE IF NOT EXISTS sync_state (key TEXT PRIMARY KEY, value TEXT);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(signals)")}
    if "uploader" not in cols:  # added after the first release: who posted the SoundCloud upload
        conn.execute("ALTER TABLE signals ADD COLUMN uploader TEXT")
    return conn


def get_state(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM sync_state WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_state(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO sync_state(key, value) VALUES (?, ?)", (key, value))
