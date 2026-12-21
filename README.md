# Apple Music Daily DJ · Playlist Rotation

A GitHub Actions template for daily recommendations and two-playlist rotation. It checks picks against your Apple Music storefront, archives the previous selection, confirms new tracks before removing old ones, and uses listener feedback to shape future picks.

## Deploy to a private repository

**[中文部署指南与空白填写表](GUIDE.zh-CN.md#3-部署填写表)** · [完整部署步骤](GUIDE.zh-CN.md)

1. Create a private repository from this template.
2. Supply an authorized Apple Music adapter and create two library playlists. See the [Apple adapter contract](APPLE-ADAPTER.md).
3. Configure Secrets in your private repository under **Settings → Secrets and variables → Actions**. The guide gives the GitHub location for each field.
4. Open **Actions → Apple Music Daily DJ → Run workflow** and leave `dry_run` checked. After reviewing the results and turning off automatic library additions, run once with `dry_run` unchecked. Enable the schedule after verifying rotation.

The template defaults to the Japanese storefront (`jp`) and the configured model name `gemini-4-helium`. Check model access with your provider. Live operation requires your own adapter and credentials. The repository starts with an empty `state.json`. Keep the populated file and its Git history in your private repository.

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
