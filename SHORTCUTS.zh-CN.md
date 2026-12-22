# 搭建 iPhone「AM 日推刷新」快捷指令

简体中文 · [English](SHORTCUTS.en.md)

先在自己的私有仓库[完成 AM-Daily 首次部署验证](GUIDE.zh-CN.md#4-新用户首次部署验证)。

## 直接导入

**[下载 AM-Daily-Refresh.shortcut](https://github.com/XinX030503/AM-Daily/raw/refs/heads/rotation/shortcuts/AM-Daily-Refresh.shortcut)**

1. 在 iPhone 的 Safari 下载。点下载项，或在「文件」App 的下载目录中打开 `AM-Daily-Refresh.shortcut`，进入「快捷指令」的添加流程。
2. 在导入界面填入**私有仓库**（格式为 `OWNER/REPO`，例如 `my-account/music-daily`，省略 `https://github.com/`）和**默认分支**（例如 `main` 或 `rotation`）。之后可以编辑指令顶部的两张「文本」卡片，修改相同的值。
3. 打开刚添加的快捷指令的编辑界面。在顶部第三张「文本」卡片，把 `PASTE_YOUR_GITHUB_PAT_HERE` 换成自己的 [GitHub Fine-grained PAT](#创建-github-访问令牌)，点「完成」。这里只填令牌本身。之后点一下就能刷新，只在令牌到期或更换时回来更新。如果首次运行询问网络访问权限，确认目标是 `api.github.com`。

**带真实令牌的副本只供自己使用。** 「文本」卡片里的令牌在编辑器中可见，也会随共享副本导出。请勿为这个副本创建 iCloud 分享链接、导出文件或分享截图。

下载版默认**正式刷新日推歌单**。如果要先只读试跑，在「获取 URL 内容」的 **请求体 → `inputs`** 中把 `dry_run` 设为 `True`、`force` 设为 `False`。收到通知表示 GitHub 已建立运行，可在私有仓库的 **Actions → AM-Daily** 查看结果。

## 手动搭建

下面按 iPhone 编辑器里的动作顺序说明。手动搭建时，仓库地址直接填在「获取 URL 内容」卡片顶部。

### 只需准备这四项

| 个人信息 | 去哪里找 | 填在哪里 |
| --- | --- | --- |
| `OWNER` · 仓库所有者 | 私有仓库地址 `github.com/OWNER/REPO` 的第一段。可以是你的 GitHub 用户名或组织名。 | **获取 URL 内容 → 顶部 URL**，替换 `/repos/OWNER/REPO/` 里的 `OWNER`。 |
| `REPO` · 私有仓库名 | 同一地址的第二段，省略 `.git`。 | **获取 URL 内容 → 顶部 URL**，替换同一地址里的 `REPO`。 |
| 默认分支名 | 私有仓库 **Code** 页默认显示的分支，例如 `main` 或 `rotation`。 | **获取 URL 内容 → 请求体 → `ref`**，类型选**文本**。 |
| GitHub Fine-grained PAT | 按[下方步骤](#创建-github-访问令牌)创建。 | 在个人副本的 **文本** 卡片里填一次。**获取 URL 内容 → 头部 → `Authorization`** 引用这张卡片的输出。 |

Apple Music 的 `APPLE_USER_TOKEN`、`TODAY_PLAYLIST_ID`、`HISTORY_PLAYLIST_ID` 和模型的 `LLM_API_KEY` 都留在私有仓库的 **Actions Secrets**。快捷指令只向 GitHub 提交运行请求。

## 按顺序添加动作

### 1. 获取 URL 内容

新建快捷指令，命名为「AM 日推刷新」，添加 **获取 URL 内容**。点卡片顶部的蓝色 URL 字段，填入这一行，把 `OWNER` 和 `REPO` 换成自己的值。

```text
https://api.github.com/repos/OWNER/REPO/actions/workflows/daily_dj.yml/dispatches
```

展开卡片，把**方法**设为 `POST`。点开**头部**，添加下面三行。

| 键 | 值 |
| --- | --- |
| `Accept` | `application/vnd.github+json` |
| `X-GitHub-Api-Version` | `2026-03-10` |
| `Authorization` | `Bearer ` 后接「文本」卡片的输出变量 |

在请求卡片上方插入一个 **文本** 动作，在个人副本里粘贴自己的令牌。回到 `Authorization` 的值，先输入 `Bearer` 和一个空格，再用「选择变量」插入上方「文本」的输出。

将**请求体**设为 `JSON`。点「添加新字段」，在顶层添加 `ref`（**文本**）和 `inputs`（**词典**）。点开 `inputs`，添加两项**布尔值**。

| 位置 | 首次只读试跑 | 日常刷新 |
| --- | --- | --- |
| `ref` | 你的私有仓库默认分支 | 同左 |
| `inputs → dry_run` | `True` | `False` |
| `inputs → force` | `False` | `True` |

沿用项目模板时，`daily_dj.yml`、请求头名称和两个 `inputs` 字段名保持原样。可参考 Apple 的[快捷指令 API 指南](https://support.apple.com/zh-cn/guide/shortcuts/apd58d46713f/ios)。

### 2. 获取 `workflow_run_id` 的字典值

在请求卡片下面添加 **获取字典值**（有的版本显示「获取词典值」）。把输入选为「获取 URL 内容」的**输出变量**，把键填为 `workflow_run_id`。编辑器可能用蓝色 URL 片段显示这个变量。选中带绿色动作图标的输出即可，地址无需再填一次。

### 3. 如果字典值有任何值

加一个 **如果**，输入选上一张卡片的「字典值」，条件选**有任何值**。把接下来的两个动作放进对应分支。

| 放在哪里 | 动作 | 可直接填写的文案 |
| --- | --- | --- |
| **如果**下面 | **显示通知** | 已提交 AM 日推刷新。运行完成后，请到 Apple Music 查看日推歌单。 |
| **否则**下面 | **显示提醒** | 未收到 GitHub 运行 ID。请到私有仓库的 Actions 查看是否已有运行。 |

如果希望像原指令一样在提醒中附上 GitHub 的响应，可以在「显示提醒」文案后插入第 1 步的**输出变量**。保留最后的**结束如果**。网络请求出错时，「获取 URL 内容」本身可能直接报错，届时先查仓库的 **Actions → AM-Daily** 再决定是否重试。

## 验证后切换为日常刷新

1. 用只读设置运行一次 (`dry_run=True`、`force=False`)。如果 iPhone 询问网络访问权限，确认域名是 `api.github.com`。
2. 在自己的私有仓库打开 **Actions → AM-Daily**，等待本次运行完成，查看 **Run AM-Daily (dry-run)** 的日志是否通过。拿到 `workflow_run_id` 说明 GitHub 已接收并创建运行。试跑不会写入歌单。
3. 试跑通过后，在 **获取 URL 内容 → 请求体 → `inputs`** 中切换为 `dry_run=False`、`force=True`。日常刷新只替换 `TODAY_PLAYLIST_ID` 对应的日推歌单，`HISTORY_PLAYLIST_ID` 对应的历史归档由定时任务处理。

## 创建 GitHub 访问令牌

打开 GitHub **头像 → Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**。

1. **Resource owner** 选私有仓库所属的账号或组织，并设置较短的有效期。
2. **Repository access** 选 **Only select repositories**，只选自己的 AM-Daily 私有仓库。
3. **Repository permissions** 中把 **Actions** 设为 **Read and write**，生成后保存到自己的密码管理器。组织仓库可能需要管理员批准。

参见 [GitHub 令牌管理](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens)和[工作流接口](https://docs.github.com/en/rest/actions/workflows?apiVersion=2026-03-10#create-a-workflow-dispatch-event)。

要生成通用 iCloud 入口，请从上方下载发布版，添加时原样保留 `OWNER/REPO` 和示例分支 `main`，并确认第三张「文本」仍是 `PASTE_YOUR_GITHUB_PAT_HERE`。无需运行。点**共享 → 拷贝 iCloud 链接**。如果旧分享里写入过真实令牌，请先在 GitHub 撤销，再[停止共享原快捷指令](https://support.apple.com/zh-cn/guide/shortcuts/apdf01f8c054/ios)。
