# Refresh AM-Daily from an iPhone

English · [简体中文](SHORTCUTS.zh-CN.md)

The shortcut starts AM-Daily in your own GitHub repository. A live manual refresh generates new picks for the playlist set in `TODAY_PLAYLIST_ID`, even if it already ran today. Scheduled runs maintain the archive set in `HISTORY_PLAYLIST_ID`. Complete the [first deployment checks](GUIDE.en.md#4-verify-your-first-deployment) in your **private repository** before setting up the shortcut.

## 1. Get your repository details and access token

| Setting | What to use |
| --- | --- |
| `OWNER` | The GitHub account or organization that owns your private copy. |
| `REPO` | The name of your private repository, without `.git`. |
| `ref` | The branch shown when you first open **Code** from your private repository's homepage. It may be `main`, `rotation`, or a custom name. |
| `daily_dj.yml` | The workflow filename. Keep this value if you use the template workflow. |

On GitHub, go to **Profile picture → Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**. Create a token just for the shortcut.

1. For **Resource owner**, pick the account or organization that owns the private repository. Choose a short expiry.
2. Under **Repository access**, choose **Only select repositories** and select your AM-Daily private repository.
3. Under **Repository permissions**, grant **Actions → Read and write**. Generate the token and store it in your password manager. An organization may require an administrator to approve the token.

The token authorizes the request to start the workflow. Keep your Apple Music credentials, playlist IDs, and model API key in your repository's Actions Secrets. See GitHub's guides to [managing access tokens](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens) and [dispatching a workflow](https://docs.github.com/en/rest/actions/workflows?apiVersion=2026-03-10#create-a-workflow-dispatch-event).

## 2. Set up the request in Shortcuts

1. Create a shortcut named **Refresh AM-Daily**. Add **Ask for Input**, choose **Text**, and use a prompt such as “Paste your GitHub access token.” Leave the default answer blank. Paste the token from your password manager when the shortcut runs.
2. Add a **URL** action with the address below. Replace `OWNER` and `REPO` with your own values. Add **Get Contents of URL**, select the output of the preceding **URL** action, expand the settings, and set the method to **POST**.

   ```text
   https://api.github.com/repos/OWNER/REPO/actions/workflows/daily_dj.yml/dispatches
   ```

3. Add these three **Headers**. For the last value, type `Bearer` followed by a space, then insert the output variable from **Ask for Input**.

   | Name | Value |
   | --- | --- |
   | `Accept` | `application/vnd.github+json` |
   | `X-GitHub-Api-Version` | `2026-03-10` |
   | `Authorization` | `Bearer [Ask for Input output variable]` |

4. Set **Request Body** to **JSON**. Add `ref` as a text field and `inputs` as a dictionary. Inside `inputs`, add `dry_run` and `force` as **Booleans**. Use the values below for the first run and replace `main` with your default branch.

   ```json
   {
     "ref": "main",
     "inputs": {
       "dry_run": true,
       "force": false
     }
   }
   ```

5. To open the run page automatically, add **Get Dictionary Value** for `html_url` from the **Get Contents of URL** output, then pass that value to **Open URLs**. You can also find the new run under **Actions → AM-Daily** in your private repository.

See Apple's [Shortcuts API guide](https://support.apple.com/guide/shortcuts/apd58d46713f/ios) for the POST and JSON request settings.

## 3. Test before switching to live refreshes

1. Run the shortcut. If iOS asks for network access, first check that the domain is `api.github.com`. Sign in to GitHub with an account that can view the private repository.
2. Wait for the run to finish. Check **Run AM-Daily (dry-run)** for both playlist checks and the validated track count. The dry-run calls the model and leaves both playlists and `state.json` unchanged.
3. After the dry-run passes, turn `dry_run` off (`false`) and `force` on (`true`). Run the shortcut again. Check the Actions summary for the confirmed Apple Music write and state push, then check the daily playlist in Apple Music.

**HTTP 200** means GitHub created the run. Check the finished run summary to confirm the playlist update. If the request times out or the result is unclear, check Actions for an existing run before retrying.

| Problem | What to check |
| --- | --- |
| `401` | Check whether the token expired or was revoked, and whether the correct input variable follows `Bearer`. |
| `403` or `404` | Check the repository address, workflow filename, token repository selection, **Actions: Read and write** permission, and any pending organization approval. |
| `422` or a skipped job | Check the default branch and the `inputs` dictionary, field names, and Boolean types. The template's playlist job only runs on the default branch of a private repository. |

## Adapt an existing shortcut or share a template

- **When adapting a shortcut**, replace its repository URL and `ref`. Remove any literal authorization value and insert the **Ask for Input** variable. Check any run-page action for a fixed link to the old repository. Test with the dry-run inputs before switching to live refreshes.
- **When sharing a template**, use repository placeholders, a blank token prompt, and the dry-run inputs. Keep private repository URLs and credentials out of the shared copy. To collect the repository and branch on import, put the branch in a separate **Text** action and pass its output to `ref`. Add an [import question](https://support.apple.com/guide/shortcuts/add-import-questions-to-shared-shortcuts-apdf330fd3a0/ios) for each of the **URL** and **Text** actions.
- **If a shared shortcut contained a token**, revoke it on GitHub first. Open the original iCloud link in Safari on your iPhone. Swipe down and tap **Open** at the top to go to Shortcuts. Tap the ellipsis at the top right and choose [Stop Sharing](https://support.apple.com/guide/shortcuts/share-shortcuts-apdf01f8c054/ios). Copies people already imported may retain the old value, so revoke the token to invalidate it.

To refresh without configuring a token on your iPhone, sign in to GitHub in Safari and use **Actions → AM-Daily → Run workflow** in your private repository.
