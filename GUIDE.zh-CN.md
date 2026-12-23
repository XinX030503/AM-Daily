# AM-Daily 部署指南

简体中文 · [English](GUIDE.en.md) · [项目首页](README.zh-CN.md)

> **一键部署提示词**
>
> 1. 打开[中文版部署提示词](DEPLOY-PROMPT.zh-CN.md)，复制代码块内的整段内容，按需填写仓库名、地区等非敏感选项。
> 2. 把提示词发给有终端或浏览器操作权限的 AI 助手，例如使用 DeepSeek 或 OpenAI 模型的代理。在 GitHub 完成登录，并按提示直接在私有仓库的 **Actions Secrets** 输入密钥。普通聊天模型可以逐步指导你操作。
> 3. 默认完成部署和只读试跑。想让助手在试跑通过后正式写入并开启定时，先确认两个目标歌单并关闭自动入库，再在提示词里选择正式写入。

**本指南默认以日区 Apple Music（`jp`）为例。** 项目不会自动识别账号地区。日区用户无需填写 `APPLE_STOREFRONT`。其他地区的用户请在自己的私有仓库中打开 **Settings → Secrets and variables → Actions → Secrets → New repository secret**，创建 `APPLE_STOREFRONT`，手动填入与 Apple Music 账号地区一致的代码。这个设置决定项目用哪个地区的曲库搜索和校验歌曲。

常见地区代码包括中国大陆 `cn`、中国香港 `hk`、中国台湾 `tw`、美国 `us`、英国 `gb`。

模板自带 Apple Music 网页接入、选歌、双歌单轮转和恢复流程。创建私有仓库并填好四个必填 Secrets 后，即可从 GitHub Actions 开始试跑。

