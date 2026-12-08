# Architecture

```
 SOURCES                      INGEST (landscape/sources/)        STORE (SQLite)        BUILD                    OUTPUT
 ─────────────────────────    ───────────────────────────        ──────────────        ─────                    ──────
 Last.fm API  ─────────────▶  lastfm.py   (incremental)   ─┐
   (Spotify + local plays)                                 ├──▶  plays           ─┐
 Spotify export JSON ──────▶  spotify.py  (optional)      ─┘                       │
 SoundCloud api-v2 ────────▶  soundcloud.py (likes/reposts) ──▶  signals          ├─▶ attribution.py ─▶ build.py ─▶ data/wrapped.json ─▶ your front end
 ~/Music, ~/Downloads ─────▶  local.py    (ID3 / filename) ───▶  local_tracks     │   (source + dedupe)  (stats)
 Last.fm artist tags ──────▶  lastfm.enrich_tags ─────────────▶  artist_tags     ─┘
 MusicBrainz artist tags ──▶  musicbrainz.enrich_tags (no key) ─▶  artist_tags + mb_checked
```

**Genres.** Each artist's tags come from `artist_tags`. Last.fm tags need an API key (`tags`). MusicBrainz tags need no key (`mb-tags`, or automatically in `all` when there's no Last.fm key). Tags listed in `NON_GENRE_TAGS` (`build.py`), such as "functional noise" or "female singer", are dropped before genre stats. The MusicBrainz lookup matches artists by exact name (score ≥ 90, aliases included), so artists with no confident match get no tags; `mb_checked` records each lookup so reruns skip them.

**Design rules**
- Every source adapter has *pure* `parse_*` functions, separate from network code, so it can be tested offline.
- Sync is incremental and the database is the cache. `build` makes no network calls and can be re-run any time.
- `wrapped.json` is the only contract with the front end. Its version is `schema_version`.

## Matching songs across sources (`normalize.py`)

Titles are folded into keys: lowercase, accents and punctuation removed, `feat.`/`prod.`/remaster tags dropped.
Leading track numbers and filenames cut off mid-bracket are also handled. For example, `36 Golden Girl (feat. Tyler, Th.mp3`,
`Golden Girl (feat. Tyler, The Creator)` and `Golden Girl` all become `golden girl`.
`(Snippet)` and `(Remix)` are kept on purpose, because they are different listens.

## Attribution (`attribution.py`)

Last.fm doesn't record which app a scrobble came from, so every scrobble gets a `source` and a reason:

| Check (in order) | source | attribution |
|---|---|---|
| Same song in Spotify export within ±10 min | `spotify` | `spotify_history_match` (Spotify row marked `duplicate_of`) |
| Artist and title both match one of your indexed local files (title alone is not enough) | `local` | `local_file` |
| You liked/reposted it on SoundCloud | `soundcloud` | `soundcloud_like` |
| Spotify export covers that date but has no match | `unknown` | `not_in_spotify_history` |
| None of the above | `spotify` if `SPOTIFY_SCROBBLES=true` | `default` |

Spotify-export plays with no matching scrobble are kept as their own listens (`spotify_history_only`).
A listen is any `plays` row where `duplicate_of IS NULL`.

**Known limits**
- Without the Spotify export, "Spotify" means "everything that isn't a known local file or SoundCloud like".
- Minutes are exact only for Spotify-export plays. Other plays use the local file's length, the SoundCloud duration, or `DEFAULT_TRACK_SECONDS`. `coverage.minutes_are_estimates` flags this.
- SoundCloud uses an unofficial API. If it breaks, the rest of the pipeline still runs.

## `wrapped.json` schema (v1)

All lists are sorted. Times are in `timezone`. `by_source` objects only include sources with at least one listen.

