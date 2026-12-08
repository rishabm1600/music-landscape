"""Offline end-to-end test with fake payloads shaped like the real APIs.

Run:  python -m pytest -q   (or: python tests/test_pipeline.py)
"""
from __future__ import annotations

import json
import random
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from landscape import attribution, build
from landscape.db import connect
from landscape.normalize import song_key, title_from_filename, track_key
from landscape.sources import lastfm, local, soundcloud, spotify


def test_normalize():
    assert track_key("Golden Girl (feat. Tyler, The Creator)") == track_key("Golden Girl")
    assert track_key("Bricks and Steel (prod. Underdog)") == "bricks and steel"
    assert title_from_filename("17 Hardest Thing (prod. Midi Ma") == "Hardest Thing"
    assert title_from_filename("36 Golden Girl (feat. Tyler, Th") == "Golden Girl"
    assert track_key("Trouble (Snippet)") != track_key("Trouble")  # snippets stay separate
    assert song_key("The Weeknd", "Blinding Lights - 2020 Remaster") == song_key("Weeknd", "Blinding Lights")


def _lastfm_page(plays):
    return {"recenttracks": {"@attr": {"totalPages": "1"}, "track": [
        {"@attr": {"nowplaying": "true"}, "artist": {"#text": "X"}, "name": "now", "album": {"#text": ""}},
        *[{"artist": {"#text": a}, "name": t, "album": {"#text": al}, "date": {"uts": str(ts)}} for ts, a, t, al in plays],
    ]}}


