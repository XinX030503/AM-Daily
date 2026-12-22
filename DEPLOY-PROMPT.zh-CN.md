# AM-Daily 一键部署提示词

[中文部署指南](GUIDE.zh-CN.md) · [English](DEPLOY-PROMPT.en.md)

复制下面代码块里的全文。仓库归属、地区等可以按需修改。请在 GitHub 的 Actions Secrets 中输入 Token 和 API Key。

```text
请帮我把 AM-Daily 部署到我自己的 GitHub 私有仓库，并验证 GitHub Actions 能为我的 Apple Music 生成推荐。
请完成你有权限执行的步骤。
需要我登录、在 GitHub 录入密钥或确认目标时，把需要我完成的操作一次列清楚。
聊天环境没有操作工具时，请提供我能照做的步骤，并标明哪些操作尚未执行。

我的部署选项

- GitHub 归属和仓库名 = 留空使用当前登录的个人账号和 AM-Daily-Private。
若同名仓库已存在，请先确认是否由本次部署创建。
对已有部署或其他项目，先询问是否复用或换名。
- Apple Music 地区 = jp。请按我的账号地区使用对应代码，例如 cn、hk、tw、us 或 gb。
- 日推模型 = 留空沿用模板的默认值。
我也可以指定自己的服务商、模型 ID 和 OpenAI 兼容 API 基础地址。
这是 Actions 每天调用的模型，可以和当前帮我部署的模型不同。
- 备用日推模型 = 留空表示关闭。若我指定备用供应商与模型，请指导我在私有仓库的 Secrets 中填写 LLM_FALLBACK_BASE_URL、LLM_FALLBACK_MODEL 和 LLM_FALLBACK_API_KEY。主备用可使用不同供应商，均需支持 OpenAI 兼容的 Chat Completions 和 JSON 输出。凭据按下面的方式保护。
- 首次运行 = 只读试跑。若我将本项改成「正式写入，我已确认两个目标歌单并关闭自动入库」，则授权在只读试跑通过后执行一次正式写入。其他情况下到只读试跑为止。

1. 确认部署目标。模板地址是 https://github.com/XinX030503/AM-Daily
先阅读模板默认分支上的 GUIDE.zh-CN.md 和 .github/workflows/daily_dj.yml，核对本段提示词中的设置与当前版本是否一致。
使用我的 GitHub 登录，在 Use this template 中创建私有副本。
终端可用 gh auth status 检查授权，需要登录时由我执行 gh auth login，可通过 gh repo create <OWNER>/<REPO> --private --template XinX030503/AM-Daily 创建。
创建后确认目标仓库确实是 Private，取得它自己的默认分支，确认 Actions 中有 .github/workflows/daily_dj.yml。
只操作这个私有仓库，保留原有分支规则。
正式运行需要允许工作流的 GITHUB_TOKEN 将状态提交推送到默认分支，如遇到策略阻止，请指出具体问题。

2. 指导我准备凭据。
   请一次告诉我要在 Apple Music 网页版登录有订阅的账号，并准备两个资料库空歌单，分别用作日推和历史归档。名称可以自定，例如「今日推荐」和「近7天日推」。
   按指南第 2 节，用开发者工具的 Network 筛选 amp-api。
   在已打开的 200 请求中，从 Headers → Request Headers 复制 media-user-token 的值。
   分别打开两个歌单，从对应请求的 Request URL 中找到 /v1/me/library/playlists/ 后的 p. 开头的 ID。
   然后在我选择的日推模型服务商处准备自己的 API Key。
   说明推荐生成可能消耗模型配额，并会把部分听歌记录和反馈发送给我选择的日推模型服务。
   沿用模板内置 Apple Music 适配器，浏览器开发者令牌由适配器处理。

3. 配置私有仓库。
   请打开目标仓库的 Settings → Secrets and variables → Actions → Secrets → New repository secret，指导我私下填写四个必填 Secret。
   - APPLE_USER_TOKEN = 自己的 media-user-token。
   - TODAY_PLAYLIST_ID = 日推歌单的 p. ID。
   - HISTORY_PLAYLIST_ID = 历史归档歌单的 p. ID，与日推歌单 ID 不同。
   - LLM_API_KEY = 日推模型服务商的 API Key。
   日区沿用默认值，其他地区添加 APPLE_STOREFRONT。
   若使用其他模型或服务商，按服务商的官方文档确认 LLM_MODEL、LLM_BASE_URL 和 Key 属于同一套服务，基础地址末尾省去 /chat/completions。
   不要在聊天里索取或展示 PAT、会话 Token、API Key、完整请求头或歌单 ID，也不要把这些值写进命令行参数、日志、代码或提交。
   用 GitHub 网页手动录入或使用环境提供的安全密钥输入工具。
   之后只核对 Secret 名称。
   新仓库保留 ENABLE_DAILY_SCHEDULE 未设置，现有仓库保留原值。

4. 触发并验证只读试跑。
   待四个 Secret 保存后，在目标仓库默认分支用 Actions → AM-Daily → Run workflow，设置 dry_run=true、force=false。
   终端可以使用 gh workflow run daily_dj.yml --repo <OWNER>/<REPO> --ref <DEFAULT_BRANCH> -f dry_run=true -f force=false。
   记录这次触发对应的运行 ID 或链接并等待结果。
   如果 CLI 没有返回链接，通过 workflow、默认分支、workflow_dispatch 事件和本次触发时间定位运行，避免误用历史记录。
   在实际执行的 Run AM-Daily (dry-run) 步骤中，确认两个歌单都通过只读检查，实际有效曲目数达到配置目标（模板默认 20 首），并核对运行结果成功。
   如果出现权限、Token、歌单、模型或配额问题，给出对应修复办法，等修复后再验证。
   仅凭绿色状态、排队成功或跳过的作业不能判定部署成功。

5. 按我的选项完成首次正式验证。
   如果我已在上面的选项中授权正式写入，并且只读试跑确认通过，在同一私有仓库默认分支再运行一次，设置 dry_run=false、force=false。
   如果未授权、歌单不明确或已有待恢复计划，请停止在只读阶段并说明原因。
   正式运行后检查 Actions 摘要，分别确认 Apple 写入已回读验证，以及最终 state.json 已推送到默认分支。
   请我在 Apple Music 查看日推歌单是否出现新曲目。
   两个歌单原本为空时，历史歌单第一天可以是空的。
   若 Apple 写入或 Git 推送无法确认，保留 pending_update，不清空歌单、不强制重跑，按指南的恢复说明处理。

6. 检查定时并交付。
   首次正式写入经回读且最终状态已推送后，模板自动放行定时更新，无需手动把 ENABLE_DAILY_SCHEDULE 设为 true。
   若已有值为 false，告诉我定时仍暂停并保留原值。
   默认 cron 是每天 UTC 21:23（北京时间／香港时间次日 05:23，东京次日 06:23），以当前仓库的工作流为准。
   若下一次定时尚未触发，说明届时去 Actions 查 schedule 记录，并检查历史歌单是否收录上一轮推荐。
   最后只汇报私有仓库地址、默认分支、只读和正式运行链接及各自结果、已核实的定时状态和剩余操作。
   不要转贴私人听歌记录或凭据。
```