```jsonc
{
  "schema_version": 1, "generated_at": "ISO", "year": 2026, "timezone": "your IANA timezone",
  "user": { "lastfm": "your-lastfm-name", "soundcloud": "your-soundcloud-name" },
  "coverage": { "first_listen", "last_listen", "sources_present": ["local","soundcloud","spotify"],
                "attribution": { "<reason>": count }, "minutes_are_estimates": bool },
  "totals": { "listens", "minutes", "hours", "unique_artists", "unique_tracks", "unique_albums",
              "days_listened", "avg_listens_per_active_day" },

  "sources": {                       // keys: spotify | local | soundcloud | unknown
    "<source>": { "listens", "minutes", "share", "unique_artists",
                  "top_artists": [{ "name", "key", "listens" }], "top_tracks": [{ "title", "artist", "listens" }] },
    "soundcloud": { ...above, "likes_all_time", "reposts_all_time", "likes_this_year",
                    "top_liked_artists": [{ "name", "key", "likes" }], "recent_likes": [{ "title", "artist", "url" }],
                    "top_genres": ["..."] }
  },

  "top_artists": [{ "rank", "name", "key", "listens", "minutes", "share", "by_source": {"spotify": n, ...},
                    "tags": ["..."], "first_heard": "YYYY-MM-DD", "new_this_year": bool,
                    "top_track", "peak_month": { "month", "listens" } }],          // top 50
  "top_tracks":  [{ "rank", "title", "artist", "listens", "minutes", "by_source", "first_heard",
                    "peak_day": { "date", "listens" } }],                          // top 50
  "top_albums":  [{ "rank", "title", "artist", "listens", "by_source" }],          // top 25

  "genres": { "overall": [{ "tag", "share" }], "by_source": { "<source>": [{ "tag", "share" }] } },

  "time": {
    "by_hour": [24], "by_weekday": [7 /* Mon..Sun */], "heatmap": [[7][24]],
    "by_month": [{ "month", "listens", "minutes", "top_artist", "top_track" }],
    "biggest_day": { "date", "listens", "minutes", "top_track" },
    "longest_streak": { "days", "start", "end" },
    "night_owl_share": 0.0           // share of listens between midnight and 5am
  },

  "discovery": { "new_artists", "new_artist_listen_share",
                 "top_new_artists": [{ "name", "listens", "first_heard" }],
                 "longtime_favorites": [{ "name", "years": [2024, 2025, 2026], "listens" }] },

  "obsessions": { "on_repeat": { "title", "artist", "date", "listens" },      // most plays of one song in one day
                  "longest_session": { "start", "listens", "minutes", "main_artist", "main_artist_listens" },
                  "sessions" },                                               // session = gaps under 30 min

  "highlights": { "versatility": {score, distinct_genres, top_genre_share, coverage}, "most_listened_overall": {artist, song}, "most_listened_by_source": {src: {artist, song}},
                 "longest_song": {artist, song, minutes, basis}, "duality": [{a, b, contrast, shared_genres, a_only, b_only}] },   // automatic: far-apart genres among your top artists, unless pinned in artist_aliases.json
  "duos": [{ "rank", "artists": [name, name], "songs" }],       // top 15 artist pairs, counting distinct songs they share
  "overlap": { "spotify", "local", "soundcloud", "spotify_local", "spotify_soundcloud",
               "local_soundcloud", "all_three" },                             // artist counts, Venn-ready
  "exclusives": { "local_only": [names], "spotify_only": [names],
                  "soundcloud_only_never_played": [names] },                   // liked on SC, never played anywhere

  "landscape": {                     // the taste map: force-graph ready
    "nodes": [{ "id", "name", "listens", "primary_source", "source_mix", "tag", "new_this_year",
                "soundcloud_liked", "signal_only"?: true, "likes"?: n }],
    "edges": [{ "source": id, "target": id, "weight" }]                      // co-listened in the same session
  }
}
```

## Collabs and aliases (`artist_aliases.json`)

Collabs stay their own artist. "Lil Uzi Vert x Playboi Carti" is separate from "Lil Uzi Vert" in artist stats, so solo totals count only solo songs. `duos` is where collabs count: it pairs the artists credited on each song, from "A x B", "A and B", "A ft. B" in artist strings and from "feat." in titles, and counts distinct songs per pair. SoundCloud likes are included there too. `aliases` merges variant names (uploader accounts count too), `not_artists` drops titles or placeholders, and `duality` sets the pair compared in `highlights`. `keep_together` is unused now that collabs stay whole.

## Versatility

`versatility.score` is 0 to 100: how evenly your listening spreads across genres. Each listen splits its weight over its artist's genres, and the score is the spread's entropy relative to the most even spread possible. `coverage` shows the share of listens whose artist has genre data, so read the score alongside it.

## Duality and the soft-hard scale

Genre tags are grouped into broad families (`genre_families` in `artist_aliases.json`). Each family sits on a soft-to-hard scale (`soft_hard_scale`), and each artist's softness is the average of their families. Duality pairs are your most-listened artists with the biggest gap on that scale, with no artist in more than two pairs. Pin pairs in `duality_pairs` to override.

## Focus sources (`artist_aliases.json`)

`focus_sources` decides which listens drive duos and highlights. It's set to Spotify and local for now, so SoundCloud is parked: its data and matching are kept, and adding `soundcloud` back restores it. `album_duality` picks two [artist, album] pairs to compare; empty means the two most-played albums of the year.

## Mockup (`mockup/`, `landscape/mockup.py`)

`python -m landscape mockup` renders `mockup/wrapped.html` from `data/wrapped.json` plus the database.
`wrapped.json` stays the contract. The mockup only needs a few extra cuts (year-by-year totals, seasons,
local-only top five), which `mockup.view_data()` computes from the same plays and loader as `build.py`.

- `mockup/template.html` is the source of truth. It holds the cards and the `/*DATA*/null` placeholder.
- `mockup/wrapped.html` is the generated page. Scripts run in a browser.
- `mockup/wrapped_static.html` is the same cards pre-rendered by `mockup/render_static.js` (needs Node.js).
  Use it where scripts do not run.
- Both generated files are gitignored because they contain your listening data.

Adding a card means editing `template.html`. If it needs a new number, add it to `view_data()` (or to
`wrapped.json` with a `schema_version` bump, if the front end should get it too).

## Extending

- **New source** (Apple Music, YouTube Music export): add `sources/<name>.py` that writes `plays` rows with a new
  `origin`, then add a matching rule in `attribution.py`.
- **New stat**: add it in `build.py`, document it here, and bump `schema_version` if you rename or remove a field.
