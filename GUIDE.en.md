# Apple Music Daily DJ Deployment Guide

English · [简体中文](GUIDE.zh-CN.md) · [Project home](README.md)

This guide uses the Japanese Apple Music storefront. The template includes a web adapter, recommendations, playlist rotation, and recovery. Create a private repository and add four required secrets to start a trial run.

**[Use this template · Create a private repository](https://github.com/XinX030503/apple-music-daily-dj-template/generate)**

## 1. Create a private repository

1. Sign in to GitHub and click **Use this template** above. You can also open the public repository and choose **Use this template → Create a new repository**.
2. Enter a repository name such as `apple-music-daily-dj`, select **Private**, and create the repository.
3. If you use the terminal, run `gh auth login` and select GitHub.com, HTTPS, and browser login. Accept the prompt to configure Git authentication. Creating and editing a repository through GitHub's website does not require a personal access token.

If the template link is unavailable, create an empty private repository without a README, license, or `.gitignore`. Then clone the template and push it to your new repository. Replace the sample remote with your own URL.

```sh
git clone https://github.com/XinX030503/apple-music-daily-dj-template.git apple-music-daily-dj
cd apple-music-daily-dj
git remote set-url origin https://github.com/YOUR-USERNAME/YOUR-PRIVATE-REPO.git
git push -u origin HEAD
```

Use **your private repository** for the rest of this guide. The workflow runs on its default branch. Its branch rules must let GitHub Actions push `state.json` using the workflow's `contents: write` permission.

## 2. Find the Apple Music token and playlist IDs

1. Sign in to [Apple Music on the web](https://music.apple.com/) and create two empty library playlists, **Daily Picks** and **Last 7 Days**.
2. Open **DevTools → Network** and filter for `amp-api`. Open a library playlist, then select a request with status **200**. In **Headers → Request Headers**, copy the `media-user-token` value into `APPLE_USER_TOKEN`.
3. Click **Network → Clear** before opening each target playlist. Select its new `p.` request and copy the `p.…` playlist ID after `/v1/me/library/playlists/` in **Headers → General → Request URL**. Use **Daily Picks** for `TODAY_PLAYLIST_ID` and **Last 7 Days** for `HISTORY_PLAYLIST_ID`.

### Get a model API key

Create a key in [Google AI Studio](https://aistudio.google.com/apikey) and check that your project can call the default model, `gemini-4-helium`. If it is unavailable to your account, set `LLM_MODEL` to a model you can use. When switching providers, check the key, model name, and [OpenAI-compatible endpoint](https://ai.google.dev/gemini-api/docs/openai) together. Recommendation requests send some listening history and feedback to your model provider. Review its data handling and fees.

### Turn off automatic library additions before the first write

Check the setting on devices that use the same library so playlist additions will not automatically add songs to your main library.

- **iPhone** · [Settings → Apps → Music](https://support.apple.com/guide/iphone/create-edit-and-delete-playlists-iph21addc265/ios), then turn off **Add Playlist Songs**.
- **Mac** · [Music → Settings → Advanced](https://support.apple.com/guide/music/change-advanced-settings-mus3a4e3959/mac), then turn off **Playlists** under **Add songs to Library when adding to**.

## 3. Setup checklist

The **Your value** column is intentionally empty. Enter the values directly in GitHub, and keep the filled checklist and credentials out of commits and chat.

- **Repository secret** means **Settings → Secrets and variables → Actions → Secrets → New repository secret** in your private repository.
- **Repository variable** means **Settings → Secrets and variables → Actions → Variables → New repository variable**.
- **Run form** means **Actions → Apple Music Daily DJ → Run workflow**. Select the private repository's default branch.

| Field | Your value | Where in GitHub | What to enter |
| --- | --- | --- | --- |
| GitHub PAT | | Profile menu → Settings → Developer settings → Personal access tokens → Tokens (classic) | Leave blank for normal setup. Use `gh auth login` for the terminal. If your own deployment tool specifically requires a classic PAT, use the required `repo` and `workflow` scopes, choose a seven-day expiration, and revoke it after verification. |
| Repository name | | [Use this template](https://github.com/XinX030503/apple-music-daily-dj-template/generate) → Repository name | For example, `apple-music-daily-dj`. Select **Private**. |
| `APPLE_USER_TOKEN` | | Repository secret → `APPLE_USER_TOKEN` | Required. Paste your own `media-user-token` from section 2. |
| `TODAY_PLAYLIST_ID` | | Repository secret → `TODAY_PLAYLIST_ID` | Required. The daily playlist's `p.` ID. |
| `HISTORY_PLAYLIST_ID` | | Repository secret → `HISTORY_PLAYLIST_ID` | Required. The archive playlist's distinct `p.` ID. |
| `LLM_API_KEY` | | Repository secret → `LLM_API_KEY` | Required. Your API key from AI Studio or another compatible provider. |
| `LLM_MODEL` | | Repository secret → `LLM_MODEL` | Optional. Leave unset for `gemini-4-helium`, or enter a model ID available to your account. |
| First live update | | Run form → `dry_run` | Start with the box checked. After a successful dry-run and disabling automatic library additions, start another run with it unchecked. |
| Daily schedule | | Repository variable → `ENABLE_DAILY_SCHEDULE` | Leave unset. Scheduled updates start automatically after the first verified live write and successful push of the final state. Set `false` to pause them. |

The workflow already reads the four required secrets. The bundled adapter loads the other credential it needs from Apple's public web assets. See the [Apple adapter notes](APPLE-ADAPTER.md) if the web API changes. If you used a temporary GitHub PAT, revoke it after deployment and testing. The workflow uses GitHub's built-in `GITHUB_TOKEN` for state commits.

### Other optional settings

| Setting | Where in GitHub | Default or meaning |
| --- | --- | --- |
| `APPLE_STOREFRONT` | Repository secret | `jp`. Choose the storefront of your Apple Music account. |
| `LLM_BASE_URL` | Repository secret | `https://generativelanguage.googleapis.com/v1beta/openai/` |
| `LISTENER_PREFERENCES` | Repository secret | Unset. Add up to 2,000 characters about languages, arrangements, and styles you like or avoid. |
| `APP_TIMEZONE` | Repository variable | `Asia/Tokyo`. Determines the date used for recommendations and archiving. |
| `DAILY_TRACK_COUNT` | Repository variable | `20` |
| `HISTORY_RETENTION_DAYS` | Repository variable | `7` |
| `DEDUPE_DAYS` | Repository variable | `30` |
| `LLM_TEMPERATURE` | Repository variable | `0.85`. Use `none` for a model that does not accept temperature. |
| `ALLOW_INSTRUMENTAL` | Repository variable | `false`. Use `true` to allow instrumental tracks. |

For local use, run `python scripts/configure.py` to create an ignored `.env` with non-secret values or copy [`.env.example`](.env.example). The helper preserves an existing `.env`. Local settings do not sync to Actions.

## 4. Verify your first deployment

1. **Start with a dry-run.** Open **Actions → Apple Music Daily DJ → Run workflow** on the default branch. Keep `dry_run` checked and `force` unchecked. In **Run daily DJ (dry-run)**, confirm that both playlists passed their read-only checks and the run reached the target track count (20 by default). A dry-run can consume model quota. It leaves the playlists and `state.json` unchanged and does not enable scheduled updates.
2. **Verify the first live write.** Confirm the IDs point to your test playlists and automatic library additions are off. Run again with `dry_run` unchecked and `force` still unchecked. Open Apple Music and check the daily playlist for the new tracks. In the Actions summary, confirm that the Apple write passed readback and that the final `state.json` was pushed to the default branch. If both playlists started empty, the archive will still be empty after this run.
3. **Check the first scheduled archive.** Once the first live write is verified and the final state is pushed, the next scheduled run can proceed automatically. No repository variable needs to be set to `true`. After the next scheduled run on a new business date, check that the Actions run was triggered by `schedule` and that the archive received the previous picks. A repeat run on the same business date skips an already completed update.
4. **Pause or resume as needed.** In **Settings → Secrets and variables → Actions → Variables**, set `ENABLE_DAILY_SCHEDULE` to `false` to pause, or delete it to restore automatic scheduling. Manual runs remain available while paused.

The default time is 21:23 UTC, 06:23 the following day in Tokyo and 05:23 the following day in Beijing and Hong Kong. GitHub may start scheduled runs late. `APP_TIMEZONE` changes the business date. To change the trigger time, edit `on.schedule` in the [workflow](.github/workflows/daily_dj.yml). Before the first successful live run, a scheduled event may appear in Actions and report that it skipped playlist updates.

If a live run stops because an append could not be confirmed, keep `pending_update` and the playlists as they are. Review the logs and run again in live mode. The workflow syncs the recovery plan from the default branch and checks Apple Music before sending another write. Do not clear the recovery plan or remove tracks while that readback is pending.

`state.json` holds recommendation history, feedback, taste preferences, and recovery data. Older Git commits may still contain that information after you clear the current file. Keep the repository private and share the blank template.

## 5. Offline demo and everyday use

Install Git and Python 3.12, then use the [README commands](README.md#try-it-offline). The demo uses two days of fictional playlists and temporary state. It needs no account or API quota. A `PASS` result confirms the selection, archiving, and taste profile stages worked.

Favoriting or adding a song to your library provides positive feedback. An explicit **Suggest Less** takes priority and filters the song out of future picks. Removing a track from the daily playlist is weaker feedback and can be reversed by favoriting the track or adding it to your library. A failed or inconclusive lookup does not turn a removal alone into a block.

### Edit the playlist prompt

1. In your private repository, open **Code** and select [`daily_dj.py`](daily_dj.py) at the repository root. Click the pencil icon to edit it.
2. Find [`build_system_prompt()`](daily_dj.py#L1536) to change selection rules, language requirements, and playlist copy. Edit [`build_user_prompt()`](daily_dj.py#L1637) to change the daily listening history, feedback, and exclusions sent to the model. Keep the expected JSON fields `theme`, `intro`, and `recommendations`.
3. Commit or merge the change to the default branch. Open **Actions → Apple Music Daily DJ → Run workflow**, leave `dry_run` checked, and review the picks and track count.

For a simple preference such as “more City Pop with female vocals and fewer live versions,” add or update the `LISTENER_PREFERENCES` secret under **Settings → Secrets and variables → Actions → Secrets**. No code changes are needed.

| What to change | Project file or setting |
| --- | --- |
| Selection rules, languages, and copy | `build_system_prompt()` in [`daily_dj.py`](daily_dj.py) |
| Listening, feedback, deduplication and user preferences | `build_user_prompt()` in [`daily_dj.py`](daily_dj.py) |
| Selection ratios and top-up picks | `allocate_categories()` and `build_top_up_addendum()` in [`daily_dj.py`](daily_dj.py). Default ratio is 60/30/10. |
| Taste profile | `build_taste_profile_prompts()` in [`daily_dj.py`](daily_dj.py). The first summary needs five feedback entries, with another refresh after each 15 changes. |
| Model, storefront, and schedule | Section 3 and the workflow's `on.schedule` |

[Apple adapter notes](APPLE-ADAPTER.md) · [Open-source acknowledgements](ACKNOWLEDGEMENTS.md)
