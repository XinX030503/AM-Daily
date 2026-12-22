# AM-Daily Deployment Guide

English · [简体中文](GUIDE.zh-CN.md) · [Project home](README.md)

> **One-click deployment prompt**
>
> 1. Open the [English deployment prompt](DEPLOY-PROMPT.en.md) and copy the entire code block. Fill in any non-sensitive options you want to change, such as the repository name or storefront.
> 2. Paste it into an AI assistant with terminal or browser tools, such as an agent powered by a DeepSeek or OpenAI model. Sign in to GitHub and enter credentials directly in your private repository's **Actions Secrets** when prompted. A chat-only model can guide you through the same steps.
> 3. The default is to deploy and run a read-only check. To have the assistant perform the first live update after the check passes and let scheduled updates begin, confirm the two target playlists, turn off automatic library additions, and opt in to the live update in the prompt.

**This guide uses Japan (`jp`), the template's default Apple Music storefront.** The project does not detect your account region automatically. Leave `APPLE_STOREFRONT` unset for Japan. For another region, go to **Settings → Secrets and variables → Actions → Secrets → New repository secret** in your private repository and create `APPLE_STOREFRONT` with the code for your Apple Music account region. This setting determines which catalog the project searches and uses to verify tracks.

Common storefront codes include mainland China `cn`, Hong Kong `hk`, Taiwan `tw`, the United States `us`, and the United Kingdom `gb`.

The template includes a web adapter, recommendations, playlist rotation, and recovery. Create a private repository and add four required secrets to start a trial run.

