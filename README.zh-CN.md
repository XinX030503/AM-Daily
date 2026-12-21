# Apple Music Daily DJ · 每日歌单轮转

简体中文 · [English](README.md)

用 GitHub Actions 生成每日推荐，校验歌曲在指定 Apple Music 区服是否可用，并把上一轮推荐归档到「近7天日推」。程序会回读确认新歌已加入后再移除旧歌，也会参考你的听歌反馈。

**[Use this template · 一键创建私有副本](https://github.com/XinX030503/apple-music-daily-dj-template/generate)**

## 部署到私有仓库

**[中文部署指南](GUIDE.zh-CN.md)** · [空白填写表](GUIDE.zh-CN.md#3-部署填写表) · [English guide](GUIDE.en.md)

1. 从模板创建自己的 **Private** 仓库。
2. 在 Apple Music 创建「今日推荐」和「近7天日推」两个个人资料库歌单。
3. 到私有仓库的 **Settings → Secrets and variables → Actions** 添加 `APPLE_USER_TOKEN`、`TODAY_PLAYLIST_ID`、`HISTORY_PLAYLIST_ID` 和 `LLM_API_KEY`。[部署指南](GUIDE.zh-CN.md#2-取得网页-token-和两个歌单-id)有网页取值步骤。

## 验证首次部署

1. 打开 **Actions → Apple Music Daily DJ → Run workflow**，选择默认分支，保持 `dry_run` 勾选、`force` 关闭。确认两张歌单通过只读检查，且曲目校验达标。
2. 关闭 Apple Music 自动入库，再取消勾选 `dry_run` 运行一次。到 Apple Music 核对「今日推荐」，确认 Actions 摘要显示写入已回读、最终状态已推送。
3. 此后每日定时自动启用。进入下一个业务日后，核对「近7天日推」是否收到上一轮曲目。要暂停定时，可将可选的仓库变量 `ENABLE_DAILY_SCHEDULE` 设为 `false`。

模板默认使用日区（`jp`）和模型 `gemini-4-helium`，请确认模型对你的账号可用。内置模块依赖 Apple Music 网页接口，详见 [Apple 接入说明](APPLE-ADAPTER.md)。运行后 `state.json` 会保留个人推荐历史，请保持仓库及其 Git 历史私有。

## 离线体验

安装 Git 和 Python 3.12。演示使用模拟数据和临时状态文件，无需账号或 API Key。

```sh
git clone https://github.com/XinX030503/apple-music-daily-dj-template.git apple-music-daily-dj
cd apple-music-daily-dj
python -m pip install -r requirements.txt
python scripts/demo.py
python -m unittest discover -s tests
```

如需配置本地运行，可用 `python scripts/configure.py` 创建被 Git 忽略的 `.env`。工具会留空凭据，也不会上传内容。

[开源致谢](ACKNOWLEDGEMENTS.md)
