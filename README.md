# Apple Music Daily DJ · Playlist Rotation

English · [简体中文](README.zh-CN.md)

A GitHub Actions template for daily recommendations and two-playlist rotation. It checks picks against your Apple Music storefront, archives the previous selection, confirms new tracks before removing old ones, and uses listener feedback to shape future picks.

**[Use this template · Create a private repository](https://github.com/XinX030503/apple-music-daily-dj-template/generate)**

## Deploy to a private repository

**[Deployment guide](GUIDE.en.md)** · [Blank setup checklist](GUIDE.en.md#3-setup-checklist) · [中文部署指南](GUIDE.zh-CN.md)

1. Create a private repository from this template.
2. Create two personal Apple Music library playlists, 「今日推荐」 and 「近7天日推」. The bundled web adapter uses your Apple Music session token.
3. Set `APPLE_USER_TOKEN`, `TODAY_PLAYLIST_ID`, `HISTORY_PLAYLIST_ID` and `LLM_API_KEY` under **Settings → Secrets and variables → Actions** in your private repository. The [deployment guide](GUIDE.en.md#2-find-the-apple-music-token-and-playlist-ids) shows how to find the Apple Music values.
## Verify your first deployment

1. Open **Actions → Apple Music Daily DJ → Run workflow** on the default branch. Leave `dry_run` checked and `force` unchecked. Confirm that the logs show both playlists passed their read-only checks and the run reached the target track count.
2. Turn off automatic library additions and run again with `dry_run` unchecked. Confirm that the daily playlist has the new tracks, the run summary reports a successful Apple Music readback, and the final state was pushed to the default branch.
3. The next scheduled run can now proceed automatically. Check the archive the next day to confirm it contains the previous picks. To pause scheduled updates, set the optional repository variable `ENABLE_DAILY_SCHEDULE` to `false`.

The template defaults to the Japanese storefront (`jp`) and the configured model name `gemini-4-helium`. Check model access with your provider. The web adapter relies on Apple Music web endpoints, which may change. See [adapter notes](APPLE-ADAPTER.md) for limitations and custom integrations. The repository starts with an empty `state.json`. Keep the populated file and its Git history in your private repository.

## Try it offline

Requires Git and Python 3.12. The demo uses synthetic data and temporary state, so you can try it without an account or API key.

```sh
git clone https://github.com/XinX030503/apple-music-daily-dj-template.git apple-music-daily-dj
cd apple-music-daily-dj
python -m pip install -r requirements.txt
python scripts/demo.py
python -m unittest discover -s tests
```

Use `python scripts/configure.py` for optional local setup. It creates an ignored `.env`, leaves credentials blank, and does not upload anything.

[Open-source acknowledgements](ACKNOWLEDGEMENTS.md)
