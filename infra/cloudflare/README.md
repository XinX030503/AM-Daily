# 用 Cloudflare Workers Cron 定时运行 AM 日推

GitHub Actions 原生 `schedule` 可能延迟创建运行。私有版曾遇到两次超过 4 小时的延迟，真正开始运行后，最新歌单约 2 分半就写好了。把定时触发交给 Cloudflare 后，Worker 到点调用 GitHub 的 `workflow_dispatch`，避开 GitHub 原生定时触发这段等待。选歌、归档和写入仍在 GitHub Actions 执行。执行器排队、模型响应和 Apple Music 写入都可能影响最终完成时间，两种定时服务也都无法保证准点。

每天只发一次 GitHub API 请求，Workers 免费版额度足够。无需域名或常开设备。GitHub Actions 和模型仍按各自的配额或计费规则运行。

## 部署到自己的私有仓库

1. 在私有仓库的默认分支部署 AM 日推，先完成一次真实更新，确认「今日推荐」已经写入且 `state.json` 已成功推送。
2. 在 GitHub 创建细粒度个人访问令牌，只授权这个私有仓库，设置仓库权限 **Actions → Read and write**。给令牌设置有效期，过期前在 Cloudflare 更新。
3. 复制 `wrangler.jsonc` 为已被 Git 忽略的 `wrangler.local.jsonc`。将 `GITHUB_REPOSITORY` 改为自己的 `OWNER/PRIVATE_REPO`，将 `GITHUB_REF` 改为私有仓库默认分支。可自定 Worker 名称。
4. 用 Node.js 和 npm 运行以下命令。在最后一步的提示中粘贴 GitHub 令牌，令牌只存为 Worker Secret。请把部署安排在远离触发时间的时段，留时间写入 Secret。Apple Music 和模型密钥继续保存在 GitHub Actions。

```sh
cd infra/cloudflare
npx wrangler@4 login
npx wrangler@4 deploy --config wrangler.local.jsonc
npx wrangler@4 secret put GITHUB_DISPATCH_TOKEN --config wrangler.local.jsonc
```

示例 Worker 每天 `21:15 UTC` 触发，即香港和北京时间次日 **05:15**、东京时间次日 **06:15**。GitHub 原生 `21:23 UTC` 定时入口保留，但默认关闭。请按自己的时区和想听到新歌单的时间调整 Worker cron。Cloudflare 保存 Cron 后可能需要最多 15 分钟传播。

Cloudflare 触发 `AM-Daily external schedule`，沿用原有定时更新逻辑，写入「今日推荐」并归档到「近7天日推」。两个入口串行执行，同一个业务日自动更新已经成功时，后到的任务跳过。原来的手动入口和快捷指令「刷新AM日推」仍只更新「今日推荐」。GitHub 原生定时默认关闭。将私有仓库变量 `ENABLE_DAILY_SCHEDULE` 设为 `true` 可启用原生定时；设为 `false` 可暂停 Cloudflare 外部定时调用。留空时 Cloudflare 定时照常工作，原生定时仍关闭。也可以在 Cloudflare 删除 Cron 来停止外部请求。

## 验证

在 Worker 的 Cron 记录或日志中确认 `workflow_dispatch_accepted`，然后到私有仓库的 Actions 找到 `AM-Daily external schedule`，确认歌单回读通过、最终状态已成功推送。如果当天 GitHub 原生定时先完成，随后出现同日跳过属于预期。Worker 接受记录只表明 GitHub 接受了请求，不能代表歌单已经更新。

## English setup

GitHub can delay creating a run from its native schedule. The Cloudflare Worker submits a dispatch request directly, removing that source of delay. Runner availability, model response time and Apple Music writes still affect completion. One request per day fits the Workers Free plan. No public endpoint or domain is needed.

1. Set up AM-Daily in a private repository and complete one verified playlist update with a successful state push.
2. Create a GitHub fine-grained personal access token scoped to that private repository with **Actions → Read and write**.
3. Copy `wrangler.jsonc` to the ignored `wrangler.local.jsonc`. Set `GITHUB_REPOSITORY` to your own `OWNER/PRIVATE_REPO` and `GITHUB_REF` to its default branch.
4. Run the commands above away from the scheduled time. Enter the GitHub token when prompted by `secret put`. Keep Apple Music and model credentials in GitHub Actions Secrets.

The sample Cron runs at **21:15 UTC**, before the existing **21:23 UTC** GitHub schedule. The native schedule is preserved but off by default. Set `ENABLE_DAILY_SCHEDULE=true` to enable it. Cloudflare-triggered runs work while the variable is unset, and `ENABLE_DAILY_SCHEDULE=false` pauses those external runs. Both automated entries share the rotation logic, concurrency group and same-day completion check. Manual refresh leaves playlist history alone. Cron changes can take up to 15 minutes to propagate.

Check the Worker log for `workflow_dispatch_accepted`, then confirm playlist readback and the state push in the **AM-Daily external schedule** run. A successful dispatch alone only confirms that GitHub accepted the request.

- [Cloudflare Cron Triggers](https://developers.cloudflare.com/workers/configuration/cron-triggers/)
- [Cloudflare Workers pricing](https://developers.cloudflare.com/workers/platform/pricing/)
- [GitHub schedule limitations](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)
- [GitHub workflow dispatch API](https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event)
