# Apple Music adapter

[`daily_dj_adapter.py`](daily_dj_adapter.py) connects the pipeline to Apple Music with your own web session. On GitHub Actions, add `APPLE_USER_TOKEN`, `TODAY_PLAYLIST_ID`, `HISTORY_PLAYLIST_ID` and `LLM_API_KEY` to your private repository's Actions Secrets. For local use, put the values in the ignored `.env`. Follow the [deployment guide](GUIDE.zh-CN.md) to find the session token and both library playlist IDs.

The adapter discovers the developer token from Apple Music's public web assets and keeps it in memory for the process. It sends the user token only to the Apple Music API host and does not follow redirects on requests that carry credentials. It does not print tokens, HTTP response bodies, or request headers. If the web API returns 401, update `APPLE_USER_TOKEN` from your own signed-in browser and run a dry-run again.

Use your own subscribed account and two separate personal library playlists. The web endpoints used for removing tracks and updating descriptions can change independently of the [official Apple Music API](https://developer.apple.com/documentation/applemusicapi). Test on empty playlists before enabling the schedule. A dry-run can verify account access, playlist IDs and catalog lookup. It makes no write requests.

## Custom integration

If you prefer a different authorized integration, replace `daily_dj_adapter.py` with a compatible module and add its dependencies to `requirements.txt`. The loader calls `create_adapter(*, storefront: str)` and expects a context manager whose entered object implements `AppleAdapter` in `daily_dj.py`. Import the shared data classes and exceptions from `daily_dj`. The factory and context manager must never mutate playlists by themselves. Map any new credential names to your private repository's Actions Secrets in the job-level `env`.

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
