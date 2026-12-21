# Apple Music Daily DJ · Playlist Rotation

A GitHub Actions template for daily recommendations and two-playlist rotation. It checks picks against your Apple Music storefront, archives the previous selection, confirms new tracks before removing old ones, and uses listener feedback to shape future picks.

**[Use this template · 一键创建私有副本](https://github.com/XinX030503/apple-music-daily-dj-template/generate)**

## Deploy to a private repository

**[中文部署指南与空白填写表](GUIDE.zh-CN.md#3-部署填写表)** · [完整部署步骤](GUIDE.zh-CN.md)

1. Create a private repository from this template.
2. Create two personal Apple Music library playlists, 「今日推荐」 and 「近7天日推」. The bundled web adapter uses your Apple Music session token.
3. Set `APPLE_USER_TOKEN`, `TODAY_PLAYLIST_ID`, `HISTORY_PLAYLIST_ID` and `LLM_API_KEY` under **Settings → Secrets and variables → Actions** in your private repository. The [Chinese guide](GUIDE.zh-CN.md#2-取得网页-token-和两个歌单-id) shows how to find the Apple Music values.
4. Open **Actions → Apple Music Daily DJ → Run workflow** and leave `dry_run` checked. After reviewing the results and turning off automatic library additions, run once with `dry_run` unchecked. Enable the schedule after verifying rotation.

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