**[Use this template · 一键创建私有副本](https://github.com/XinX030503/AM-Daily/generate)**

## 1. 创建私有仓库

1. 登录 GitHub，点击上方的 **Use this template** 直达创建页。也可在公开仓库首页点击 **Use this template → Create a new repository**。
2. 在 **Repository name** 填写自己的仓库名，例如 `AM-Daily`。GitHub 网页要求填写仓库名。选择 **Private** 后创建仓库。
3. 如需用终端克隆或推送，运行 `gh auth login`，选择 GitHub.com、HTTPS 和浏览器登录，并同意设置 Git 身份验证。网页创建和编辑仓库无需自行生成 PAT。

如果直达链接也无法使用，可先克隆模板，再创建一个不预填 README、许可证或 `.gitignore` 的空白私有仓库。把下方示例地址替换成自己的仓库地址。

```sh
git clone https://github.com/XinX030503/AM-Daily.git AM-Daily
cd AM-Daily
git remote set-url origin https://github.com/YOUR-USERNAME/YOUR-PRIVATE-REPO.git
git push -u origin HEAD
```

从第 2 节起，所有 GitHub 设置都在**你创建的私有仓库**里操作。工作流只在私有仓库的默认分支执行。正式运行会提交 `state.json`，默认分支的规则需要允许工作流用 `contents: write` 推送状态。

## 2. 取得网页 Token 和两个歌单 ID

用有 Apple Music 订阅的账号打开 [Apple Music 网页版](https://music.apple.com/) 并登录。在个人资料库创建两个空歌单，分别用作日推和历史归档。歌单可以自行命名，本指南以「今日推荐」和「近7天日推」为例。日推歌单的 ID 填入 `TODAY_PLAYLIST_ID`，历史歌单的 ID 填入 `HISTORY_PLAYLIST_ID`。

1. **打开 Network，关闭 Search。** 在桌面 Chrome 或 Edge 按 **F12** 打开开发者工具，再点 **Network（网络）**。确认 Network 请求列表已经展开。在 Network 自己的 **Filter** 框输入 `amp-api`，也可以用 `domain:amp-api.music.apple.com` 精确筛选。
2. **在 Name 列点击一条 200 请求。** 在 Apple Music 网页点开任一资料库歌单，让 Network 出现新请求。选中状态为 **200** 且类型为 **fetch/XHR** 的一行。这类请求名称前有时会显示 `{}` 图标。
3. **在 Request Headers 复制 `media-user-token`。** 点详情区的 **Headers（标头）**，向下展开 **Request Headers（请求标头）**，找到 `media-user-token` 或 `Media-User-Token`。复制冒号后的完整值，填进 GitHub 的 `APPLE_USER_TOKEN`。不要复制字段名、冒号、引号或两侧的空格。Token 长度可能变化。
4. **分别清空请求列表，再记录两个 ID。** 点击 Network 左上角录制圆点旁的 **Clear（清除）** 按钮，再打开你选作**日推**的歌单。从新请求中点开状态为 **200**、名称以 `p.` 开头的那行。在 **Headers → General → Request URL** 中，找到 `/v1/me/library/playlists/` 后的 `p.…`，只复制到下一个 `/` 或 `?` 之前，填入 `TODAY_PLAYLIST_ID`。再清空一次，打开你选作**历史归档**的歌单，按相同步骤取得 `HISTORY_PLAYLIST_ID`。两个 ID 必须不同，都以 `p.` 开头。分享链接里的 `pl.u-…` 不能使用。

如果点歌单后没有新请求，保持 Network 开着，先切换到别的页面，再打开目标歌单。仍没有请求时可在目标歌单页面刷新。换账号时从空白状态重新部署。不要导出 Network 记录，也不要把完整请求头、截图或 Token 发到聊天或公开仓库。

**修改歌单资料无需更新 ID。** 更改现有歌单的标题或简介会保留 `p.` 开头的资料库歌单 ID，无需调整 `TODAY_PLAYLIST_ID` 或 `HISTORY_PLAYLIST_ID`。如果删除后重建，即使沿用原名，也要重新获取对应 ID 并更新 Secret。「今日推荐」的简介会在下次正式更新时由系统重新生成。

### 准备模型 API Key

在 [Google AI Studio](https://aistudio.google.com/apikey) 创建 API Key，并确认项目有权限调用默认模型 `gemini-4-helium`。如果该模型对你的账号不可用，请在 `LLM_MODEL` 填写可用的模型 ID。切换服务时请一起检查 Key、模型名和 [OpenAI 兼容 API 地址](https://ai.google.dev/gemini-api/docs/openai)。推荐请求会把部分听歌记录和反馈发给模型服务，请先了解费用和数据处理方式。

### 正式写入前关闭自动入库

请按 [README 的设备设置步骤](README.zh-CN.md#关闭歌单歌曲自动入库)关闭自动入库，避免加入日推歌单的歌曲自动进入主资料库。

## 3. 部署填写表

「你的填写」列留空供自行核对。请直接在 GitHub 对应页面录入实际值。不要把填过的表、密钥、会话请求头或截图提交到仓库或发到聊天里。

- **仓库 Secret** 指 **私有仓库 → Settings → Secrets and variables → Actions → Secrets → New repository secret**。名称填写表中的变量名，值私下录入。
- **仓库 Variable** 指 **私有仓库 → Settings → Secrets and variables → Actions → Variables → New repository variable**。
- **运行表单** 指 **私有仓库 → Actions → AM-Daily → Run workflow**。选择私有仓库的默认分支。

| 字段 | 你的填写 | GitHub 路径 | 填写说明 |
| --- | --- | --- | --- |
| GitHub PAT | | GitHub 头像 → Settings → Developer settings → Personal access tokens → Tokens (classic) | 建议留空。终端使用 `gh auth login`。仅当你自己的部署工具明确需要 classic PAT 时，再按需选 `repo` 和 `workflow`，有效期选 7 天，部署验证后从同一页面删除。无需创建 PAT 的仓库 Secret。 |
| 仓库名 | | [Use this template](https://github.com/XinX030503/AM-Daily/generate) → Repository name | 建议用 `AM-Daily`，并选择 **Private**。 |
| `APPLE_USER_TOKEN` | | 私有仓库 → 仓库 Secret → `APPLE_USER_TOKEN` | 必填。填写第 2 节从自己账号的网页请求中复制的 `media-user-token`。 |
| `TODAY_PLAYLIST_ID` | | 私有仓库 → 仓库 Secret → `TODAY_PLAYLIST_ID` | 必填。日推歌单的 `p.` 开头的资料库歌单 ID。 |
| `HISTORY_PLAYLIST_ID` | | 私有仓库 → 仓库 Secret → `HISTORY_PLAYLIST_ID` | 必填。历史归档歌单的另一个 `p.` 开头的资料库歌单 ID。 |
| `LLM_API_KEY` | | 私有仓库 → 仓库 Secret → `LLM_API_KEY` | 必填。使用自己的 AI Studio 或其他兼容服务的 API Key。 |
| `LLM_MODEL` | | 私有仓库 → 仓库 Secret → `LLM_MODEL` | 模板沿用 `gemini-4-helium`，留空即可使用此默认值。需要覆盖时，填写自己账号可用的模型 ID。 |
| dry-run 通过后是否正式写入 | | 私有仓库 → 运行表单 → `dry_run` | 建议先保持勾选（`true`，不写入）。日志通过且已关闭自动入库后，另开一次运行并取消勾选（`false`，正式写入）。 |
| 每日定时 | | 私有仓库 → 仓库 Variable → `ENABLE_DAILY_SCHEDULE` | GitHub 原生定时默认关闭。设为 `true` 才启用。Cloudflare 外部定时在留空时可运行，设为 `false` 可暂停外部定时。 |

工作流已读取这四个必填 Secrets，无需编辑 YAML。网页接入所需的另一个凭据由内置模块从 Apple Music 的公开网页资源加载，无需另填。如果 Apple 网页接口变动，先查看运行日志和 [Apple 接入说明](APPLE-ADAPTER.md)。

若你另用受信任的代部署工具，并给过临时 GitHub PAT，确认私有仓库已建立、Secrets 已保存且测试通过后，就可以删除这个 PAT。日常工作流用 GitHub 自动提供的 `GITHUB_TOKEN` 提交状态。

### 其他可选设置

| 设置 | GitHub 位置 | 默认行为 |
| --- | --- | --- |
| `APPLE_STOREFRONT` | 仓库 Secret | 未设置时使用 `jp`。其他地区请手动填写账号地区代码，示例见指南开头。 |
| `LLM_BASE_URL` | 仓库 Secret | `https://generativelanguage.googleapis.com/v1beta/openai/` |
| `LISTENER_PREFERENCES` | 仓库 Secret | 留空。可写常听语种、喜欢的编曲和想避开的风格，最多 2,000 字符。 |
| `APP_TIMEZONE` | 仓库 Variable | `Asia/Tokyo`。决定推荐日期和归档日期。 |
| `DAILY_TRACK_COUNT` | 仓库 Variable | `20` |
| `HISTORY_RETENTION_DAYS` | 仓库 Variable | `7` |
| `DEDUPE_DAYS` | 仓库 Variable | `30` |
| `ARTIST_COOLDOWN_DAYS` | 仓库 Variable | `0`（关闭）。设为正整数可排除前 N 个日历日推荐过的艺人。 |
| `LLM_TEMPERATURE` | 仓库 Variable | `0.85`。模型不支持时设 `none`。 |
| `ALLOW_INSTRUMENTAL` | 仓库 Variable | `false`。设为 `true` 可允许纯音乐和伴奏，仍过滤翻唱、卡拉 OK、TV Size 和音乐盒版本。 |

本地运行可用 `python scripts/configure.py` 生成被 Git 忽略的 `.env`。它只填写非密钥设置，并保留已有文件。也可手动复制 [`.env.example`](.env.example)。本地文件与 GitHub 设置分别维护，修改 `.env` 不会同步到 Actions。

### 配置备用模型接口

主接口继续使用 `LLM_BASE_URL`、`LLM_API_KEY` 和 `LLM_MODEL`。主、备用可使用不同供应商。两边都需要支持 OpenAI 兼容的 Chat Completions 和 `json_object` 响应格式。

在私有仓库的 **Settings → Secrets and variables → Actions → Secrets** 中填齐以下三项。

| Secret | 填写内容 |
| --- | --- |
| `LLM_FALLBACK_BASE_URL` | 备用供应商的 API 基础地址，省去末尾的 `/chat/completions` |
| `LLM_FALLBACK_API_KEY` | 备用供应商的 API Key |
| `LLM_FALLBACK_MODEL` | 备用供应商支持的模型 ID |

三项都留空即可继续只用主接口。备用接口默认省略 `temperature`，也可以在 **Variables** 中用 `LLM_FALLBACK_TEMPERATURE` 单独设置。本地运行则在 `.env` 填同名选项。

配置备用后，遇到 429、503 等临时错误时，每个接口最多重试一次。主接口最终失败时会自动切换，备用成功后本次运行继续用它，下次运行重新从主接口开始。请选用你信任的备用供应商，因为切换时它也会收到推荐所需的听歌记录和反馈，调用可能产生费用。两边都失败时，选歌会报错，未生成有效计划的推荐不会写入歌单。

## 4. 新用户首次部署验证

1. **只读试跑。** 打开私有仓库的 **Actions → AM-Daily → Run workflow**，选择默认分支，保持 `dry_run` 勾选、`force` 关闭。运行结束后，展开 **Run AM-Daily (dry-run)** 日志。确认两张歌单都显示「只读检查通过」，有效曲目数达到目标（默认 20 首）。试跑可能消耗模型配额，歌单和 `state.json` 都不会改动，也不会启用定时。
2. **验证实际写入。** 确认两个 ID 指向测试歌单并已关闭自动入库。再次点 **Run workflow**，取消勾选 `dry_run`，继续保持 `force` 关闭。打开 Apple Music 确认「今日推荐」有新曲目。再看 Actions 摘要，确认 **Apple 写入**显示回读已确认，**Git 状态**中最终 `state.json` 已推送。首次运行前两张歌单都为空时，「近7天日推」仍为空是正常的。
3. **检查定时归档。** GitHub 原生定时默认关闭。需要启用时，到 **Settings → Secrets and variables → Actions → Variables** 将 `ENABLE_DAILY_SCHEDULE` 设为 `true`。Cloudflare 外部定时在变量留空时可运行。进入下一个业务日后，在 Actions 确认对应的定时入口运行成功，并检查「近7天日推」是否收录上一轮曲目。同一业务日的重复运行会跳过已完成的更新。
4. **按需暂停。** 将 `ENABLE_DAILY_SCHEDULE` 设为 `false` 可暂停 Cloudflare 外部定时，同时 GitHub 原生定时也不会运行。删除变量会保持 GitHub 原生定时关闭，并允许 Cloudflare 外部定时继续运行。手动运行不受影响。

默认计划时间是 UTC 21:23（东京次日 06:23，北京及香港次日 05:23）。GitHub 调度可能延迟。调整 `APP_TIMEZONE` 只会改变业务日期。要改触发时间，请修改 [工作流](.github/workflows/daily_dj.yml) 的 `on.schedule`。即使启用了原生定时，首次正式成功前，GitHub 仍可能显示定时触发记录，工作流会提示等待首次正式更新并跳过歌单操作。

可选用 [Cloudflare Workers Cron](infra/cloudflare/README.md) 提前触发。GitHub 原生定时默认关闭，设置 `ENABLE_DAILY_SCHEDULE=true` 后才会启用。

如果正式运行停在追加结果不确定的阶段，保留 `pending_update` 和现有歌单，并查看 Actions 日志。手动计划可以手动续跑，定时计划由下一次定时运行恢复。工作流会先只读核对，暂时缺曲时也不会盲目重发。核对期间请勿手动删歌或清空恢复计划。

`state.json` 会保存推荐历史、反馈、品味和恢复信息。清空当前文件后，Git 历史里仍可能保留这些信息。请保持运行仓库私有，分享时使用空白模板。

## 5. 离线体验与日常使用

**刷新 AM-Daily。** 打开 **Actions → AM-Daily → Run workflow**，选择默认分支，取消勾选 `dry_run`，勾选 `force`。也可以按 [iPhone 快捷指令设置指南](SHORTCUTS.zh-CN.md)配置自己的私有仓库。手动运行只更新「今日推荐」，归档和清理过期曲目都由定时任务执行。若当天定时前已手动刷新，前一业务日的曲目会暂存，等定时任务再归档。

已有的私有副本需要自行同步模板更新。升级前先让旧版工作流完成尚未结束的更新计划，并保留私有副本自己的 `state.json`。

只想体验时，安装 Git 和 Python 3.12 后，按 [README 的命令](README.zh-CN.md#离线体验) 运行演示和测试。演示用两天的虚拟歌单与临时状态文件，无需账号，也不消耗 API 配额。输出 `PASS` 表示选歌、归档和画像流程跑通。

正式使用后，星标和入库会为后续推荐提供正反馈。显式「减少推荐」优先，之后会过滤对应曲目。单独滑删属于可撤销的弱负反馈，之后星标或入库可纠正。状态查询不明确时，不会仅凭滑删屏蔽歌曲。

### 手动更改歌单生成提示词

1. 在自己的私有仓库打开 **Code → [`am_daily/prompts.py`](am_daily/prompts.py)**，点击铅笔图标进入编辑。
2. 搜索 [`build_system_prompt()`](am_daily/prompts.py) 修改选歌规则、语言要求和主题文案。想改每天送给模型的内容，例如最近播放、反馈或排重列表，则编辑 [`build_user_prompt()`](am_daily/prompts.py)。保留程序需要的 JSON 字段 `theme`、`intro`、`recommendations`。
3. 把改动提交或合并到默认分支，再到 **Actions → AM-Daily → Run workflow**，保持 `dry_run` 勾选，检查推荐结果和有效曲目数。

如果只想加一句偏好，例如「最近想多听女声 City Pop，少推现场版」，可直接到 **Settings → Secrets and variables → Actions → Secrets** 新增或更新 `LISTENER_PREFERENCES`，无需编辑代码。

| 想调整什么 | 项目路径或设置 |
| --- | --- |
| 选歌规则、语言和文案 | [`am_daily/prompts.py`](am_daily/prompts.py) 的 `build_system_prompt()` |
| 听歌、反馈、排重和用户偏好上下文 | [`am_daily/prompts.py`](am_daily/prompts.py) 的 `build_user_prompt()` |
| 选歌配比及补选 | [`am_daily/prompts.py`](am_daily/prompts.py) 的 `allocate_categories()` 和 `build_top_up_addendum()`，默认 60/30/10 |
| 品味画像 | [`am_daily/feedback.py`](am_daily/feedback.py) 的 `build_taste_profile_prompts()`。首次门槛为 5 条反馈，之后每累计 15 次变化更新。 |
| 模型、区服与日推时间 | 本指南第 3 节的 GitHub 设置和工作流中的 `on.schedule` |

[Apple 接入契约](APPLE-ADAPTER.md) · [开源致谢](ACKNOWLEDGEMENTS.md)
