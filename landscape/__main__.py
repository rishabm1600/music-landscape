"""CLI.  python -m landscape <command>

  sync-lastfm                 pull new scrobbles (incremental, needs API key)
  import-lastfm-csv FILE      load a scrobble CSV export instead (no API key)
  sync-soundcloud             pull SoundCloud likes + reposts
  scan-local PATH [PATH ...]  index local music files
  import-spotify PATH         load a Spotify data export folder
  tags [--top N]              fetch Last.fm genre tags for your top artists (needs API key)
  mb-tags [--top N]           fetch MusicBrainz genre tags for your top artists (no key)
  discogs-tags [--top N]      fetch Discogs genre/style tags for your top artists + duality artists (needs DISCOGS_TOKEN)
  build [--year YYYY]         attribute sources, then write data/wrapped.json
  all [--year YYYY] [--local PATH ...]   sync everything available, then build
  mockup                      render mockup/wrapped.html (and wrapped_static.html if Node is installed) from wrapped.json
  inspect-export PATH         describe a data export folder or .zip (reads only, imports nothing)
  status                      what's in the database
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

from . import attribution, build as builder, mockup, rules
from .config import CONFIG
from .normalize import artist_key
from .db import connect
from .sources import discogs, inspect_export, lastfm, lastfm_csv, local, musicbrainz, soundcloud, spotify


def _require(value: str, name: str, command: str) -> None:
    if not value:
        raise SystemExit(f"{command} needs {name} set in .env (see .env.example).")


def _build(conn, year: int) -> None:
    print("attributing sources…")
    print("  ", attribution.run(conn, CONFIG.spotify_scrobbles, CONFIG.default_track_seconds * 1000))
    data = builder.build(conn, year, CONFIG.timezone,
                         {"lastfm": CONFIG.lastfm_user, "soundcloud": CONFIG.soundcloud_user})
    builder.write(data, CONFIG.out_path)
    t = data["totals"]
    top = data["top_artists"][0]["name"] if data["top_artists"] else "none"
    print(f"wrote {CONFIG.out_path}  ·  {t['listens']} listens, {t['minutes']} min, "
          f"{t['unique_artists']} artists  ·  #1 {top}")


def main() -> None:
    p = argparse.ArgumentParser(prog="landscape", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("sync-lastfm")
    s = sub.add_parser("import-lastfm-csv"); s.add_argument("path", type=Path)
    sub.add_parser("sync-soundcloud")
    s = sub.add_parser("scan-local"); s.add_argument("paths", nargs="+", type=Path)
    s = sub.add_parser("import-spotify"); s.add_argument("path", type=Path)
    s = sub.add_parser("tags"); s.add_argument("--top", type=int, default=300)
    s = sub.add_parser("mb-tags"); s.add_argument("--top", type=int, default=500)
    s = sub.add_parser("discogs-tags"); s.add_argument("--top", type=int, default=300)
    s = sub.add_parser("build"); s.add_argument("--year", type=int, default=datetime.now().year)
    s = sub.add_parser("all"); s.add_argument("--year", type=int, default=datetime.now().year)
    s.add_argument("--local", nargs="*", type=Path, default=[])
    s = sub.add_parser("inspect-export"); s.add_argument("path", type=Path)
    sub.add_parser("mockup")
    sub.add_parser("status")
    args = p.parse_args()

    if args.cmd == "inspect-export":
        print(inspect_export.report(args.path))
        return

    conn = connect(CONFIG.db_path)
    if args.cmd == "sync-lastfm":
        _require(CONFIG.lastfm_user, "LASTFM_USER", "sync-lastfm")
        _require(CONFIG.lastfm_api_key, "LASTFM_API_KEY", "sync-lastfm (or use import-lastfm-csv)")
        print(f"+{lastfm.sync(conn, CONFIG.lastfm_api_key, CONFIG.lastfm_user)} scrobbles")
    elif args.cmd == "import-lastfm-csv":
        print(f"+{lastfm_csv.ingest(conn, args.path)} scrobbles")
    elif args.cmd == "sync-soundcloud":
        _require(CONFIG.soundcloud_user, "SOUNDCLOUD_USER", "sync-soundcloud")
        print(f"{soundcloud.sync(conn, CONFIG.soundcloud_user, CONFIG.soundcloud_client_id)} likes/reposts")
    elif args.cmd == "scan-local":
        print(f"{local.scan(conn, args.paths)} local files indexed")
    elif args.cmd == "import-spotify":
        print(f"+{spotify.ingest(conn, args.path)} Spotify plays")
    elif args.cmd == "tags":
        print(f"tagged {lastfm.enrich_tags(conn, CONFIG.lastfm_api_key, args.top)} artists")
    elif args.cmd == "discogs-tags":
        rows = conn.execute("""SELECT artist_key, MIN(artist) AS name, COUNT(*) AS n FROM plays
                               WHERE origin='lastfm' GROUP BY artist_key ORDER BY n DESC LIMIT ?""", (args.top,)).fetchall()
        wanted = {(r["artist_key"], r["name"]) for r in rows}
        for a in rules.load().get("duality_pairs", []):
            for name in a:
                wanted.add((artist_key(name), name.title()))
        print(f"tagged {discogs.enrich_tags(conn, sorted(wanted))} artists from Discogs")
    elif args.cmd == "mb-tags":
        print(f"tagged {musicbrainz.enrich_tags(conn, args.top)} artists from MusicBrainz")
    elif args.cmd == "build":
        _build(conn, args.year)
    elif args.cmd == "mockup":
        if not CONFIG.out_path.exists():
            raise SystemExit(f"{CONFIG.out_path} not found. Run build first.")
        wrapped = json.loads(CONFIG.out_path.read_text(encoding="utf-8"))
        mockup.write(conn, wrapped, CONFIG.timezone)
    elif args.cmd == "all":
        if CONFIG.lastfm_api_key:
            print("last.fm:", lastfm.sync(conn, CONFIG.lastfm_api_key, CONFIG.lastfm_user))
        else:
            print("last.fm: no API key, using whatever was imported with import-lastfm-csv")
        if not CONFIG.soundcloud_user:
            print("soundcloud: SOUNDCLOUD_USER not set, skipping")
        else:
            try:
                print("soundcloud:", soundcloud.sync(conn, CONFIG.soundcloud_user, CONFIG.soundcloud_client_id))
            except Exception as e:  # unofficial API; never block the build on it
                print(f"soundcloud skipped: {e}")
        if args.local:
            print("local:", local.scan(conn, args.local))
        if CONFIG.lastfm_api_key:
            lastfm.enrich_tags(conn, CONFIG.lastfm_api_key)
        else:
            print("genres:", musicbrainz.enrich_tags(conn))
        _build(conn, args.year)
    elif args.cmd == "status":
        q = lambda sql: conn.execute(sql).fetchone()[0]
        lf = q("SELECT COUNT(*) FROM plays WHERE origin='lastfm'")
        sp = q("SELECT COUNT(*) FROM plays WHERE origin='spotify_history'")
        print(f"last.fm scrobbles:   {lf}")
        print(f"spotify history:     {sp}")
        print(f"soundcloud signals:  {q('SELECT COUNT(*) FROM signals')}")
        print(f"local files:         {q('SELECT COUNT(*) FROM local_tracks')}")
        print(f"artists with tags:   {q('SELECT COUNT(DISTINCT artist_key) FROM artist_tags')}")


if __name__ == "__main__":
    main()