def make_fixture(conn, tmp: Path):
    rng = random.Random(7)
    start = datetime(2026, 1, 1, 18, tzinfo=timezone.utc)
    spotify_songs = [("Frank Ocean", "Pink + White", "Blonde"), ("Kendrick Lamar", "luther", "GNX"),
                     ("SZA", "Saturn", "SOS Deluxe"), ("Tyler, The Creator", "St. Chroma", "CHROMAKOPIA")]
    local_songs = [("Playboi Carti", "Golden Girl (feat. Tyler, The Creator)", None),
                   ("Playboi Carti", "Hardest Thing", None)]
    sc_songs = [("Nettspend", "Shine n Peace", None)]
    scrobbles, ext = [], []
    t = start
    for day in range(330):
        t = start + timedelta(days=day, hours=rng.randint(0, 6))
        for _ in range(rng.randint(0, 25)):
            pool = rng.choices([spotify_songs, local_songs, sc_songs], weights=[6, 3, 1])[0]
            a, s, al = rng.choice(pool)
            scrobbles.append((int(t.timestamp()), a, s, al or ""))
            if pool is spotify_songs:  # Spotify export has the same listen, ts = end time
                ext.append({"ts": (t + timedelta(seconds=210)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "ms_played": 210000, "master_metadata_track_name": s,
                            "master_metadata_album_artist_name": a, "master_metadata_album_album_name": al})
            t += timedelta(minutes=rng.randint(3, 50))
    # a 2025 listen so "new this year" logic has history
    scrobbles.append((int(datetime(2025, 6, 1, tzinfo=timezone.utc).timestamp()), "Frank Ocean", "Nights", "Blonde"))
    # podcast + skip noise in the Spotify export
    ext.append({"ts": "2026-03-01T10:00:00Z", "ms_played": 900000, "master_metadata_track_name": None,
                "master_metadata_album_artist_name": None, "episode_name": "pod"})
    ext.append({"ts": "2026-03-01T11:00:00Z", "ms_played": 4000, "master_metadata_track_name": "luther",
                "master_metadata_album_artist_name": "Kendrick Lamar", "master_metadata_album_album_name": "GNX"})

    lastfm.insert_plays(conn, lastfm.parse_recent_tracks(_lastfm_page(scrobbles)))
    sp_dir = tmp / "spotify"; sp_dir.mkdir()
    (sp_dir / "Streaming_History_Audio_2026.json").write_text(json.dumps(ext))
    spotify.ingest(conn, sp_dir)

    music = tmp / "music"; music.mkdir()
    for name in ["Playboi Carti - Golden Girl (feat. Tyler, Th.mp3", "Playboi Carti - Hardest Thing (prod. Midi Ma.mp3"]:
        (music / name).write_bytes(b"")  # no tags -> filename fallback
    local.scan(conn, [music])

    likes = [{"created_at": "2026-05-02T12:00:00Z", "track": {
        "title": "Nettspend - Shine n Peace", "user": {"username": "nettspend"}, "genre": "Rap",
        "duration": 150000, "permalink_url": "https://soundcloud.com/nettspend/shine"}},
        {"created_at": "2026-07-02T12:00:00Z", "track": {
            "title": "untitled leak", "user": {"username": "underground kid"}, "publisher_metadata": {"artist": "Ken Carson"},
            "genre": "", "duration": 120000, "permalink_url": "https://soundcloud.com/x/leak"}},
        {"created_at": "2026-07-03T12:00:00Z", "playlist": {"title": "a playlist"}}]
    rows = [r for r in (soundcloud.parse_item(i, "like") for i in likes) if r]
    conn.executemany("""INSERT OR REPLACE INTO signals (platform, kind, ts, artist, track, artist_key, track_key, genre, duration_ms, url, uploader)
                     VALUES (:platform,:kind,:ts,:artist,:track,:artist_key,:track_key,:genre,:duration_ms,:url,:uploader)""", rows)
    conn.executemany("INSERT INTO artist_tags VALUES (?,?,?)",
                     [("frank ocean", "rnb", 100), ("kendrick lamar", "hip-hop", 100), ("playboi carti", "rage", 100),
                      ("sza", "rnb", 100), ("tyler the creator", "hip-hop", 100)])
    conn.commit()
    return len(scrobbles), len([e for e in ext if e.get("master_metadata_track_name") and e["ms_played"] >= 30000])


def test_end_to_end():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        conn = connect(tmp / "t.db")
        n_scrobbles, n_spotify = make_fixture(conn, tmp)
        stats = attribution.run(conn)
        # every Spotify-export listen should be matched to its scrobble, so nothing double counts
        assert stats["deduplicated"] == n_spotify, stats
        assert stats.get("spotify_history_only", 0) == 0
        data = build.build(conn, 2026, "America/Los_Angeles", {"lastfm": "test-user", "soundcloud": "test-user"})
        year_scrobbles = n_scrobbles - 1
        assert abs(data["totals"]["listens"] - year_scrobbles) <= 30  # LA-time year edges shift a few
        assert set(data["sources"]) >= {"spotify", "local", "soundcloud"}
        assert data["sources"]["local"]["top_artists"][0]["name"] == "Playboi Carti"
        assert "Ken Carson" in data["exclusives"]["soundcloud_only_never_played"]
        assert any(n.get("signal_only") for n in data["landscape"]["nodes"])
        assert data["landscape"]["edges"]
        assert data["time"]["longest_streak"]["days"] >= 1
        frank = next(a for a in data["top_artists"] if a["name"] == "Frank Ocean")
        assert frank["new_this_year"] is False
        json.dumps(data)  # serializable
        # re-running attribution is idempotent
        assert attribution.run(conn)["deduplicated"] == n_spotify
        pass


if __name__ == "__main__":
    test_normalize()
    out = test_end_to_end()
    print(json.dumps({k: out[k] for k in ("totals", "overlap", "obsessions")}, indent=2))
    print("ok")


def test_local_file_names_match_lastfm_keys():
    # real filenames from the library that were showing as spotify
    assert track_key("Sucka for Love (MUSIC VIDEO)") == track_key("Sucka for Love")
    assert track_key("[Best Version] Lil Uzi Vert - Jet") == track_key("Lil Uzi Vert - Jet")
    from landscape.normalize import split_artist_title
    assert split_artist_title("Lil Uzi Vert - Big Watch (Official Audio)") == ("Lil Uzi Vert", "Big Watch")
    assert split_artist_title("Hardest Thing") is None


def test_musicbrainz_parsing():
    from landscape.sources import musicbrainz
    search = {"artists": [
        {"id": "wrong-id", "name": "Frank Ocean Tribute", "score": "95"},
        {"id": "fo-id", "name": "Frank Ocean", "score": "100", "aliases": [{"name": "Christopher Breda Francis"}]},
        {"id": "low", "name": "Frank", "score": "60"},
    ]}
    assert musicbrainz.parse_search(search, "Frank Ocean") == "fo-id"
    assert musicbrainz.parse_search(search, "The Weeknd") is None
    low_only = {"artists": [{"id": "x", "name": "Frank Ocean Fake", "score": "70"}]}
    assert musicbrainz.parse_search(low_only, "Frank Ocean") is None
    tags = {"tags": [{"name": "Neo-Soul", "count": 4}, {"name": "rnb", "count": 9}, {"name": "pop", "count": 0}]}
    assert musicbrainz.parse_tags(tags) == [("rnb", 9), ("neo-soul", 4)]


def test_soundcloud_never_uses_uploader_as_artist():
    from landscape.sources import soundcloud as sc
    def item(title, uploader, meta=None):
        t = {"title": title, "user": {"username": uploader}, "created_at": None}
        if meta:
            t["publisher_metadata"] = {"artist": meta}
        return {"track": t, "created_at": "2026-05-02T12:00:00Z"}
    # a random uploader with an untitled track -> no artist
    assert sc.parse_item(item("Untitled 3", "lilvert025"), "like")["artist"] == ""
    # "Artist - Title" in the title -> that artist, even if the uploader is also a name
    assert sc.parse_item(item("Lil Uzi Vert - Bag", "Lil Uzi Vert"), "like")["artist"] == "Lil Uzi Vert"
    # publisher metadata wins
    assert sc.parse_item(item("Bag", "fanaccount", meta="Playboi Carti"), "like")["artist"] == "Playboi Carti"


def test_soundcloud_meta_artist_equal_to_uploader_is_ignored():
    from landscape.sources import soundcloud as sc
    t = {"title": "Lil Uzi Vert - 2023", "user": {"username": "test-archive"},
         "publisher_metadata": {"artist": "test.archive"}}
    assert sc.parse_item({"track": t, "created_at": None}, "like")["artist"] == "Lil Uzi Vert"


def test_collabs_credit_each_artist_and_non_artists_drop():
    from landscape.build import _apply_artist_rules
    aliases = {"uzi": "lil uzi vert"}
    # a collab credits each artist in it
    row = {"artist_key": "young thug and gunna", "artist": "Young Thug & Gunna"}
    assert [r["artist_key"] for r in _apply_artist_rules(dict(row), {}, set(), set())] == ["young thug", "gunna"]
    # aliases still apply
    row5 = {"artist_key": "uzi", "artist": "Uzi"}
    assert [r["artist_key"] for r in _apply_artist_rules(dict(row5), aliases, set(), set())] == ["lil uzi vert"]
    # non-artists are emptied
    row4 = {"artist_key": "unknown", "artist": "unknown"}
    assert _apply_artist_rules(dict(row4), {}, {"unknown"}, set())[0]["artist_key"] == ""


def test_inspect_export_folder_and_zip():
    import zipfile
    from landscape.sources import inspect_export
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "likes.json").write_text(json.dumps([{"track": "a", "created_at": "x"}]))
        (d / "plays.csv").write_text("ts,track\n1,a\n")
        rows = {r["file"]: r["kind"] for r in inspect_export.inspect(d)}
        assert "track" in rows["likes.json"] and "ts" in rows["plays.csv"]
        z = d / "export.zip"
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("history.json", json.dumps({"items": []}))
        assert inspect_export.inspect(z)[0]["file"] == "history.json"


def test_discogs_parse_release_search():
    from landscape.sources import discogs
    payload = {"results": [
        {"title": "Veeze - Dolly", "genre": ["Hip Hop"], "style": ["Trap", "Southern Hip Hop"]},
        {"title": "Veeze - Dolly (Remix)", "genre": ["Hip Hop"], "style": ["Trap"]},
        {"title": "Other Band - Veeze Tribute", "genre": ["Rock"], "style": ["Indie Rock"]},
    ]}
    c = discogs.parse_release_search(payload, "Veeze")
    assert c["hip hop"] == 2 and c["trap"] == 2 and "indie rock" not in c
