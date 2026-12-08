# music-landscape

A Wrapped that counts everything. It merges your **local music files**, **SoundCloud** likes and reposts,
and optionally **Last.fm** scrobbles and a **Spotify data export** into one `data/wrapped.json`. The front
end is yours to design. It only reads that one file.

Spotify Wrapped skips local files and everything you play off-platform. This doesn't.

Everything runs on your own computer. Your listening data only leaves it when you run a sync against
Last.fm or SoundCloud.

## Setup (once)

```bash
cd music-landscape
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Then edit `.env`:

- `TIMEZONE`: your timezone, e.g. `America/New_York`. Needed so each listen lands on the right day.
- `SOUNDCLOUD_USER`: your SoundCloud profile name (the part after `soundcloud.com/`). Optional.
- `LASTFM_USER`: your Last.fm username. Optional.
- `LASTFM_API_KEY`: a free key from https://www.last.fm/api/account/create. Optional. Without it, you can
  still use a CSV export (see below).
- `SPOTIFY_SCROBBLES`: `true` only if your Spotify account is linked to Last.fm.

Any source you leave blank is skipped. You don't need all of them.

Needs Python 3.11 or newer. Node.js is optional; it only adds the static copy of the mockup.

## Your matching rules (optional)

Some matching is personal: artist nicknames on SoundCloud, account names that map to an artist, or two
artists you want compared on genre. Put those in `user_rules.json` at the project root. It is git-ignored.
Start from the example:

```bash
cp user_rules.example.json user_rules.json
```

Shared defaults live in `landscape/artist_aliases.json`: genre families and the soft-to-hard scale.
`user_rules.json` is merged on top of them.

## Run

Everything at once:

```bash
python -m landscape all --year 2026 --local ~/Music      # sync what's configured, then build
```

Or step by step:

```bash
python -m landscape scan-local ~/Music                   # local files (add more folders if you have them)
python -m landscape sync-soundcloud                      # likes + reposts from your SoundCloud profile
python -m landscape import-lastfm-csv my-scrobbles.csv   # Last.fm history, no API key needed
python -m landscape sync-lastfm                          # Last.fm via API (needs LASTFM_API_KEY)
python -m landscape import-spotify ~/Downloads/my_spotify_data   # optional, see below
python -m landscape mb-tags                              # genre tags from MusicBrainz (no key needed)
python -m landscape build --year 2026                    # -> data/wrapped.json
python -m landscape mockup                               # -> mockup/wrapped.html (+ static copy if Node is installed)
python -m landscape status                               # what's in the database
python -m landscape inspect-export ~/Downloads/my-export.zip   # describe a data export before importing it
```

Use `--year` for the year you want. Re-running any step is safe: syncs only add what's new, and `build`
recomputes everything from the database.

### Getting a Last.fm CSV without an API key

Export your scrobbles as CSV from a third-party exporter such as https://lastfm.ghan.nl/export (enter your
Last.fm username, pick CSV), then run `import-lastfm-csv` on the file.

## Optional: Spotify export

Go to spotify.com/account/privacy and request **Extended streaming history**. It takes a few days. Import
it, and the pipeline will:
- match each Spotify listen to its Last.fm scrobble and count it once, not twice
- use real play lengths instead of estimates
- add any Spotify plays from before you linked Last.fm

## Optional: count SoundCloud plays

SoundCloud only exposes likes and reposts, not play history. If you install the
[Web Scrobbler](https://web-scrobbler.com) browser extension, SoundCloud plays go to Last.fm too.
Liked tracks are then attributed to SoundCloud automatically.

## Privacy

`data/` holds your listening history (`landscape.db`) and the output (`wrapped.json`). Both are
git-ignored. Don't share them unless you mean to. `.env` holds your API key and is git-ignored too.
`user_rules.json` and the generated `mockup/wrapped*.html` files are git-ignored for the same reason.

## Mockup

`python -m landscape mockup` fills `mockup/template.html` with your `wrapped.json` and writes
`mockup/wrapped.html`. Open it in a browser. It's a working example of a front end built on the data, and you
can change `template.html` to make your own cards. See `ARCHITECTURE.md`, "Mockup".

## Sample output

`data/sample-wrapped.json` is a **fake** output made from test data. You can start designing
against it before your real data is in.

## Tests

```bash
python -m pytest -q
```

See `ARCHITECTURE.md` for how attribution works and the full `wrapped.json` schema.

## Contributing

Issues and pull requests are welcome. Keep the `parse_*` functions free of network code, keep the tests
passing, and bump `schema_version` in `wrapped.json` whenever a field changes.

## License

MIT. See `LICENSE`.
