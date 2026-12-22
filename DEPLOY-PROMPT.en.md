# AM-Daily one-click deployment prompt

[English deployment guide](GUIDE.en.md) · [简体中文](DEPLOY-PROMPT.zh-CN.md)

Copy the entire block below. Edit the repository owner, storefront, and other options if needed. Enter tokens and API keys in GitHub's secret fields.

```text
Deploy AM-Daily to my own private GitHub repository and verify that GitHub Actions can generate Apple
Music recommendations for me. Complete the steps your tools and permissions allow. Group any sign-in,
credential entry, or destination checks I must do myself. If you have only chat access, give me the steps
to follow and clearly identify what has not been executed.

My deployment choices

- GitHub owner and repository = leave blank to use my signed-in personal account and AM-Daily-Private. If
  that name already exists, check whether this deployment created it. Ask before reusing an existing
  deployment or unrelated repository, or choosing a different name.
- Apple Music storefront = jp. Use the code that matches my account. Other examples include cn, hk, tw,
  us, and gb.
- Recommendation model = leave blank to use the template's default. I can specify a provider, model ID,
  and OpenAI-compatible API base URL. This is the model Actions will call every day. It can differ from
  the assistant I use to deploy the project.
- Backup recommendation model = leave blank to disable. If I provide a backup provider and model, guide
  me through setting LLM_FALLBACK_BASE_URL, LLM_FALLBACK_MODEL, and LLM_FALLBACK_API_KEY as private
  repository secrets. The backup may be from a different provider. Both models must support
  OpenAI-compatible Chat Completions with JSON output. Apply the same credential handling as below.
- First run = read-only dry-run. If I change this line to “Live write. I have checked both target
  playlists and turned off automatic library additions,” I authorize one live run after a successful
  dry-run. Otherwise, stop after the dry-run.

1. Confirm the destination. Source template
   https://github.com/XinX030503/AM-Daily
   Read GUIDE.en.md and .github/workflows/daily_dj.yml on its default branch to verify the current
   options. Use my GitHub session and the Use this template button to create a private copy. With the
   CLI, check authentication with gh auth status, let me complete gh auth login if needed, and create the
   copy with gh repo create <OWNER>/<REPO> --private --template XinX030503/AM-Daily. Verify the copy is
   Private, discover its default branch, and confirm that Actions has .github/workflows/daily_dj.yml.
   Operate only on my private repository and preserve existing branch rules. A live run needs to push
   state to the default branch using the workflow's GITHUB_TOKEN. If repository policy blocks that, tell
   me what is blocked.

2. Help me prepare the credentials. Ask me to sign in to Apple Music on the web with a subscribed account
   and set up two empty library playlists, one for daily picks and one for the archive. I can name them
   however I like. Follow section 2 of the guide. In
   DevTools → Network, filter for amp-api and copy the media-user-token value from Headers → Request
   Headers in a 200 request. Open each playlist separately and get its p. ID from the Request URL after
   /v1/me/library/playlists/. Have me prepare my own API key with my chosen recommendation provider.
   Explain that a run may use API quota and sends some listening history and feedback to that provider.
   Use the bundled Apple Music adapter. It handles the web player's developer token.

3. Set up the private repository. Open Settings → Secrets and variables → Actions → Secrets → New
   repository secret and guide me through entering the four required secrets privately.
   - APPLE_USER_TOKEN = my media-user-token.
   - TODAY_PLAYLIST_ID = the p. ID for the daily playlist.
   - HISTORY_PLAYLIST_ID = the p. ID for the archive playlist, distinct from the daily playlist ID.
   - LLM_API_KEY = the key for the recommendation provider.
   Leave the storefront unset for Japan. For another region, add APPLE_STOREFRONT. When using a different
   model or provider, verify LLM_MODEL, LLM_BASE_URL, and the key against the provider's documentation.
   Omit the trailing /chat/completions from the base URL. Never request or reveal a PAT, user token, API
   key, full request headers, or playlist IDs in chat. Keep these values out of command-line arguments,
   logs, source files, and commits. Use GitHub's secret fields or a secure input tool provided by the
   environment. Then confirm the secret names only. Leave ENABLE_DAILY_SCHEDULE unset on a new repository
   and preserve any existing value on an existing repository.

4. Run and verify the dry-run. Once the four secrets are saved, open Actions → AM-Daily → Run workflow on
   the private repository's default branch with dry_run=true and force=false. The CLI equivalent is gh
   workflow run daily_dj.yml --repo <OWNER>/<REPO> --ref <DEFAULT_BRANCH> -f dry_run=true -f force=false.
   Capture the run ID or URL and wait for that run. If the CLI returns no link, identify the run using
   the workflow, default branch, workflow_dispatch event, and the dispatch time. In the actual Run
   AM-Daily (dry-run) step, verify both playlists passed their read-only checks, the valid track count
   shown as 拟写入曲目 reached the configured target (20 by default), and the run completed successfully. If
   there is a permissions, token, playlist, model, or quota error, explain what to fix and verify after
   the fix. A green status, a successful dispatch, or a skipped job alone does not establish that the
   check passed.

5. Follow my choice for the first live run. If I explicitly opted in above and the dry-run passed, run
   the same workflow on the same default branch with dry_run=false and force=false. Stop at the dry-run
   if I did not opt in, the playlist targets are unclear, or an update is already pending recovery. After
   a live run, verify that the Actions summary confirms Apple readback under Apple 写入 and a successful
   push of the final state.json under Git 状态. Ask me to check the daily playlist for new tracks in Apple
   Music. If both playlists started empty, the archive can be empty on day one. If the Apple write or the
   Git push cannot be confirmed, preserve pending_update, avoid clearing either playlist or forcing
   another run, and follow the guide's recovery instructions.

6. Verify scheduling and report the result. A verified live write plus a successful push of final state
   unlocks daily scheduled updates automatically. There is no need to set ENABLE_DAILY_SCHEDULE to true.
   If an existing value is false, report that scheduling is paused and leave it unchanged. The template's
   default cron is 21:23 UTC daily, or 05:23 the next day in Beijing and Hong Kong and 06:23 in Tokyo.
   Check the actual workflow for the configured time. If the next scheduled run has not happened yet, say
   so. Tell me to check the schedule event in Actions and verify that the archive gets the previous
   picks. Report the private repository URL, default branch, dry-run and live run links and results,
   verified scheduling status, and any remaining steps. Leave private listening data and credentials out
   of the report.
```
