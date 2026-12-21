# 从零搭建 Apple Music Daily DJ

这套模板把私有版的每日选歌、双歌单轮转、反馈学习和写入恢复拆成一份空白项目。你可以先离线跑通，再决定是否接入自己的 Apple Music 账号。它没有内置 Apple 接入模块。真正更新歌单需要你提供有相应权限的接入模块，仅填密钥和歌单 ID 无法完成实机部署。

```mermaid
flowchart LR
    A["复制空白模板"] --> B["离线验证轮转和学习"]
    B --> C["准备个人账号、密钥和两个歌单"]
    C --> D["接入已授权的 Apple 模块"]
    D --> E["只读试跑"]
    E --> F["用测试歌单正式跑两天"]
    F --> G["开启每日定时"]
```

## 1. 准备工具和账号

- **先体验**：安装 [Git](https://git-scm.com/install/) 和 [Python 3.12](https://www.python.org/downloads/)。在 Windows 打开 PowerShell，在 macOS 打开终端。输入 `git --version` 和 `python --version`。如果 Python 命令找不到，Windows 可试 `py -3.12`，macOS 可试 `python3`，后文的 `python` 也相应替换。
- **云端运行**：到 [GitHub](https://github.com/signup) 注册，按提示验证邮箱。接入真实账号前创建一个 **Private** 仓库，保持 Actions 可用。工作流会把状态提交到默认分支，仓库必须允许工作流使用 `contents: write`，并且默认分支规则须允许这些状态提交。
- **生成推荐**：登录 [Google AI Studio](https://aistudio.google.com/apikey)，选择或创建项目，然后创建 API Key。可以参考 [Gemini API 密钥指南](https://ai.google.dev/gemini-api/docs/api-key) 和 [OpenAI 兼容接口文档](https://ai.google.dev/gemini-api/docs/openai)。账号、模型、地区和配额会影响可用性。模板保留私有版的模型名 `gemini-4-helium`，请检查自己的项目是否可用。收到 404 或模型权限错误时，把 `LLM_MODEL` 换为你账号可访问的模型 ID。请先了解你所用服务的数据处理和费用，因为选歌上下文会把部分听歌记录、反馈和收藏信息交给模型服务。
- **真实歌单和反馈**：需要订阅 Apple Music，并提供自己的授权接入，详见 [Apple adapter contract](APPLE-ADAPTER.md)。仅体验离线演示时，可以跳过 GitHub、Google 与 Apple 账号。

## 2. 一条命令复制模板

在终端执行以下命令，从公开仓库复制双歌单轮转版：

```sh
git clone --branch rotation --single-branch https://github.com/XinX030503/apple-music-daily-dj-template.git apple-music-daily-dj
cd apple-music-daily-dj
python -m pip install -r requirements.txt
python scripts/demo.py
python -m unittest discover -s tests
```

也可以下载 [双歌单轮转版源码 ZIP](https://github.com/XinX030503/apple-music-daily-dj-template/archive/refs/heads/rotation.zip)，解压后进入含 `daily_dj.py` 的目录。如拿到单独分发的 `Apple-Music-Daily-DJ-Rotation.bundle`，也可用 `git clone Apple-Music-Daily-DJ-Rotation.bundle apple-music-daily-dj`。离线演示用两天的虚拟歌单和虚拟评分，打印 `PASS` 时，代表第二天归档了第一天的曲目、换好了今日歌单，并且把新生成的画像传给了第二天选歌。演示只用临时状态文件，不消耗 API 配额。

要在 GitHub 上部署，先创建自己的**空白私有仓库**，不要让 GitHub 自动生成 README。将克隆的 `rotation` 分支改名为 `main`，再把 `origin` 改为你自己的私有仓库地址。从 bundle 克隆的副本已经是 `main`，可以跳过改名。请先把下面地址替换为你自己的。

```sh
git branch -m main
git remote set-url origin https://github.com/YOUR-USERNAME/YOUR-PRIVATE-REPO.git
git push -u origin main
```

如果使用 ZIP，可先执行 `git init -b main`、`git add .` 和 `git commit -m "Initial Daily DJ template"`，然后用 `git remote add origin` 添加自己的地址，再推送。首次 Git 操作时，可按 GitHub 提示在浏览器中登录授权。公开仓库首页的 **Use this template** 默认复制日推清单版。要使用双歌单轮转，请从本页的 `rotation` 克隆命令或 ZIP 开始。

## 3. 创建两个歌单并取得 ID

1. 用将要授权的 Apple Music 账号创建两个不同的**个人资料库歌单**，例如 `Daily DJ` 和 `Daily DJ Archive`。测试阶段请用新建空歌单。
2. 通过你自己的已授权模块列出该账号的资料库歌单。按歌单名称匹配，并从返回结果读取各自的 `id`。官方接口示例见 [Get All Library Playlists](https://developer.apple.com/documentation/applemusicapi/get-all-library-playlists)。
3. 把今日歌单的 `p.…` 填入 `TODAY_PLAYLIST_ID`，归档歌单的填入 `HISTORY_PLAYLIST_ID`。分享链接的 `pl.u-…` 不能直接用。确认两项不同，两张歌单都能被同一个授权账号完整读出。
4. 歌单改名时仍按 ID 寻址。删掉重建或切换 Apple 账号时，要为两个歌单重新查 ID。更换账号或资料库时，请使用新的私有副本和空白状态，避免旧账号的待恢复计划操作到新账号。

## 4. 逐项填自己的值

本机运行 `python scripts/configure.py` 可以交互生成被 Git 忽略的 `.env`。它只收集区服、时区、两个歌单 ID 和模型名，不收集密钥，不上传文件，也不会覆盖已有 `.env`。手动配置时，可以复制 `.env.example` 为 `.env`。GitHub Actions 只使用下列 Secrets 和 Variables，需要在网页单独填写。

打开自己的私有仓库，依次进入 **Settings → Secrets and variables → Actions**。密钥用 **Secrets → New repository secret**。普通运行设置用 **Variables → New repository variable**。

| 设置 | 本地路径 | GitHub 位置 | 如何填 |
| --- | --- | --- | --- |
| `TODAY_PLAYLIST_ID` | `.env` | Secret | 今日歌单的 `p.…` |
| `HISTORY_PLAYLIST_ID` | `.env` | Secret | 历史歌单的另一个 `p.…` |
| `LLM_API_KEY` | `.env` | Secret | 你在 AI Studio 或其他 LLM 服务生成的密钥 |
| Apple 授权 | `daily_dj_adapter.py` 由你提供，值写在 `.env` | Secret，按你的模块字段名创建并在 `.github/workflows/daily_dj.yml` 的 job `env` 映射 | 使用你自己的账号和获准的接入 |
| `APPLE_STOREFRONT` | `.env` | Secret | 与资料库账号匹配。默认 `jp`，可选 `cn`、`us` 等 Apple 区服 |
| `LLM_BASE_URL`、`LLM_MODEL` | `.env` | Secret | 默认 Google 的 OpenAI 兼容地址与 `gemini-4-helium`。更换服务须同时校对地址、键和模型 ID |
| `LISTENER_PREFERENCES` | `.env`，可选 | Secret | 可留空。建议短句写喜欢的语种、曲风、艺人、想探索和想避开的方向。最多 2,000 字符 |
| `APP_TIMEZONE` | `.env` | Variable | 默认 `Asia/Tokyo`。国区可用 `Asia/Shanghai`，美区按所在地，例如 `America/Los_Angeles` |
| `DAILY_TRACK_COUNT` | `.env` | Variable | 默认 20 |
| `HISTORY_RETENTION_DAYS` | `.env` | Variable | 默认 7 |
| `DEDUPE_DAYS` | `.env` | Variable | 默认 30 |
| `LLM_TEMPERATURE` | `.env` | Variable | 默认 0.85。模型不支持时用 `none` 省略该字段 |
| `ALLOW_INSTRUMENTAL` | `.env` | Variable | 默认 `false`，允许纯音乐时填 `true` |
| `ENABLE_DAILY_SCHEDULE` | 无 | Variable | 完成验证后设成 `true`。默认关闭 |

仓库根目录的 `state.json` 应从模板的空白值开始。运行后会记录选曲历史、画像、反馈和待恢复计划。即使以后清空文件，历史提交里仍可能有这些数据。请保持运行仓库私有，分享时只分享空白包。

## 5. 验证真实部署

1. 把自己实现或获准使用的 `daily_dj_adapter.py` 放在仓库根目录，按 [接入契约](APPLE-ADAPTER.md) 配置。只提交代码和依赖声明；密钥、私钥和个人信息留在 Secrets 或本地 `.env`。
2. 打开私有仓库 **Actions → Apple Music Daily DJ → Run workflow**，保持 `dry_run` 勾选。日志应有候选和有效曲目数量，两份歌单及 Git 状态均应保持不变。只读试跑可能调用模型并消耗配额。
3. 确认两个 ID 指向新建测试歌单后，取消 `dry_run` 勾选，保留 `force` 关闭。查看工作流依次完成同步、恢复、准备、推送计划、执行及推送最终状态。确认今日歌单有足量、顺序正确的新歌，Git 状态中的 `pending_update` 已清空。
4. 下一个日历日再跑，用第一天的曲目验证历史归档。尝试星标、入库和「减少推荐」，复核后续的反馈统计与画像。刚开始还没有足够反馈，画像为空是正常的。当天再次手动运行默认跳过，不要勾选 `force` 来完成这项检查。
5. 两天验证完成后再将 `ENABLE_DAILY_SCHEDULE` 设成 `true`。定时配置在 `.github/workflows/daily_dj.yml` 的 `on.schedule`，默认 `23 21 * * *`（UTC 21:23，东京次日 06:23，北京次日 05:23）。`APP_TIMEZONE` 决定业务日期，不会改变 GitHub cron。GitHub 调度可能迟到。

如果应用停在追加结果不确定的阶段，保留待恢复计划，核对两个歌单及 Actions 日志后再续跑。续跑会先只读确认，缺少曲目不代表之前的写入失败。不要为了消除报错手动删除 `pending_update` 或一边重新运行一边改歌单。

## 6. 自定义和学习路径

| 想修改什么 | 路径 | 功能 |
| --- | --- | --- |
| 策展规则与输出文案 | `daily_dj.py` → `build_system_prompt()` | 固定规则，包含选歌标准、语言要求和 JSON 结构。改提示时保持程序需要的字段 |
| 每天提供给模型的输入 | `daily_dj.py` → `build_user_prompt()` | 拼入当天日期、区服、近期播放、反馈、入库、排重列表、画像与手填偏好 |
| 某一档不足时的补选 | `daily_dj.py` → `build_top_up_addendum()` | 追加缺口和已入选信息 |
| 想改候选的配比 | `daily_dj.py` → `allocate_categories()` | 代码默认 60/30/10；改代码时同步修改提示词说明 |
| 画像文字与学习时机 | `daily_dj.py` → `build_taste_profile_prompts()`，`TASTE_PROFILE_FIRST_THRESHOLD` / `TASTE_PROFILE_DELTA_THRESHOLD` | 前 5 次真实反馈变化触发首次摘要，之后每累计 15 次触发更新。摘要存在 `state.json` 的 `taste_profile.summary` |
| 模型、地区、计划时间 | `.env` 或 GitHub 设置；定时改 `.github/workflows/daily_dj.yml` | 区服决定查哪一个 Apple 曲库。相同歌曲在不同区服可能搜不到；程序按实际可用曲目校验 |

固定提示词保存在源码中，每天由程序调用。变化的是拼入用户提示的事实和画像。星标、加入资料库和「减少推荐」会影响后续的选歌上下文，程序也会在模型之外做黑名单和去重校验。显式「减少推荐」优先。滑删推断可以被之后的星标或入库纠正，查询状态不明确时不会仅凭滑删推断负面反馈。

可选的冷启动提示词。把整理结果填进 `LISTENER_PREFERENCES`，不要粘贴账号、密钥或歌单 ID。

> 请把我提供的音乐笔记整理成 5 句以内的选歌偏好，分别写喜欢的艺人或流派、常听语种、喜欢的编曲或氛围、希望探索的方向和明确想避开的内容。只写有依据的信息。缺项请留空，不要猜测。音乐笔记：[在这里填你愿意分享的信息]。

[开源致谢](ACKNOWLEDGEMENTS.md)
