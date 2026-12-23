# AM-Daily · Playlist Rotation

English · [简体中文](README.zh-CN.md)

AM-Daily is a GitHub Actions template that creates a daily playlist based on your listening habits. The scheduled run moves the previous day's picks into a rolling seven-day archive.

**[Use this template · Create a private repository](https://github.com/XinX030503/AM-Daily/generate)**

## How playlists are generated

1. The workflow builds a prompt from recent plays, heavy rotation, library additions, and feedback such as favorites and Suggest Less. You can also [add your own preferences or edit the prompt](GUIDE.en.md#edit-the-playlist-prompt).
2. The model proposes 30 candidates for the default 20-track playlist. The selection aims for 12 picks that match your taste, 6 that explore related styles, and 2 that venture further afield.
3. The workflow checks availability in your Apple Music storefront and filters duplicates and excluded tracks. It confirms the new tracks before removing the old ones. If too few candidates pass, it leaves both playlists unchanged.

To refresh on demand, open **Actions → AM-Daily → Run workflow**, uncheck `dry_run`, and check `force`. Manual runs update only the daily playlist. On iPhone, [add the shortcut directly from iCloud](https://www.icloud.com/shortcuts/661b9eba70c24640b983a29f13f4ea1f). Follow the [setup guide](SHORTCUTS.en.md) to enter your private repository, default branch, and GitHub token once, then refresh with a tap.

## Before deploying

### Turn off automatic library additions

Before the first live update, turn off the setting that automatically adds playlist tracks to your main music library. Use the Music settings on your device for this step.

- **iPhone or iPad** · Go to **Settings → Apps → Music** and turn off **Add Playlist Songs**. See Apple's instructions for [iPhone](https://support.apple.com/guide/iphone/iph21addc265/ios) and [iPad](https://support.apple.com/guide/ipad/ipad4c0b7c27/ipados).
- **Mac** · Go to **Music → Settings → Advanced** and turn off **Playlists** under **Add songs to Library when adding to**. See Apple's [Music settings guide](https://support.apple.com/guide/music/mus3a4e3959/mac).

### Create two playlists

Sign in to [Apple Music on the web](https://music.apple.com/) with an active subscription. Create two separate playlists in your personal library. You can leave both empty for the first run and name them however you like. AM-Daily uses each playlist's `p.` library ID to decide where to write.

| GitHub Actions secret | What goes there | Example name |
| --- | --- | --- |
| `TODAY_PLAYLIST_ID` | The `p.` ID of the playlist that receives the latest recommendations. | Daily Picks |
| `HISTORY_PLAYLIST_ID` | The distinct `p.` ID of the playlist where scheduled runs archive previous recommendations. | Last 7 Days |

Renaming an existing playlist or editing its description keeps the same ID. If you delete and recreate a playlist, get its new ID and update the corresponding secret.

## Deploy to a private repository

**[Deployment guide](GUIDE.en.md)** · [Blank setup checklist](GUIDE.en.md#3-setup-checklist) · [中文部署指南](GUIDE.zh-CN.md)

1. Create a private repository from this template.
2. Set `APPLE_USER_TOKEN`, `TODAY_PLAYLIST_ID`, `HISTORY_PLAYLIST_ID` and `LLM_API_KEY` under **Settings → Secrets and variables → Actions** in your private repository. The [deployment guide](GUIDE.en.md#2-find-the-apple-music-token-and-playlist-ids) shows how to find the Apple Music values.

## Verify your first deployment

1. Open **Actions → AM-Daily → Run workflow** on the default branch. Leave `dry_run` checked and `force` unchecked. Confirm that the logs show both playlists passed their read-only checks and the run reached the target track count.
2. With automatic library additions off, run again with `dry_run` unchecked. Confirm that the daily playlist has the new tracks, the run summary reports a successful Apple Music readback, and the final state was pushed to the default branch.
3. The native GitHub schedule is disabled by default. To enable it, set the repository variable `ENABLE_DAILY_SCHEDULE` to `true`, then check the archive after the next scheduled run.

GitHub's native schedule can start late. The optional [Cloudflare Workers Cron setup](infra/cloudflare/README.md#english-setup) can request the daily run earlier. Cloudflare runs when the variable is unset, setting it to `false` pauses Cloudflare-triggered rotations, and setting it to `true` enables the native GitHub schedule too.

The template defaults to the Japanese storefront (`jp`) and the configured model name `gemini-4-helium`. Check model access with your provider. The web adapter relies on Apple Music web endpoints, which may change. See [adapter notes](APPLE-ADAPTER.md) for limitations and custom integrations. The repository starts with an empty `state.json`. Keep the populated file and its Git history in your private repository.

## Try it offline

Requires Git and Python 3.12. The demo uses synthetic data and temporary state, so you can try it without an account or API key.

```sh
git clone https://github.com/XinX030503/AM-Daily.git AM-Daily
cd AM-Daily
python -m pip install -r requirements-dev.txt
python scripts/demo.py
python -m unittest discover -s tests
python -m ruff check
```

Use `python scripts/configure.py` for optional local setup. It creates an ignored `.env`, leaves credentials blank, and does not upload anything.

[Open-source acknowledgements](ACKNOWLEDGEMENTS.md)
