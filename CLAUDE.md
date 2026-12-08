# music-landscape: notes for Claude Code

A Wrapped-style pipeline. It merges local music files, SoundCloud likes and reposts, Last.fm scrobbles and an
optional Spotify extended streaming history into `data/wrapped.json`. The data layer is the core. The mockup
in `mockup/` is an example front end, and you can replace it.

Read `ARCHITECTURE.md` first. It covers the flow, the attribution rules and the `wrapped.json` schema, which is
the contract with any front end.

## Rules
- Keep `parse_*` functions free of network code, and keep `python -m pytest -q` passing.
- Changing or removing a field in `wrapped.json` means bumping `schema_version` and updating `ARCHITECTURE.md`.
- Never commit `.env`, `user_rules.json`, `data/*.db`, `data/wrapped.json` or the generated `mockup/wrapped*.html`.
  They contain personal listening data or secrets.
- Personal matching rules (nicknames, uploader names, duality pairs) belong in `user_rules.json`, not in
  `landscape/artist_aliases.json`, which holds shared defaults only.
- Build output must be deterministic. When sorting by a count, add a key as a tie-breaker.
