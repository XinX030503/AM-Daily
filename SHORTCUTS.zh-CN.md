# iPhone 快捷指令 · AM-Daily Refresh

简体中文 · [English](SHORTCUTS.en.md)

先在自己的私有仓库[完成 AM-Daily 首次部署验证](GUIDE.zh-CN.md#4-新用户首次部署验证)。

## 从 iCloud 添加

**[添加 AM-Daily Refresh（iCloud）](https://www.icloud.com/shortcuts/661b9eba70c24640b983a29f13f4ea1f)**

1. 在 iPhone 上打开链接，按提示点「获取快捷指令」或「添加快捷指令」。
2. 在「快捷指令」App 中，点 **AM-Daily Refresh** 卡片右上角的「⋯」进入编辑。展开第一张「获取 URL 内容」卡片，在下表的三个位置填写自己的信息。

| 需要的信息 | 在哪里找 | 在快捷指令里填哪里 |
| --- | --- | --- |
| 私有仓库的所有者和仓库名 | 从 `github.com/OWNER/REPO` 取得 `OWNER/REPO`，例如 `my-account/music-daily`。所有者可以是个人账号或组织。 | **获取 URL 内容 → 顶部 URL**。只替换 `/repos/OWNER/REPO/` 中的 `OWNER/REPO`，保留其余地址。 |
| 私有仓库的默认分支 | 在私有仓库的 **Code** 页查看默认分支，例如 `main` 或 `rotation`。 | **获取 URL 内容 → 请求体 → `ref`**。模板填的是 `main`。如果你的默认分支是 `main`，保留原值即可。 |
| GitHub Fine-grained PAT | 按[下方步骤](#创建-github-访问令牌)为自己的私有仓库创建。 | **获取 URL 内容 → 头部 → `Authorization`**。将 `Bearer PASTE_YOUR_GITHUB_PAT_HERE` 中的占位符换成自己的令牌，保留 `Bearer` 和后面的一个空格。 |

填好后点「完成」。以后点一下 **AM-Daily Refresh** 就能提交刷新。令牌会保存在你的快捷指令里，到期或更换时才需要更新。如果首次运行询问网络访问权限，确认目标是 `api.github.com`。

**请将填入真实令牌的副本留作自用。** 令牌在编辑器中可见，也会随分享或导出而复制。请勿共享这份副本、导出文件或分享含令牌的截图。

## 运行与验证

模板默认执行正式刷新（`dry_run=False`、`force=True`）。收到通知表示 GitHub 已创建运行。到私有仓库的 **Actions → AM-Daily** 查看结果，运行成功后再回 Apple Music 查看歌单。

如果想先只读试跑，在 **获取 URL 内容 → 请求体 → `inputs`** 中设为 `dry_run=True`、`force=False`。在 Actions 确认试跑通过后，改回 `dry_run=False`、`force=True`。

手动刷新只更新 `TODAY_PLAYLIST_ID` 对应的日推歌单，定时任务会更新 `HISTORY_PLAYLIST_ID` 对应的历史歌单。两张歌单都可以自定义名称。歌单 ID、Apple Music 令牌和模型 API Key 都留在私有仓库的 Actions Secrets。

## 创建 GitHub 访问令牌

在 GitHub 打开 **头像 → Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**。

1. **Resource owner** 选私有仓库所属的账号或组织，并设置有效期。
2. **Repository access** 选 **Only select repositories**，只勾选自己的 AM-Daily 私有仓库。
3. **Repository permissions** 中将 **Actions** 设为 **Read and write**。生成后把令牌填入个人副本的 `Authorization`。组织仓库可能需要管理员批准。

参见 [GitHub 令牌管理](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens)。

## 按同样结构手动搭建

1. 新建快捷指令，添加 **获取 URL 内容**。将方法设为 `POST`，顶部填入下方地址，然后按上表替换 `OWNER/REPO`。

   ```text
   https://api.github.com/repos/OWNER/REPO/actions/workflows/daily_dj.yml/dispatches
   ```

   | 头部 | 值 |
   | --- | --- |
   | `Authorization` | `Bearer PASTE_YOUR_GITHUB_PAT_HERE`。在个人副本中换成你的令牌，保留前缀。 |
   | `Accept` | `application/vnd.github+json` |
   | `X-GitHub-Api-Version` | `2026-03-10` |

   **请求体**选 **JSON**。添加文本字段 `ref`，值为默认分支。再添加词典 `inputs`，在里面添加两个布尔字段 `dry_run`（`False`）和 `force`（`True`）。

2. 添加 **获取字典值**。把输入设为「获取 URL 内容」的输出，键填 `workflow_run_id`。
3. 添加 **如果**，条件为上一步的「字典值」**有任何值**。在「如果」分支添加 **显示通知**，提示已提交刷新。在「否则」分支添加 **显示提醒**，内容为「提交失败」，并在后面插入「获取 URL 内容」的输出。保留「结束如果」。
