# Build the AM-Daily refresh shortcut on iPhone

English · [简体中文](SHORTCUTS.zh-CN.md)

First, [verify your AM-Daily deployment](GUIDE.en.md#4-verify-your-first-deployment) in your own private repository.

## Import the shortcut

**[Download AM-Daily-Refresh.shortcut](https://github.com/XinX030503/AM-Daily/raw/refs/heads/rotation/shortcuts/AM-Daily-Refresh.shortcut)**

1. Download the file in Safari on your iPhone. Open the download, or open `AM-Daily-Refresh.shortcut` from Downloads in the Files app, and follow the Shortcuts prompts.
2. Enter your **private repository** as `OWNER/REPO` (for example, `my-account/music-daily`, without `https://github.com/`) and your **default branch** (for example, `main` or `rotation`). You can change either setting later in the first two **Text** actions.
3. Open the shortcut editor. In the third **Text** action, replace `PASTE_YOUR_GITHUB_PAT_HERE` with your [GitHub fine-grained PAT](#create-a-github-access-token), then tap **Done**. Enter only the token. Subsequent runs use the saved value. Edit it when you renew or replace your token. If iOS asks for network access on the first run, check that the destination is `api.github.com`.

**Keep any copy that contains a real token private.** The token is visible in the editor and included if you share or export that copy. Keep it out of iCloud sharing links, exported files, and screenshots.

The download defaults to a **live refresh of the daily playlist**. For a read-only test, set `dry_run` to `True` and `force` to `False` under **Get Contents of URL → Request Body → `inputs`**. A notification means GitHub created the run. Check **Actions → AM-Daily** in your private repository for the result.

## Build the shortcut manually

The manual steps below follow the order of the actions in the Shortcuts editor. Enter the repository URL directly in the **Get Contents of URL** action.

### The four details you need

| Your information | Where to find it | Where to enter it |
| --- | --- | --- |
| `OWNER` · Repository owner | The first part of `github.com/OWNER/REPO`, either your GitHub username or organization. | **Get Contents of URL → URL field**. Replace `OWNER` in `/repos/OWNER/REPO/`. |
| `REPO` · Private repository name | The second part of the same address, without `.git`. | **Get Contents of URL → URL field**. Replace `REPO` in the same address. |
| Default branch | The branch shown by default on the private repository's **Code** tab, such as `main` or `rotation`. | **Get Contents of URL → Request Body → `ref`**. Use the **Text** type. |
| GitHub fine-grained PAT | [Create the token](#create-a-github-access-token). | Enter it once in a **Text** action in your personal copy. Reference its output in **Get Contents of URL → Headers → `Authorization`**. |

Keep `APPLE_USER_TOKEN`, `TODAY_PLAYLIST_ID`, `HISTORY_PLAYLIST_ID`, and `LLM_API_KEY` in the private repository's **Actions Secrets**. The shortcut only sends a request to GitHub to start the run.

## Add the actions in order

### 1. Get Contents of URL

Create a shortcut named **Refresh AM-Daily** and add **Get Contents of URL**. Tap the blue URL field at the top of the action card. Paste this URL with your own `OWNER` and `REPO`.

```text
https://api.github.com/repos/OWNER/REPO/actions/workflows/daily_dj.yml/dispatches
```

Expand the action, set **Method** to `POST`, and add these three **Headers**.

| Key | Value |
| --- | --- |
| `Accept` | `application/vnd.github+json` |
| `X-GitHub-Api-Version` | `2026-03-10` |
| `Authorization` | `Bearer ` followed by the **Text** action's output |

Insert a **Text** action above the request and paste the token into that action in your personal copy. In the `Authorization` value, type `Bearer` and a space, then use **Select Variable** to insert the Text action's output.

Set **Request Body** to `JSON`. Add `ref` as **Text** and `inputs` as a **Dictionary** at the top level. Open `inputs` and add two **Boolean** fields.

| Location | First read-only test | Everyday refresh |
| --- | --- | --- |
| `ref` | Your private repository's default branch | Same branch |
| `inputs → dry_run` | `True` | `False` |
| `inputs → force` | `False` | `True` |

Keep `daily_dj.yml`, the header names, and the two `inputs` field names as shown if you use the project template. See Apple's [Shortcuts API guide](https://support.apple.com/guide/shortcuts/apd58d46713f/ios).

### 2. Get the `workflow_run_id` dictionary value

Add **Get Dictionary Value** below the request. Select the **Get Contents of URL** output as its input and enter `workflow_run_id` as the key. Shortcuts may label the variable with a shortened blue URL. Select the output with the green action icon and leave the URL itself in the first action.

### 3. If the dictionary value has any value

Add **If**. Select the **Dictionary Value** from the previous action and set the condition to **has any value**. Put each action inside its branch.

| Location | Action | Suggested text |
| --- | --- | --- |
| Under **If** | **Show Notification** | AM-Daily refresh submitted. Check the daily playlist in Apple Music when the run finishes. |
| Under **Otherwise** | **Show Alert** | GitHub returned no run ID. Check Actions in your private repository for a run. |

To include the GitHub response in the alert as in the original shortcut, insert the **Get Contents of URL** output after the alert text. Keep **End If** at the bottom. A network error can stop **Get Contents of URL** before the alert. Check **Actions → AM-Daily** in your private repository before retrying.

## Test before switching to live refreshes

1. Run the shortcut with the read-only settings (`dry_run=True`, `force=False`). If iOS asks for network access, check that the domain is `api.github.com`.
2. Open **Actions → AM-Daily** in your private repository. Wait for this run to finish and check **Run AM-Daily (dry-run)** in the logs. A `workflow_run_id` confirms GitHub created the run. The dry-run leaves both playlists unchanged.
3. After the test passes, set `dry_run=False` and `force=True` under **Get Contents of URL → Request Body → `inputs`**. Live manual refreshes replace the picks in `TODAY_PLAYLIST_ID`. Scheduled runs manage the archive in `HISTORY_PLAYLIST_ID`.

## Create a GitHub access token

On GitHub, go to **Profile picture → Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.

1. For **Resource owner**, select the account or organization that owns your private repository. Choose a short expiry.
2. Under **Repository access**, choose **Only select repositories** and select your private AM-Daily repository.
3. Under **Repository permissions**, set **Actions** to **Read and write**. Generate the token and save it in your password manager. An organization may require administrator approval.

See GitHub's [token management guide](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens) and [workflow dispatch reference](https://docs.github.com/en/rest/actions/workflows?apiVersion=2026-03-10#create-a-workflow-dispatch-event).

To create a public iCloud link, add a fresh copy of the published download. Leave `OWNER/REPO`, the sample branch `main`, and `PASTE_YOUR_GITHUB_PAT_HERE` in place. There is no need to run it. Select **Share → Copy iCloud Link**. If a shared copy contained a real token, revoke it on GitHub and [stop sharing the original shortcut](https://support.apple.com/guide/shortcuts/share-shortcuts-apdf01f8c054/ios).
