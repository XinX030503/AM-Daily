# Apple adapter contract

To use real playlists, supply a trusted, independently authorized `daily_dj_adapter.py` at the repository root. Add any adapter dependencies to `requirements.txt`. The loader calls `create_adapter(*, storefront: str)` and expects a context manager whose entered object implements `AppleAdapter` in `daily_dj.py`. Import the shared data classes and exceptions from `daily_dj`. The factory and context manager must never mutate playlists by themselves. There is no MusicKit SDK dependency.

## Authorization and playlist IDs

Authenticate your own subscribed Apple Music account using an authorized integration. Keep the credentials in your ignored `.env` and in private GitHub Actions Secrets. The adapter owns credential names and must not print them. If you need secrets in Actions, map each exact name in the job-level `env` of `.github/workflows/daily_dj.yml`.

Create two **separate personal library playlists** in Apple Music, for example “Daily DJ” and “Daily DJ Archive”. List your library playlists with the authorized integration. The official Apple Music API documents [Get All Library Playlists](https://developer.apple.com/documentation/applemusicapi/get-all-library-playlists). Match each playlist by name and copy the corresponding resource `id` starting with `p.`. A public share URL or a `pl.u-` ID is unsuitable. Renaming a playlist normally leaves its ID intact. Recreating it requires a fresh lookup. Confirm that the adapter can read both playlists on the intended account before attempting a live run.

The official API documents reading library playlists and [adding tracks](https://developer.apple.com/documentation/applemusicapi/add-tracks-to-a-library-playlist). Verify which operations your integration is actually authorized to perform. Rotation requires all the operations below, including removal and updating the description. A connector supporting only reads or appends cannot provide full private-edition parity. The package does not provide authorization, collect browser tokens, or offer an out-of-the-box path to live rotation.

## Required behavior

| Operation | Contract |
| --- | --- |
| `get_listening_profile` | Read recent plays and heavy rotation. Return a `ListeningProfile`. |
| `search_song`, `search_artists` | Search the configured storefront. Return catalog results from that region. |
| `get_song_ratings` | Return ratings keyed by catalog ID. Raise when a query is unavailable or incomplete. A missing key after a successful, complete query means no rating. |
| `check_library_presence` | Return `True`, `False`, or `None` per catalog ID. Unknown/missing entries must never become `False`. |
| `get_recently_added`, `library_item_exists` | Read recent additions and independently check a library item by ID. An unavailable check must raise. |
| `get_library_playlist_tracks` | Return the entire playlist in authoritative order with both library and catalog IDs. For a failed page, repeated page cursor or malformed/incomplete result, raise `AppleMusicError`. |
| `add_tracks_to_playlist` | Append catalog IDs in order. Honor `max_attempts=1`; never silently retry a request that may have reached the server. |
| `remove_tracks_from_playlist` | Remove the specified library song IDs only. Honor `max_attempts=1`. |
| `update_playlist_description` | Set the supplied description or raise on failure. |

Use `AppleWriteError("request was rejected before writing", may_have_written=False)` only if you can establish that the request made no change. Timeouts, partial writes and uncertain outcomes require `may_have_written=True` or an exception the core will treat as uncertain. An adapter must never return success for unsupported mutations. Register any secret values with `daily_dj.register_secret` before using them and keep raw HTTP headers or bodies out of logs.

Before enabling a schedule, run the adapter against two disposable playlists. Confirm complete readback, preserved ordering, no duplicate writes after a failed readback, and safe recovery from a pending plan. Running `scripts/demo.py` verifies the pipeline with synthetic data only.
