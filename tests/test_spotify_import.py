"""Spotify export parsing, offline. Covers both export formats and the folder walk in ingest()."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from landscape.db import connect
from landscape.sources import spotify

EXTENDED = [
    {"ts": "2026-03-01T12:10:00Z", "ms_played": 200_000, "master_metadata_track_name": "Song A",
     "master_metadata_album_artist_name": "Artist One", "master_metadata_album_album_name": "Album X"},
    {"ts": "2026-03-01T12:12:00Z", "ms_played": 10_000, "master_metadata_track_name": "Skipped",
     "master_metadata_album_artist_name": "Artist One", "master_metadata_album_album_name": "Album X"},  # under 30s
    {"ts": "2026-03-01T13:00:00Z", "ms_played": 180_000, "master_metadata_track_name": None,
     "master_metadata_album_artist_name": None},  # podcast
]

BASIC = [
    {"endTime": "2026-03-02 09:05", "artistName": "Artist Two", "trackName": "Song B", "msPlayed": 120_000},
    {"endTime": "2026-03-02 09:10", "artistName": "Artist Two", "trackName": "Quick", "msPlayed": 5_000},
]


def test_extended_format_keeps_real_listens_and_uses_start_time():
    plays = spotify.parse_extended(EXTENDED)
    assert len(plays) == 1
    p = plays[0]
    assert p["artist"] == "Artist One" and p["track"] == "Song A" and p["album"] == "Album X"
    # Spotify's ts is when playback stopped, so the listen started ms_played earlier
    assert p["ts"] == spotify._iso_to_unix("2026-03-01T12:10:00Z") - 200


def test_basic_format_parses_end_time_as_utc():
    plays = spotify.parse_basic(BASIC)
    assert len(plays) == 1
    assert plays[0]["track"] == "Song B"
    # endTime is UTC; playback started msPlayed earlier
    assert plays[0]["ts"] == int(__import__("datetime").datetime(2026, 3, 2, 9, 5, tzinfo=__import__("datetime").timezone.utc).timestamp()) - 120


def test_ingest_walks_folder_and_inserts_once():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        folder = root / "my_spotify_data"
        folder.mkdir()
        (folder / "Streaming_History_Audio_2026_0.json").write_text(json.dumps(EXTENDED), encoding="utf-8")
        conn = connect(root / "t.db")
        assert spotify.ingest(conn, folder) == 1
        # a second run adds nothing new
        assert spotify.ingest(conn, folder) == 0
        rows = conn.execute("SELECT origin, artist, track FROM plays").fetchall()
        assert [tuple(r) for r in rows] == [("spotify_history", "Artist One", "Song A")]
