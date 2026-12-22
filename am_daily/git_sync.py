"""Synchronize and durably persist playlist state through Git."""

from __future__ import annotations

import os
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .errors import (
    DailyDJError,
)
from .security import (
    logger,
    redact,
)
from .state import (
    load_state,
    parse_iso_date,
)
from .summary import (
    update_summary_file,
)
from .text import (
    clean_single_line,
)


def persist_state_to_remote(
    state_path: Path,
    *,
    branch: str | None = None,
    remote: str = "origin",
    repo_dir: Path | None = None,
) -> None:
    """把当前 state.json（含 POST 前的不确定写入意图）提交并推送到权威远端分支，并确认远端 tip。

    用于 Actions 的 `--persist-remote`：必须在发出任何 Apple POST 之前调用并成功返回，
    证明“可能写入的曲目 ID + 原 plan_id”已经存在于远端，而不是只落在 runner 本地。
    """
    path = Path(state_path).resolve()
    repo = (repo_dir or path.parent).resolve()
    branch_name = (branch if branch is not None else os.environ.get("STATE_BRANCH", "")).strip()
    if not branch_name or branch_name.startswith("-"):
        raise DailyDJError(
            "持久化写入意图失败：未提供有效的 STATE_BRANCH（应为要推送的远端分支名）"
        )

    git_env = dict(os.environ)
    git_env.setdefault("GIT_AUTHOR_NAME", "github-actions[bot]")
    git_env.setdefault("GIT_AUTHOR_EMAIL", "41898282+github-actions[bot]@users.noreply.github.com")
    git_env.setdefault("GIT_COMMITTER_NAME", "github-actions[bot]")
    git_env.setdefault(
        "GIT_COMMITTER_EMAIL", "41898282+github-actions[bot]@users.noreply.github.com"
    )

    def run_git(
        args: Sequence[str], *, binary: bool = False, check: bool = True
    ) -> subprocess.CompletedProcess[Any]:
        try:
            proc = subprocess.run(
                ["git", "-C", str(repo), *args],
                capture_output=True,
                text=not binary,
                encoding=None if binary else "utf-8",
                errors=None if binary else "replace",
                env=git_env,
                check=False,
            )
        except OSError as exc:
            raise DailyDJError(
                f"持久化写入意图失败：无法执行 git（{type(exc).__name__}）"
            ) from None
        if check and proc.returncode != 0:
            stderr = proc.stderr
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", errors="replace")
            detail = redact(clean_single_line(stderr or ""))[:240]
            raise DailyDJError(
                f"持久化写入意图失败（git {args[0]} 退出码 {proc.returncode}）"
                + (f"：{detail}" if detail else "")
            )
        return proc

    try:
        check = subprocess.run(
            ["git", "-C", str(repo), "check-ref-format", "--branch", branch_name],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise DailyDJError(f"持久化写入意图失败：无法执行 git（{type(exc).__name__}）") from None
    if check.returncode != 0:
        raise DailyDJError(f"持久化写入意图失败：分支名 {branch_name!r} 非法")

    top_output = str(run_git(["rev-parse", "--show-toplevel"]).stdout).strip()
    top = Path(top_output).resolve()
    try:
        rel_path = path.relative_to(top).as_posix()
    except ValueError:
        raise DailyDJError(
            f"持久化写入意图失败：{path.name} 不在 git 仓库 {top} 内，无法推送到远端"
        ) from None

    run_git(["add", "--", rel_path])
    diff = run_git(["diff", "--cached", "--quiet", "--", rel_path], check=False)
    if diff.returncode != 0:
        run_git(
            [
                "-c",
                "user.name=github-actions[bot]",
                "-c",
                "user.email=41898282+github-actions[bot]@users.noreply.github.com",
                "commit",
                "-m",
                "chore: persist in-flight write intent [skip ci]",
                "--",
                rel_path,
            ]
        )
        run_git(["pull", "--rebase", "--autostash", remote, branch_name])
        run_git(["push", remote, f"HEAD:refs/heads/{branch_name}"])

    head_state = run_git(["show", f"HEAD:{rel_path}"], binary=True).stdout
    try:
        work_state = path.read_bytes()
    except OSError as exc:
        raise DailyDJError(
            f"持久化写入意图失败：读取 {path.name} 失败（{type(exc).__name__}）"
        ) from None
    if not isinstance(head_state, bytes) or head_state.replace(
        b"\r\n", b"\n"
    ) != work_state.replace(b"\r\n", b"\n"):
        raise DailyDJError("持久化写入意图失败：HEAD 中的 state.json 与当前写入意图不一致")

    ls_remote = run_git(["ls-remote", remote, f"refs/heads/{branch_name}"]).stdout
    lines = [line for line in str(ls_remote).splitlines() if line.strip()]
    remote_sha = lines[0].split()[0] if lines else ""
    head_sha = str(run_git(["rev-parse", "HEAD"]).stdout).strip()
    if not remote_sha or remote_sha != head_sha:
        raise DailyDJError(
            f"持久化写入意图失败：远端 {remote}/{branch_name} tip "
            f"{remote_sha[:12] or '缺失'} 与本地提交 {head_sha[:12]} 不一致，"
            "无法确认不确定写入记录已存在于远端"
        )
    logger.info(
        "POST 前写入意图已确认存在于远端：%s/%s @ %s",
        remote,
        branch_name,
        head_sha[:12],
    )


def has_verified_update(state: Mapping[str, Any]) -> bool:
    """Only completed, read-back-verified updates can enable the schedule."""
    completed = state.get("last_completed_update")
    if not isinstance(completed, Mapping):
        return False
    plan_id = completed.get("plan_id")
    track_count = completed.get("track_count")
    return (
        isinstance(plan_id, str)
        and bool(plan_id.strip())
        and parse_iso_date(completed.get("date")) is not None
        and parse_iso_date(completed.get("completed_at")) is not None
        and type(track_count) is int
        and track_count > 0
    )


def sync_state_from_remote(
    *,
    repo_dir: Path | None = None,
    branch: str | None = None,
    remote: str = "origin",
    state_filename: str = "state.json",
) -> dict[str, Any]:
    """在读取状态或执行 Apple 写操作前，把工作区快进到权威远端分支的最新提交。

    适用于 GitHub Re-run 复用原触发提交的场景：
    1. fetch 指定远端分支，读取并校验 `<remote>/<branch>:state.json`；
    2. 仅当工作区干净且当前 HEAD 可快进时，执行 `git merge --ff-only <remote_commit>`
       （绝不强推、绝不 reset --hard 覆盖远端），使 state.json、恢复、计划保存与最终提交
       全部基于同一个远端分支提交；
    3. 同步失败、分支无 state.json、状态校验失败、历史分叉或工作区不干净都会抛
       DailyDJError 中止流程，不会拿旧快照继续。
    """
    repo = (repo_dir or Path.cwd()).resolve()
    branch_name = (branch if branch is not None else os.environ.get("STATE_BRANCH", "")).strip()
    if not branch_name or branch_name.startswith("-"):
        raise DailyDJError("同步远端状态失败：未提供有效的 STATE_BRANCH（应为要同步的远端分支名）")

    def run_git(args: Sequence[str], *, binary: bool = False) -> Any:
        try:
            proc = subprocess.run(
                ["git", "-C", str(repo), *args],
                capture_output=True,
                text=not binary,
                check=False,
            )
        except OSError as exc:
            raise DailyDJError(f"同步远端状态失败：无法执行 git（{type(exc).__name__}）") from None
        if proc.returncode != 0:
            stderr = proc.stderr
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", errors="replace")
            detail = redact(clean_single_line(stderr or ""))[:240]
            raise DailyDJError(
                f"同步远端状态失败（git {args[0]} 退出码 {proc.returncode}）"
                + (f"：{detail}" if detail else "")
            )
        return proc.stdout

    # 校验分支名，避免非法 ref 或选项注入
    try:
        check = subprocess.run(
            ["git", "-C", str(repo), "check-ref-format", "--branch", branch_name],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise DailyDJError(f"同步远端状态失败：无法执行 git（{type(exc).__name__}）") from None
    if check.returncode != 0:
        raise DailyDJError(f"同步远端状态失败：分支名 {branch_name!r} 非法")

    remote_ref = f"refs/remotes/{remote}/{branch_name}"
    run_git(
        [
            "fetch",
            "--no-tags",
            remote,
            f"refs/heads/{branch_name}:{remote_ref}",
        ]
    )
    commit = str(run_git(["rev-parse", "--verify", f"{remote_ref}^{{commit}}"])).strip()
    try:
        content = run_git(["show", f"{remote_ref}:{state_filename}"], binary=True)
    except DailyDJError:
        raise DailyDJError(
            f"同步远端状态失败：远端分支 {remote}/{branch_name} 中不存在 {state_filename}"
        ) from None
    if not isinstance(content, bytes) or not content.strip():
        raise DailyDJError(
            f"同步远端状态失败：远端分支 {remote}/{branch_name} 的 {state_filename} 为空"
        )

    # 先校验远端状态再移动工作区；校验失败时绝不覆盖本地/旧快照
    with tempfile.TemporaryDirectory(prefix="daily-dj-sync-") as td:
        validate_path = Path(td) / state_filename
        validate_path.write_bytes(content)
        try:
            validated = load_state(validate_path)
        except DailyDJError as exc:
            raise DailyDJError(
                f"同步远端状态失败：远端 {remote}/{branch_name} 的 {state_filename} 无法通过校验：{exc}"
            ) from None

    dirty = str(run_git(["status", "--porcelain", "--untracked-files=no"])).strip()
    if dirty:
        raise DailyDJError("同步远端状态失败：工作区存在未提交的已跟踪改动，拒绝快进到远端最新状态")

    # 只允许快进（当前触发提交必须是远端最新提交的祖先）；分叉/历史改写会失败并中止
    try:
        run_git(["merge", "--ff-only", "--no-edit", commit])
    except DailyDJError as exc:
        raise DailyDJError(
            f"同步远端状态失败：当前提交无法快进到远端 {remote}/{branch_name} @ {commit[:12]}"
            f"（可能历史分叉或被改写），已中止且未改动工作区：{exc}"
        ) from None
    merged_state_path = repo / state_filename
    try:
        merged_bytes = merged_state_path.read_bytes()
    except OSError as exc:
        raise DailyDJError(
            f"同步远端状态失败：快进后无法读取 {state_filename}（{type(exc).__name__}）"
        ) from None
    # Windows 本地可能因 autocrlf 产生 CRLF；比较时统一换行符
    if merged_bytes.replace(b"\r\n", b"\n") != content.replace(b"\r\n", b"\n"):
        raise DailyDJError(
            f"同步远端状态失败：快进后的 {state_filename} 与远端 {remote}/{branch_name} 内容不一致"
        )
    head_commit = str(run_git(["rev-parse", "HEAD"])).strip()
    if head_commit != commit:
        raise DailyDJError(
            f"同步远端状态失败：快进后 HEAD {head_commit[:12]} 与远端 {commit[:12]} 不一致"
        )

    pending = validated.get("pending_update")
    pending_plan_id = str(pending.get("plan_id") or "") if isinstance(pending, Mapping) else None
    pending_date = str(pending.get("date") or "") if isinstance(pending, Mapping) else None
    last_run = validated.get("last_run") if isinstance(validated.get("last_run"), Mapping) else {}
    info = {
        "branch": branch_name,
        "remote": remote,
        "remote_ref": remote_ref,
        "commit": commit,
        "pending_plan_id": pending_plan_id,
        "pending_date": pending_date,
        "last_run_date": str(last_run.get("date") or ""),
        "schedule_ready": has_verified_update(validated),
    }
    update_summary_file({"state_branch": branch_name, "state_commit": commit[:12]})
    logger.info(
        "已快进到权威远端状态：来源分支 %s/%s @ %s；state.json 中 pending_update=%s（日期 %s），last_run.date=%s",
        remote,
        branch_name,
        commit[:12],
        pending_plan_id or "无",
        pending_date or "-",
        info["last_run_date"] or "-",
    )
    return info
