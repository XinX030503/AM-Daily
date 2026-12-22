# AM-Daily · Playlist Rotation

English · [简体中文](README.zh-CN.md)

AM-Daily is a GitHub Actions template that creates a daily playlist based on your listening habits. The scheduled run moves the previous day's picks into a rolling seven-day archive.

**[Use this template · Create a private repository](https://github.com/XinX030503/AM-Daily/generate)**

## How playlists are generated

1. The workflow builds a prompt from recent plays, heavy rotation, library additions, and feedback such as favorites and Suggest Less. You can also [add your own preferences or edit the prompt](GUIDE.en.md#edit-the-playlist-prompt).
2. The model proposes 30 candidates for the default 20-track playlist. The selection aims for 12 picks that match your taste, 6 that explore related styles, and 2 that venture further afield.
3. The workflow checks availability in your Apple Music storefront and filters duplicates and excluded tracks. It confirms the new tracks before removing the old ones. If too few candidates pass, it leaves both playlists unchanged.

To refresh on demand, open **Actions → AM-Daily → Run workflow**, uncheck `dry_run`, and check `force`. Manual runs update only the daily playlist. Existing shortcuts can keep their current inputs.

## Deploy to a private repository

**[Deployment guide](GUIDE.en.md)** · [Blank setup checklist](GUIDE.en.md#3-setup-checklist) · [中文部署指南](GUIDE.zh-CN.md)

1. Create a private repository from this template.
2. Create two personal Apple Music library playlists, 「今日推荐」 and 「近7天日推」. The bundled web adapter uses your Apple Music session token.
3. Set `APPLE_USER_TOKEN`, `TODAY_PLAYLIST_ID`, `HISTORY_PLAYLIST_ID` and `LLM_API_KEY` under **Settings → Secrets and variables → Actions** in your private repository. The [deployment guide](GUIDE.en.md#2-find-the-apple-music-token-and-playlist-ids) shows how to find the Apple Music values.

Editing an existing playlist’s title or description preserves its `p.` ID. If you delete and recreate the playlist, update its secret with the new ID.

## Verify your first deployment

1. Open **Actions → AM-Daily → Run workflow** on the default branch. Leave `dry_run` checked and `force` unchecked. Confirm that the logs show both playlists passed their read-only checks and the run reached the target track count.
2. Turn off automatic library additions and run again with `dry_run` unchecked. Confirm that the daily playlist has the new tracks, the run summary reports a successful Apple Music readback, and the final state was pushed to the default branch.
3. The next scheduled run can now proceed automatically. Check the archive the next day to confirm it contains the previous picks. To pause scheduled updates, set the optional repository variable `ENABLE_DAILY_SCHEDULE` to `false`.

The template defaults to the Japanese storefront (`jp`) and the configured model name `gemini-4-helium`. Check model access with your provider. The web adapter relies on Apple Music web endpoints, which may change. See [adapter notes](APPLE-ADAPTER.md) for limitations and custom integrations. The repository starts with an empty `state.json`. Keep the populated file and its Git history in your private repository.

## Try it offline

Requires Git and Python 3.12. The demo uses synthetic data and temporary state, so you can try it without an account or API key.

```sh
git clone https://github.com/XinX030503/AM-Daily.git AM-Daily
cd AM-Daily
python -m pip install -r requirements.txt
python scripts/demo.py
python -m unittest discover -s tests
```

Use `python scripts/configure.py` for optional local setup. It creates an ignored `.env`, leaves credentials blank, and does not upload anything.

[Open-source acknowledgements](ACKNOWLEDGEMENTS.md)