**[Use this template · Create a private repository](https://github.com/XinX030503/AM-Daily/generate)**

## 1. Create a private repository

1. Sign in to GitHub and click **Use this template** above. You can also open the public repository and choose **Use this template → Create a new repository**.
2. Enter a repository name such as `AM-Daily`, select **Private**, and create the repository.
3. If you use the terminal, run `gh auth login` and select GitHub.com, HTTPS, and browser login. Accept the prompt to configure Git authentication. Creating and editing a repository through GitHub's website does not require a personal access token.

If the template link is unavailable, create an empty private repository without a README, license, or `.gitignore`. Then clone the template and push it to your new repository. Replace the sample remote with your own URL.

```sh
git clone https://github.com/XinX030503/AM-Daily.git AM-Daily
cd AM-Daily
git remote set-url origin https://github.com/YOUR-USERNAME/YOUR-PRIVATE-REPO.git
git push -u origin HEAD
```

Use **your private repository** for the rest of this guide. The workflow runs on its default branch. Its branch rules must let GitHub Actions push `state.json` using the workflow's `contents: write` permission.

## 2. Find the Apple Music token and playlist IDs

Sign in to [Apple Music on the web](https://music.apple.com/) with a subscribed account. Create two empty playlists in your personal library. Name them however you like. This guide uses **Daily Picks** for the latest recommendations and **Last 7 Days** for the archive. Assign the daily playlist's ID to `TODAY_PLAYLIST_ID` and the archive playlist's ID to `HISTORY_PLAYLIST_ID`.

1. **Open Network and close the Search sidebar.** In desktop Chrome or Edge, press **F12** and open **Network**. In the Network panel's own **Filter** box, enter `amp-api` or `domain:amp-api.music.apple.com`.
2. **Select a 200 request from the Name column.** Open a library playlist in Apple Music to generate requests. Click a **fetch/XHR** row with status **200**. It may have a `{}` icon.
3. **Copy `media-user-token` from Request Headers.** Select **Headers**, scroll down to **Request Headers**, and copy the full value after `media-user-token` or `Media-User-Token`. Paste only the value into `APPLE_USER_TOKEN`, excluding the header name, colon, quotes, and surrounding whitespace. Its length can vary.
4. **Clear the request list before opening each playlist.** Click **Clear** beside the Network recording dot, then open the playlist you chose for **daily picks**. Click the new 200 request named `p.…`. Under **Headers → General → Request URL**, copy the segment after `/v1/me/library/playlists/` up to the next `/` or `?`. Use it for `TODAY_PLAYLIST_ID`. Clear the list again, open your **archive playlist**, and repeat for `HISTORY_PLAYLIST_ID`. The two IDs must differ and both begin with `p.`. A share link containing `pl.u-…` will not work.

If a playlist opens without generating a request, keep Network open, switch pages, and reopen the playlist. You can also refresh its page. Start with fresh state if you change Apple accounts. Keep tokens, full headers, and Network exports out of chat, screenshots, and Git commits.

**Editing playlist details preserves the ID.** Changing an existing playlist’s title or description keeps its `p.` library ID, so `TODAY_PLAYLIST_ID` and `HISTORY_PLAYLIST_ID` can stay as they are. If you delete and recreate a playlist, get its new ID and update the corresponding secret, even if you reuse the old name. The next live update will regenerate the daily playlist description.

### Get a model API key

Create a key in [Google AI Studio](https://aistudio.google.com/apikey) and check that your project can call the default model, `gemini-4-helium`. If it is unavailable to your account, set `LLM_MODEL` to a model you can use. When switching providers, check the key, model name, and [OpenAI-compatible endpoint](https://ai.google.dev/gemini-api/docs/openai) together. Recommendation requests send some listening history and feedback to your model provider. Review its data handling and fees.

### Turn off automatic library additions before the first write

Follow the [device settings in the README](README.md#turn-off-automatic-library-additions) so playlist additions will not automatically add songs to your main library.

## 3. Setup checklist

The **Your value** column is intentionally empty. Enter the values directly in GitHub, and keep the filled checklist and credentials out of commits and chat.

- **Repository secret** means **Settings → Secrets and variables → Actions → Secrets → New repository secret** in your private repository.
- **Repository variable** means **Settings → Secrets and variables → Actions → Variables → New repository variable**.
- **Run form** means **Actions → AM-Daily → Run workflow**. Select the private repository's default branch.

| Field | Your value | Where in GitHub | What to enter |
| --- | --- | --- | --- |
| GitHub PAT | | Profile menu → Settings → Developer settings → Personal access tokens → Tokens (classic) | Leave blank for normal setup. Use `gh auth login` for the terminal. If your own deployment tool specifically requires a classic PAT, use the required `repo` and `workflow` scopes, choose a seven-day expiration, and revoke it after verification. |
| Repository name | | [Use this template](https://github.com/XinX030503/AM-Daily/generate) → Repository name | For example, `AM-Daily`. Select **Private**. |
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
| `APPLE_STOREFRONT` | Repository secret | Defaults to `jp` when unset. For other regions, enter your account's storefront code manually. See the examples at the start of this guide. |
| `LLM_BASE_URL` | Repository secret | `https://generativelanguage.googleapis.com/v1beta/openai/` |
| `LISTENER_PREFERENCES` | Repository secret | Unset. Add up to 2,000 characters about languages, arrangements, and styles you like or avoid. |
| `APP_TIMEZONE` | Repository variable | `Asia/Tokyo`. Determines the date used for recommendations and archiving. |
| `DAILY_TRACK_COUNT` | Repository variable | `20` |
| `HISTORY_RETENTION_DAYS` | Repository variable | `7` |
| `DEDUPE_DAYS` | Repository variable | `30` |
| `ARTIST_COOLDOWN_DAYS` | Repository variable | `0` (off). Set a positive integer to skip artists recommended within the preceding N calendar days. |
| `LLM_TEMPERATURE` | Repository variable | `0.85`. Use `none` for a model that does not accept temperature. |
| `ALLOW_INSTRUMENTAL` | Repository variable | `false`. Use `true` to allow instrumental and backing tracks. Covers, karaoke, TV Size, and music-box versions are still excluded. |

For local use, run `python scripts/configure.py` to create an ignored `.env` with non-secret values or copy [`.env.example`](.env.example). The helper preserves an existing `.env`. Local settings do not sync to Actions.

### Configure a backup model API

The primary API still uses `LLM_BASE_URL`, `LLM_API_KEY`, and `LLM_MODEL`. The primary and backup can use different providers. Both providers need to support OpenAI-compatible Chat Completions and the `json_object` response format.

Add all three entries under **Settings → Secrets and variables → Actions → Secrets** in your private repository.

| Secret | Value |
| --- | --- |
| `LLM_FALLBACK_BASE_URL` | Backup provider's base API URL, without the trailing `/chat/completions` |
| `LLM_FALLBACK_API_KEY` | Backup provider's API key |
| `LLM_FALLBACK_MODEL` | Model ID supported by the backup provider |

Leave all three unset to use only the primary API. Backup requests omit `temperature` by default. Set `LLM_FALLBACK_TEMPERATURE` under **Variables** to specify it. For local runs, use the same names in `.env`.

With a backup configured, each API retries temporary errors such as 429 and 503 at most once. If the primary call fails, the project tries the backup. Once the backup succeeds, it handles the rest of that run. The next run starts with the primary. Choose a backup provider you trust. It receives the listening history and feedback needed for recommendations when used, and may charge for the call. If both fail during track selection, the run reports an error and does not write a new recommendation without a valid update plan.

## 4. Verify your first deployment

1. **Start with a dry-run.** Open **Actions → AM-Daily → Run workflow** on the default branch. Keep `dry_run` checked and `force` unchecked. In **Run AM-Daily (dry-run)**, confirm that both playlists passed their read-only checks and the run reached the target track count (20 by default). A dry-run can consume model quota. It leaves the playlists and `state.json` unchanged and does not enable scheduled updates.
2. **Verify the first live write.** Confirm the IDs point to your test playlists and automatic library additions are off. Run again with `dry_run` unchecked and `force` still unchecked. Open Apple Music and check the daily playlist for the new tracks. In the Actions summary, confirm that the Apple write passed readback and that the final `state.json` was pushed to the default branch. If both playlists started empty, the archive will still be empty after this run.
3. **Check the first scheduled archive.** Once the first live write is verified and the final state is pushed, the next scheduled run can proceed automatically. No repository variable needs to be set to `true`. After the next scheduled run on a new business date, check that the Actions run was triggered by `schedule` and that the archive received the previous picks. A repeat run on the same business date skips an already completed update.
4. **Pause or resume as needed.** In **Settings → Secrets and variables → Actions → Variables**, set `ENABLE_DAILY_SCHEDULE` to `false` to pause, or delete it to restore automatic scheduling. Manual runs remain available while paused.

The default time is 21:23 UTC, 06:23 the following day in Tokyo and 05:23 the following day in Beijing and Hong Kong. GitHub may start scheduled runs late. `APP_TIMEZONE` changes the business date. To change the trigger time, edit `on.schedule` in the [workflow](.github/workflows/daily_dj.yml). Before the first successful live run, a scheduled event may appear in Actions and report that it skipped playlist updates.

If a live run stops because an append could not be confirmed, keep `pending_update` and the playlists as they are, and review the logs. You can resume a manual plan manually. A scheduled plan resumes on the next scheduled run. The workflow checks Apple Music first and does not resend right away. If tracks are still missing after 12 hours, the next resumed run resends them once. Leave the recovery plan and tracks in place while that readback is pending.

If the plan still cannot recover, check the playlists, then run the workflow manually with `dry_run` unchecked and `discard_pending` checked. This drops the stuck plan and builds a new one from the current playlist. Tracks waiting to be archived are kept for the next scheduled run. Locally, use `python daily_dj.py --discard-pending`.

`state.json` holds recommendation history, feedback, taste preferences, and recovery data. Older Git commits may still contain that information after you clear the current file. Keep the repository private and share the blank template.

## 5. Offline demo and everyday use

**Refresh on demand.** Open **Actions → AM-Daily → Run workflow**, select the default branch, uncheck `dry_run`, and check `force`. You can also follow the [iPhone Shortcuts setup guide](SHORTCUTS.en.md) for your private repository. Manual runs update only the daily playlist. Scheduled runs archive previous picks and remove expired tracks. If you refresh before the scheduled run, the previous day's picks are saved for that run to archive.

Existing private copies need to bring in the template update separately. Before upgrading, let the old workflow finish any pending plan and keep the private copy's own `state.json`.

Install Git and Python 3.12, then use the [README commands](README.md#try-it-offline). The demo uses two days of fictional playlists and temporary state. It needs no account or API quota. A `PASS` result confirms the selection, archiving, and taste profile stages worked.

Favoriting or adding a song to your library provides positive feedback. An explicit **Suggest Less** takes priority and filters the song out of future picks. Removing a track from the daily playlist is weaker feedback and can be reversed by favoriting the track or adding it to your library. A failed or inconclusive lookup does not turn a removal alone into a block.

### Edit the playlist prompt

1. In your private repository, open **Code** and select [`am_daily/prompts.py`](am_daily/prompts.py). Click the pencil icon to edit it.
2. Find [`build_system_prompt()`](am_daily/prompts.py) to change selection rules, language requirements, and playlist copy. Edit [`build_user_prompt()`](am_daily/prompts.py) to change the daily listening history, feedback, and exclusions sent to the model. Keep the expected JSON fields `theme`, `intro`, and `recommendations`.
3. Commit or merge the change to the default branch. Open **Actions → AM-Daily → Run workflow**, leave `dry_run` checked, and review the picks and track count.

For a simple preference such as “more City Pop with female vocals and fewer live versions,” add or update the `LISTENER_PREFERENCES` secret under **Settings → Secrets and variables → Actions → Secrets**. No code changes are needed.

| What to change | Project file or setting |
| --- | --- |
| Selection rules, languages, and copy | `build_system_prompt()` in [`am_daily/prompts.py`](am_daily/prompts.py) |
| Listening, feedback, deduplication and user preferences | `build_user_prompt()` in [`am_daily/prompts.py`](am_daily/prompts.py) |
| Selection ratios and top-up picks | `allocate_categories()` and `build_top_up_addendum()` in [`am_daily/prompts.py`](am_daily/prompts.py). Default ratio is 60/30/10. |
| Taste profile | `build_taste_profile_prompts()` in [`am_daily/feedback.py`](am_daily/feedback.py). The first summary needs five feedback entries, with another refresh after each 15 changes. |
| Model, storefront, and schedule | Section 3 and the workflow's `on.schedule` |

[Apple adapter notes](APPLE-ADAPTER.md) · [Open-source acknowledgements](ACKNOWLEDGEMENTS.md)
