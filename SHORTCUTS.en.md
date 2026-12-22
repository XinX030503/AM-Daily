# AM-Daily Refresh for iPhone

English · [简体中文](SHORTCUTS.zh-CN.md)

First, [verify your AM-Daily deployment](GUIDE.en.md#4-verify-your-first-deployment) in your own private repository.

## Add from iCloud

**[Add AM-Daily Refresh (iCloud)](https://www.icloud.com/shortcuts/661b9eba70c24640b983a29f13f4ea1f)**

1. Open the link on your iPhone and follow the prompt to add the shortcut.
2. In the Shortcuts app, tap **⋯** on the **AM-Daily Refresh** tile. Expand the first **Get Contents of URL** action and fill in these three settings.

| What you need | Where to find it | Where to enter it |
| --- | --- | --- |
| Private repository owner and name | Take `OWNER/REPO` from `github.com/OWNER/REPO`, such as `my-account/music-daily`. The owner can be a person or an organization. | **Get Contents of URL → URL field**. Replace `OWNER/REPO` in `/repos/OWNER/REPO/` and leave the rest of the URL as it is. |
| Private repository default branch | Check the branch shown by default on your private repository's **Code** tab, such as `main` or `rotation`. | **Get Contents of URL → Request Body → `ref`**. The template uses `main`. Keep it if your default branch is `main`. |
| GitHub fine-grained PAT | [Create one](#create-a-github-access-token) for your private repository. | **Get Contents of URL → Headers → `Authorization`**. Replace the placeholder in `Bearer PASTE_YOUR_GITHUB_PAT_HERE` with your token. Keep `Bearer` and the space after it. |

Tap **Done** when you finish. From then on, tap **AM-Daily Refresh** to submit a run. The shortcut keeps the token, so you only need to edit it when you renew or replace it. If iOS asks for network access on the first run, check that the destination is `api.github.com`.

**Keep any copy that contains a real token private.** The token is visible in the editor and included if you share or export that copy. Keep it out of shared shortcuts, files, and screenshots.

## Run and verify

The template defaults to a live refresh (`dry_run=False`, `force=True`). A notification means GitHub created the run. Check **Actions → AM-Daily** in your private repository for the result, then check Apple Music after the run succeeds.

For a read-only test, set `dry_run=True` and `force=False` under **Get Contents of URL → Request Body → `inputs`**. After the test succeeds in Actions, restore `dry_run=False` and `force=True`.

Manual refreshes update the daily playlist identified by `TODAY_PLAYLIST_ID`. Scheduled runs update the archive identified by `HISTORY_PLAYLIST_ID`. You can name both playlists however you like. Keep the playlist IDs, Apple Music token, and model API key in your private repository's Actions Secrets.

## Create a GitHub access token

On GitHub, go to **Profile picture → Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.

1. For **Resource owner**, select the account or organization that owns your private repository, and set an expiry.
2. Under **Repository access**, choose **Only select repositories** and select your private AM-Daily repository.
3. Under **Repository permissions**, set **Actions** to **Read and write**. Generate the token and enter it in `Authorization` in your personal copy. An organization may require administrator approval.

See GitHub's [token management guide](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens).

## Build the same shortcut manually

1. Create a shortcut and add **Get Contents of URL**. Set **Method** to `POST` and enter the URL below. Replace `OWNER/REPO` as shown above.

   ```text
   https://api.github.com/repos/OWNER/REPO/actions/workflows/daily_dj.yml/dispatches
   ```

   | Header | Value |
   | --- | --- |
   | `Authorization` | `Bearer PASTE_YOUR_GITHUB_PAT_HERE`. Replace the placeholder in your own copy and keep the prefix. |
   | `Accept` | `application/vnd.github+json` |
   | `X-GitHub-Api-Version` | `2026-03-10` |

   Set **Request Body** to **JSON**. Add a **Text** field named `ref` with your default branch. Add a **Dictionary** named `inputs` with two **Boolean** fields, `dry_run` (`False`) and `force` (`True`).

2. Add **Get Dictionary Value**. Use the output of **Get Contents of URL** as its input and enter `workflow_run_id` as the key.
3. Add an **If** action and check whether the dictionary value **has any value**. In the **If** branch, add **Show Notification** to confirm submission. In the **Otherwise** branch, add **Show Alert** with a failure message followed by the output of **Get Contents of URL**. Keep **End If** at the bottom.
