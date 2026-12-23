# AM-Daily · 每日歌单轮转

简体中文 · [English](README.md)

AM-Daily 是一个 GitHub Actions 模板。它根据你的听歌习惯生成日推歌单，并在每日定时运行时将上一业务日的推荐收录到历史歌单。

**[Use this template · 一键创建私有副本](https://github.com/XinX030503/AM-Daily/generate)**

## 歌单如何自动生成

1. **整理听歌偏好。** 程序把最近播放、近期常听、资料库新增，以及星标和「减少推荐」等反馈写入提示词。你也可以[补充个人偏好或编辑提示词](GUIDE.zh-CN.md#手动更改歌单生成提示词)。
2. **生成候选。** 默认目标是 20 首，模型先给出 30 首候选。最终入选目标为 12 首贴合偏好、6 首关联探索、2 首大胆探索。
3. **校验并更新。** 程序核对歌曲在 Apple Music 区服是否可用，过滤近期重复和黑名单。确认新歌已加入后才移除今日歌单的旧曲目。有效曲目不足时，两张歌单保持原样。

想手动**刷新 AM-Daily** 时，到 **Actions → AM-Daily → Run workflow**，取消勾选 `dry_run`，勾选 `force`。手动运行只更新日推歌单。在 iPhone 上可以[从 iCloud 直接添加快捷指令](https://www.icloud.com/shortcuts/661b9eba70c24640b983a29f13f4ea1f)。按[设置指南](SHORTCUTS.zh-CN.md)在个人副本里填一次私有仓库、默认分支和 GitHub 令牌，以后点一下就能刷新。

## 部署前准备

### 关闭歌单歌曲自动入库

首次正式写入前，请在设备的音乐设置里关闭自动入库，避免加入歌单的曲目同时进入主资料库。

- **iPhone / iPad** · 打开 **设置 → App → 音乐**，关闭「添加播放列表歌曲」。参见 Apple 的 [iPhone](https://support.apple.com/zh-cn/guide/iphone/iph21addc265/ios) 和 [iPad](https://support.apple.com/zh-cn/guide/ipad/ipad4c0b7c27/ipados) 指南。
- **Mac** · 打开 **音乐 → 设置 → 高级**，在添加歌曲到资料库的选项下关闭「播放列表」。参见 Apple 的[音乐设置指南](https://support.apple.com/zh-cn/guide/music/mus3a4e3959/mac)。

### 创建两个歌单

使用有有效订阅的账号登录 [Apple Music 网页版](https://music.apple.com/)，在个人资料库中创建两个不同的歌单。首次部署可以先留空，**名称可以自行决定**。AM-Daily 根据各自的 `p.` 资料库歌单 ID 定位写入目标。

| GitHub Actions Secret | 对应的歌单用途 | 示例名称 |
| --- | --- | --- |
| `TODAY_PLAYLIST_ID` | 填日推歌单的 `p.` ID，用来接收最新一批推荐。 | 今日推荐 |
| `HISTORY_PLAYLIST_ID` | 填历史歌单的另一个 `p.` ID，用来归档定时任务收录的往期推荐。 | 近7天日推 |

修改现有歌单的标题或简介会保留原来的 ID。删除后重建歌单时，需要重新获取 ID 并更新对应的 Secret。

## 部署到私有仓库

**[中文部署指南](GUIDE.zh-CN.md)** · [空白填写表](GUIDE.zh-CN.md#3-部署填写表) · [English guide](GUIDE.en.md)

1. 从模板创建自己的 **Private** 仓库。
2. 到私有仓库的 **Settings → Secrets and variables → Actions** 添加 `APPLE_USER_TOKEN`、`TODAY_PLAYLIST_ID`、`HISTORY_PLAYLIST_ID` 和 `LLM_API_KEY`。[部署指南](GUIDE.zh-CN.md#2-取得网页-token-和两个歌单-id)有网页取值步骤。

## 验证首次部署

1. 打开 **Actions → AM-Daily → Run workflow**，选择默认分支，保持 `dry_run` 勾选、`force` 关闭。确认两张歌单通过只读检查，且曲目校验达标。
2. 确认已关闭自动入库，再取消勾选 `dry_run` 运行一次。到 Apple Music 核对日推歌单，确认 Actions 摘要显示写入已回读、最终状态已推送。
3. 原生定时默认关闭。要启用 GitHub 原生每日定时，在仓库 Variables 中将 `ENABLE_DAILY_SCHEDULE` 设为 `true`，并在下一次定时运行后检查历史歌单。

GitHub 原生定时可能延迟创建运行。可选用 [Cloudflare Workers Cron](infra/cloudflare/README.md) 提前触发。Cloudflare 定时可在变量留空时照常运行。将 `ENABLE_DAILY_SCHEDULE` 设为 `false` 可暂停 Cloudflare 定时，设为 `true` 才会启用 GitHub 原生定时。两路定时共用归档和按日去重逻辑。

模板默认使用日区（`jp`）和模型 `gemini-4-helium`，请确认模型对你的账号可用。内置模块依赖 Apple Music 网页接口，详见 [Apple 接入说明](APPLE-ADAPTER.md)。运行后 `state.json` 会保留个人推荐历史，请保持仓库及其 Git 历史私有。

## 离线体验

安装 Git 和 Python 3.12。演示使用模拟数据和临时状态文件，无需账号或 API Key。

```sh
git clone https://github.com/XinX030503/AM-Daily.git AM-Daily
cd AM-Daily
python -m pip install -r requirements-dev.txt
python scripts/demo.py
python -m unittest discover -s tests
python -m ruff check
```

如需配置本地运行，可用 `python scripts/configure.py` 创建被 Git 忽略的 `.env`。工具会留空凭据，也不会上传内容。

[开源致谢](ACKNOWLEDGEMENTS.md)
