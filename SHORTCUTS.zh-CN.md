# 在 iPhone 上手动刷新 AM-Daily

简体中文 · [English](SHORTCUTS.en.md)

快捷指令通过 GitHub Actions 启动你自己的 AM-Daily。正式手动刷新会为 `TODAY_PLAYLIST_ID` 对应的日推歌单重新选歌，同一天也可以刷新。`HISTORY_PLAYLIST_ID` 对应的历史归档由每日定时任务处理。先按[部署指南](GUIDE.zh-CN.md#4-新用户首次部署验证)在自己的**私有仓库**完成首次验证，再设置快捷指令。

## 1. 准备仓库信息和授权

| 项目 | 填什么 |
| --- | --- |
| `OWNER` | 你从模板创建的私有仓库所属账号或组织。 |
| `REPO` | 你的私有仓库名，省略 `.git`。 |
| `ref` | 从私有仓库首页进入 **Code** 时默认显示的分支。可能是 `main`、`rotation` 或你设置的其他名称。 |
| `daily_dj.yml` | 工作流文件名。沿用模板时无需改动。 |

在 GitHub 打开 **头像 → Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**。按以下方式创建一枚只供快捷指令使用的令牌。

1. **Resource owner** 选私有仓库所属的账号或组织。设置一个较短的有效期。
2. **Repository access** 选 **Only select repositories**，只勾选你的 AM-Daily 私有仓库。
3. **Repository permissions** 添加 **Actions → Read and write**，生成并保存到自己的密码管理器。若仓库属于组织，令牌可能需要管理员批准。

这枚令牌用于向 GitHub 发出运行请求。Apple Music 凭据、歌单 ID 和模型 API Key 保留在私有仓库的 Actions Secrets 中。查阅 [GitHub 的令牌管理说明](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens)和[工作流接口说明](https://docs.github.com/zh/rest/actions/workflows?apiVersion=2026-03-10#create-a-workflow-dispatch-event)。

## 2. 在「快捷指令」中配置请求

1. 新建指令，命名为 **刷新 AM-Daily**。添加 **请求输入**，输入类型选 **文本**，提示语可填「粘贴 GitHub 访问令牌」。默认答案留空。运行时从密码管理器粘贴令牌。
2. 添加 **URL**，填入下方地址，把 `OWNER` 和 `REPO` 换成自己的值。接着添加 **获取 URL 内容**，将它的 URL 输入选为上一项 **URL** 的输出。展开操作设置，把方法改成 **POST**。

   ```text
   https://api.github.com/repos/OWNER/REPO/actions/workflows/daily_dj.yml/dispatches
   ```

3. 在 **标头** 中添加以下三行。第三行先输入 `Bearer` 和一个空格，再插入第一步「请求输入」的输出变量。方括号中的说明无需输入。

   | 名称 | 值 |
   | --- | --- |
   | `Accept` | `application/vnd.github+json` |
   | `X-GitHub-Api-Version` | `2026-03-10` |
   | `Authorization` | `Bearer [请求输入的输出变量]` |

4. 将 **请求体** 设为 **JSON**。添加文本字段 `ref` 和词典字段 `inputs`。在 `inputs` 内添加两个**布尔值** `dry_run`、`force`，首次设为下面的值。把示例中的 `main` 换成自己的默认分支。

   ```json
   {
     "ref": "main",
     "inputs": {
       "dry_run": true,
       "force": false
     }
   }
   ```

5. 可以在请求之后添加 **获取词典值**，从「获取 URL 内容」的输出读取 `html_url`，再把该值传给 **打开 URL**。这样请求获 GitHub 接受后会打开本次运行页面。没有添加这两步时，也可到私有仓库的 **Actions → AM-Daily** 查看新运行。

Apple 的[快捷指令 API 指南](https://support.apple.com/zh-cn/guide/shortcuts/apd58d46713f/ios)说明了如何设置 POST 和 JSON 请求体。

## 3. 试跑后切换为正式刷新

1. 在「快捷指令」里运行一次。iOS 若询问是否允许连接，检查域名是 `api.github.com` 再允许。打开 GitHub 时，使用有权查看该私有仓库的账号登录。
2. 等 GitHub Actions 完成，查看 **Run AM-Daily (dry-run)** 日志，确认两张歌单通过只读检查，且曲目校验达标。试跑会调用模型，歌单与 `state.json` 保持原样。
3. 试跑通过后，编辑快捷指令，把 `dry_run` 关掉（`false`），把 `force` 打开（`true`）。运行一次后，在 Actions 摘要确认 Apple 写入已回读、最终状态已推送，再到 Apple Music 核对日推歌单。

接口返回 **HTTP 200** 表示 GitHub 已创建运行。歌单是否更新，要等运行完成后看摘要。请求超时或结果不明确时，先去 Actions 确认是否已有运行，再决定是否重试。

| 遇到的问题 | 检查项 |
| --- | --- |
| `401` | 检查令牌是否过期或已撤销，以及 `Bearer` 后是否插入了正确的变量。 |
| `403` 或 `404` | 检查仓库地址、工作流文件名、令牌是否选中了该仓库、是否有 **Actions: Read and write**，以及是否需要组织批准。 |
| `422` 或运行后作业显示跳过 | 检查 `ref` 是否是私有仓库的默认分支，以及 `inputs`、字段名和布尔类型是否正确。模板只会在私有仓库的默认分支执行歌单作业。 |

## 改用已有指令或分享模板

- **改用已有指令**时，替换请求中的仓库地址和 `ref`，删除写死的授权值，改为「请求输入」的变量。如果指令另有打开运行页面的动作，也检查它是否仍指向原仓库。按上面的只读参数验证后，再切回正式刷新。
- **分享通用副本**时，用仓库占位符和空白的令牌输入提示，保持只读试跑设置，不附带自己的私有仓库地址或任何凭据。如果希望接收者在导入时直接填写仓库和分支，可以把分支放在独立的**文本**操作里，把它的输出传给 `ref`，然后为 **URL** 和**文本**操作各加一个[导入问题](https://support.apple.com/zh-cn/guide/shortcuts/apdf330fd3a0/ios)。
- **已分享的副本内含令牌**时，先到 GitHub 撤销令牌，再用 iPhone 在 Safari 打开原 iCloud 链接，向下轻扫并点顶部的「打开」进入「快捷指令」。点右上角省略号，选择[停止共享](https://support.apple.com/zh-cn/guide/shortcuts/apdf01f8c054/ios)。已经导入的副本可能仍保留旧值，撤销令牌才能使旧值失效。

如果不想给 iPhone 配置令牌，也可以在 Safari 登录 GitHub，从私有仓库的 **Actions → AM-Daily → Run workflow** 手动刷新。
