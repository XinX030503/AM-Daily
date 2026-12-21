# Apple Music Daily DJ 部署指南

本指南以日区 Apple Music 为例。可以先用虚拟数据体验，再在自己的 GitHub 私有仓库里配置「AI 今日推荐」与「近7天日推」。模板提供选歌、轮转、反馈和恢复流程。接入真实账号前，你需要自行提供符合 [Apple 接入契约](APPLE-ADAPTER.md) 的 `daily_dj_adapter.py`，并确认它有权限读取资料库和更新歌单。

## 1. 创建私有仓库

1. 登录 GitHub，打开[模板仓库](https://github.com/XinX030503/apple-music-daily-dj-template)，点击 **Use this template → Create a new repository**。
2. 在 **Repository name** 填写自己的仓库名，例如 `apple-music-daily-dj`。GitHub 网页要求填写仓库名。选择 **Private** 后创建仓库。
3. 如需在终端推送接入模块，运行 `gh auth login`，选择 GitHub.com、HTTPS 和浏览器登录，并同意设置 Git 身份验证。网页创建和编辑仓库无需自行生成 PAT。

若页面没有 **Use this template**，可先克隆模板，再创建一个不预填 README、许可证或 `.gitignore` 的空白私有仓库。把下方示例地址替换成自己的仓库地址。

```sh
git clone https://github.com/XinX030503/apple-music-daily-dj-template.git apple-music-daily-dj
cd apple-music-daily-dj
git remote set-url origin https://github.com/YOUR-USERNAME/YOUR-PRIVATE-REPO.git
git push -u origin HEAD
```

从第 2 节起，所有 GitHub 设置都在**你创建的私有仓库**里操作。工作流只在私有仓库的默认分支执行。正式运行会提交 `state.json`，默认分支的规则需要允许工作流用 `contents: write` 推送状态。

## 2. 准备 Apple Music 和模型

1. 用准备授权的 Apple Music 账号新建两个空的**个人资料库歌单**，建议命名为 **「AI 今日推荐」** 和 **「近7天日推」**。首轮测试请用专用空歌单，避免影响已有歌单。
2. 用你的已授权接入模块[列出资料库歌单](https://developer.apple.com/documentation/applemusicapi/get-all-library-playlists)，按名称找到对应的 `id`。两个 ID 都以 `p.` 开头，且必须不同。分享链接里的 `pl.u-…` 无法用于此处。只改歌单名称通常无需更新配置。删除重建后要重新查 ID。换 Apple Music 账号时，请从空白状态开始部署。
3. 确认你的接入模块可以读取两份歌单、追加和移除曲目、更新歌单简介。将 `daily_dj_adapter.py` 放在私有仓库根目录，并把它需要的依赖加入 `requirements.txt`。凭据单独放在 Secrets 中。
4. 在 [Google AI Studio](https://aistudio.google.com/apikey) 创建自己的 API Key。使用模板默认的 `gemini-4-helium` 前，请确认账号和项目有权限调用。收到模型不可用或权限错误时，选用当前服务实际提供给你账号的模型 ID。切换服务时一起检查 Key、模型名和 [OpenAI 兼容 API 地址](https://ai.google.dev/gemini-api/docs/openai)。推荐请求会把部分听歌记录和反馈发给模型服务，请先了解服务的费用及数据处理方式。

### 使用网页会话的接入模块

若你自己提供的接入模块明确要求网页会话的 `media-user-token`，可在桌面浏览器登录自己的 [Apple Music](https://music.apple.com/)。打开开发者工具的 **Network** 面板，筛选 `amp-api`，再点开自己创建的歌单。

- 在发往 `amp-api.music.apple.com` 的请求中打开 **Headers → Request Headers**，找到 `media-user-token`。只把字段值录入对应 Secret。使用官方 MusicKit 授权的接入模块时，请按该模块的说明授权。
- 分别打开两个歌单，在对应的 `/v1/me/library/playlists/p.…` 请求中核对它们的 ID。只复制 `p.` 开头的路径片段。

网页请求结构可能变动。找不到相应字段时，请回到接入模块的授权流程。不要导出或共享 Network 记录，也不要把请求头粘贴到聊天或日志里。

### 正式写入前关闭自动入库

在使用同一资料库的设备上检查音乐设置，避免加入日推歌单的歌曲自动进入主资料库。

- **iPhone**：[设置 → App → 音乐](https://support.apple.com/guide/iphone/create-edit-and-delete-playlists-iph21addc265/ios)，关闭「添加播放列表歌曲」。
- **Mac**：[音乐 → 设置 → 高级](https://support.apple.com/guide/music/change-advanced-settings-mus3a4e3959/mac)，在「添加以下项目时将歌曲加入资料库」下关闭「播放列表」（英文为 **Add songs to Library when adding to → Playlists**）。

## 3. 部署填写表

「你的填写」列留空供自行核对。请直接在 GitHub 对应页面录入实际值。不要把填过的表、密钥、会话请求头或截图提交到仓库或发到聊天里。

- **仓库 Secret** 指 **私有仓库 → Settings → Secrets and variables → Actions → Secrets → New repository secret**。名称填写表中的变量名，值私下录入。
- **仓库 Variable** 指 **私有仓库 → Settings → Secrets and variables → Actions → Variables → New repository variable**。
- **运行表单** 指 **私有仓库 → Actions → Apple Music Daily DJ → Run workflow**。选择私有仓库的默认分支。

| 字段 | 你的填写 | GitHub 路径 | 填写说明 |
| --- | --- | --- | --- |
| GitHub PAT | | GitHub 头像 → Settings → Developer settings → Personal access tokens → Tokens (classic) | 建议留空。终端使用 `gh auth login`。仅当你自己的部署工具明确需要 classic PAT 时，再按需选 `repo` 和 `workflow`，有效期选 7 天，部署验证后从同一页面删除。无需创建 PAT 的仓库 Secret。 |
| 仓库名 | | 公开模板 → Use this template → Create a new repository → Repository name | 建议用 `apple-music-daily-dj`，并选择 **Private**。 |
| `APPLE_USER_TOKEN` | | 私有仓库 → 仓库 Secret → `APPLE_USER_TOKEN` | 仅当你的 Apple 接入模块使用此变量时必填。按模块的授权流程取得自己账号的 Music User Token，提交给 GitHub 时去掉两侧引号和空格。模板未预接此 Secret，见下文。 |
| `TODAY_PLAYLIST_ID` | | 私有仓库 → 仓库 Secret → `TODAY_PLAYLIST_ID` | 必填。「AI 今日推荐」的 `p.` 开头的资料库歌单 ID。 |
| `HISTORY_PLAYLIST_ID` | | 私有仓库 → 仓库 Secret → `HISTORY_PLAYLIST_ID` | 必填。「近7天日推」的另一个 `p.` 开头的资料库歌单 ID。 |
| `LLM_API_KEY` | | 私有仓库 → 仓库 Secret → `LLM_API_KEY` | 必填。使用自己的 AI Studio 或其他兼容服务的 API Key。 |
| `LLM_MODEL` | | 私有仓库 → 仓库 Secret → `LLM_MODEL` | 模板沿用 `gemini-4-helium`，留空即可使用此默认值。需要覆盖时，填写自己账号可用的模型 ID。 |
| dry-run 通过后是否正式写入 | | 私有仓库 → 运行表单 → `dry_run` | 建议先保持勾选（`true`，不写入）。日志通过且已关闭自动入库后，另开一次运行并取消勾选（`false`，正式写入）。 |
| 每日定时 | | 私有仓库 → 仓库 Variable → `ENABLE_DAILY_SCHEDULE` | 保持未设置，等正式验证通过后填 `true`。 |

如果接入模块读取 `APPLE_USER_TOKEN`，在私有仓库的 [`.github/workflows/daily_dj.yml`](.github/workflows/daily_dj.yml) 中找到 `jobs.daily-dj.env`，在该 `env` 下追加这一行。其他必需的认证字段同样按模块实际读取的名称配置。只提交 Secret 引用。

```yaml
APPLE_USER_TOKEN: ${{ secrets.APPLE_USER_TOKEN }}
```

若你另用受信任的代部署工具，并给过临时 GitHub PAT，确认私有仓库已建立、Secrets 已保存且测试通过后，就可以删除这个 PAT。日常工作流用 GitHub 自动提供的 `GITHUB_TOKEN` 提交状态。

### 其他可选设置

| 设置 | GitHub 位置 | 默认行为 |
| --- | --- | --- |
| `APPLE_STOREFRONT` | 仓库 Secret | `jp`。按 Apple Music 账号所在区服调整。 |
| `LLM_BASE_URL` | 仓库 Secret | `https://generativelanguage.googleapis.com/v1beta/openai/` |
| `LISTENER_PREFERENCES` | 仓库 Secret | 留空。可写常听语种、喜欢的编曲和想避开的风格，最多 2,000 字符。 |
| `APP_TIMEZONE` | 仓库 Variable | `Asia/Tokyo`。决定推荐日期和归档日期。 |
| `DAILY_TRACK_COUNT` | 仓库 Variable | `20` |
| `HISTORY_RETENTION_DAYS` | 仓库 Variable | `7` |
| `DEDUPE_DAYS` | 仓库 Variable | `30` |
| `LLM_TEMPERATURE` | 仓库 Variable | `0.85`。模型不支持时设 `none`。 |
| `ALLOW_INSTRUMENTAL` | 仓库 Variable | `false`。希望允许纯音乐时设 `true`。 |

本地运行可用 `python scripts/configure.py` 生成被 Git 忽略的 `.env`。它只填写非密钥设置，并保留已有文件。也可手动复制 [`.env.example`](.env.example)。本地文件与 GitHub 设置分别维护，修改 `.env` 不会同步到 Actions。

## 4. 先只读试跑，再开启定时

1. 打开 **Actions → Apple Music Daily DJ → Run workflow**，选择默认分支，保持 `dry_run` 勾选、`force` 关闭。进运行日志检查主题、曲目和日区曲库校验数量。试跑会调用模型并可能消耗配额，歌单和 `state.json` 均保持不变。
2. 检查两个 ID 指向测试歌单，并确认自动入库已关闭。另开一次运行，**取消勾选** `dry_run`，`force` 保持关闭。检查运行摘要、今日歌单的曲目顺序，以及默认分支上的 `state.json`。正常完成后 `pending_update` 应为空。
3. 下一个业务日再正式运行一次，确认第一天的曲目进了「近7天日推」。同一业务日再次普通运行会跳过已完成的更新。只有确实要替换当天推荐时才启用 `force`。
4. 验证通过后，将 `ENABLE_DAILY_SCHEDULE` 设为 `true`。默认调度为 UTC 21:23（东京次日 06:23，北京及香港次日 05:23），位置在 [`.github/workflows/daily_dj.yml`](.github/workflows/daily_dj.yml) 的 `on.schedule`。调度可能晚于设定时间。调整 `APP_TIMEZONE` 不会更改 cron。

如果正式运行停在追加结果不确定的阶段，保留 `pending_update` 和现有歌单，先看 Actions 日志再用正式模式续跑。工作流会从默认分支同步待恢复计划，并先只读核对。若 Apple 返回的歌单暂时缺曲，工作流不会据此盲目重发。核对期间请勿手动删歌或清空恢复计划。

`state.json` 会保存推荐历史、反馈、品味和恢复信息。清空当前文件后，Git 历史里仍可能保留这些信息。请保持运行仓库私有，分享时使用空白模板。

## 5. 离线体验与日常使用

只想体验时，安装 Git 和 Python 3.12 后，按 [README 的命令](README.md#try-it-offline) 运行演示和测试。演示用两天的虚拟歌单与临时状态文件，无需账号，也不消耗 API 配额。输出 `PASS` 表示选歌、归档和画像流程跑通。

正式使用后，星标和入库会为后续推荐提供正反馈。显式「减少推荐」优先，之后会过滤对应曲目。单独滑删属于可撤销的弱负反馈，之后星标或入库可纠正。状态查询不明确时，不会仅凭滑删屏蔽歌曲。

| 想调整什么 | 项目路径或设置 |
| --- | --- |
| 选歌规则、语言和文案 | [`daily_dj.py`](daily_dj.py) 的 `build_system_prompt()` |
| 听歌、反馈、排重和用户偏好上下文 | [`daily_dj.py`](daily_dj.py) 的 `build_user_prompt()` |
| 选歌配比及补选 | [`daily_dj.py`](daily_dj.py) 的 `allocate_categories()` 和 `build_top_up_addendum()`，默认 60/30/10 |
| 品味画像 | [`daily_dj.py`](daily_dj.py) 的 `build_taste_profile_prompts()`。首次门槛为 5 条反馈，之后每累计 15 次变化更新。 |
| 模型、区服与日推时间 | 本指南第 3 节的 GitHub 设置和工作流中的 `on.schedule` |

[Apple 接入契约](APPLE-ADAPTER.md) · [开源致谢](ACKNOWLEDGEMENTS.md)
