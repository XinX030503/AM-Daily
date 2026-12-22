"""Render dry-run output and GitHub Actions job summaries."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

from .config import (
    Config,
)
from .constants import (
    ALLOWED_CATEGORIES,
    CATEGORY_LABELS,
    FEEDBACK_LOOKBACK_DAYS,
    RECENT_LIBRARY_KIND_LABELS,
    TASTE_PROFILE_DELTA_THRESHOLD,
    TASTE_PROFILE_FIRST_THRESHOLD,
)
from .models import (
    FeedbackScanResult,
    RecentLibraryRefresh,
    Recommendation,
    SelectionReport,
    TasteProfileUpdate,
)
from .security import (
    logger,
)
from .selection import (
    _pick_category,
)
from .text import (
    format_playlist_description,
)


def _format_dry_run_feedback(feedback_result: FeedbackScanResult) -> list[str]:
    lines = ["[反馈扫描]"]
    if feedback_result.last_today_count == 0:
        lines.append("- 滑删检测：上次今日快照为空（升级后首次运行），已跳过")
    elif feedback_result.manual_reset_detected:
        lines.append(
            f"- 滑删检测：防误判保护触发——上次 {feedback_result.last_today_count} 首中有 "
            f"{feedback_result.disappeared_count} 首消失（>80%），视为手动重置，不批量拉黑"
        )
    elif feedback_result.removed_from_today:
        names = "、".join(
            f"{c['title'] or c['catalog_id']}" for c in feedback_result.removed_from_today
        )
        lines.append(f"- 滑删候选（{len(feedback_result.removed_from_today)} 首）：{names}")
    else:
        lines.append(
            f"- 滑删检测：上次今日快照 {feedback_result.last_today_count} 首全部仍在，无滑删"
        )
    lines.append(
        f"- 本次共查询 {feedback_result.scanned_ids} 首（今日快照 + 近 {FEEDBACK_LOOKBACK_DAYS} 天已推荐）"
    )
    likes = feedback_result.likes
    dislikes = feedback_result.dislikes
    if likes:
        lines.append(f"- 正反馈 like（{len(likes)} 首）：")
        lines.extend(
            f"    + {e.title or '（未知歌名）'} — {e.artist or '（未知艺人）'}（{e.reason_labels() or 'like'}）"
            for e in likes
        )
    else:
        lines.append("- 正反馈 like：无")
    if dislikes:
        lines.append(f"- 负反馈 dislike（{len(dislikes)} 首）：")
        lines.extend(
            f"    - {e.title or '（未知歌名）'} — {e.artist or '（未知艺人）'}（{e.reason_labels() or 'dislike'}）"
            for e in dislikes
        )
    else:
        lines.append("- 负反馈 dislike：无")
    if feedback_result.newly_permanent:
        lines.append(
            f"- 新增永久黑名单 {len(feedback_result.newly_permanent)} 首："
            + "、".join(feedback_result.newly_permanent)
        )
    return lines


def _format_dry_run_library(library_refresh: RecentLibraryRefresh) -> list[str]:
    lines = ["[资料库近期新增]"]
    if not library_refresh.fetch_ok:
        lines.append("- 本次拉取 recently-added 失败，已按降级策略沿用本地缓存")
    lines.append(
        f"- 本次拉取 {library_refresh.fetched_count} 项，30 天缓存有效 {library_refresh.active_count} 项"
    )
    if library_refresh.prompt_items:
        lines.append("- 将注入选歌 Prompt 的【资料库近期新欢】：")
        for item in library_refresh.prompt_items:
            label = RECENT_LIBRARY_KIND_LABELS.get(item.kind, "条目")
            cid_part = f"（catalog_id={item.catalog_id}）" if item.catalog_id else ""
            lines.append(f"    · [{label}] {item.title} — {item.artist or '未知艺人'}{cid_part}")
    else:
        lines.append("- 近期新欢：无")
    if library_refresh.removed_absent:
        lines.append("- relate=library 复查发现已不在资料库（移出近期新欢，不拉黑）：")
        for item in library_refresh.removed_absent:
            lines.append(
                f"    · {item.title} — {item.artist or '未知艺人'}（catalog_id={item.catalog_id}）"
            )
    return lines


def _format_dry_run_taste(taste_update: TasteProfileUpdate) -> list[str]:
    lines = ["[动态品味画像]"]
    if not taste_update.triggered:
        lines.append(
            f"- 未触发压缩（累计反馈变化 {taste_update.total_feedback} 条，"
            f"已处理 {taste_update.processed_before} 条；首次阈值 {TASTE_PROFILE_FIRST_THRESHOLD}，"
            f"增量阈值 {TASTE_PROFILE_DELTA_THRESHOLD}）"
        )
    elif taste_update.updated:
        lines.append(
            f"- 已触发并更新（本批 {taste_update.batch_size} 条，累计处理 "
            f"{taste_update.processed_after} 条）：{taste_update.summary}"
        )
    else:
        lines.append(
            f"- 已触发但压缩失败（保留旧画像，不影响主流程）：{taste_update.error or '未知错误'}"
        )
    return lines


def _ratio_from_counts(counts: Mapping[str, Any]) -> dict[str, float]:
    normalized: dict[str, int] = {}
    for cat in ALLOWED_CATEGORIES:
        try:
            normalized[cat] = max(0, int(counts.get(cat, 0))) if isinstance(counts, Mapping) else 0
        except (TypeError, ValueError):
            normalized[cat] = 0
    total = sum(normalized.values())
    if total <= 0:
        return {cat: 0.0 for cat in ALLOWED_CATEGORIES}
    return {cat: round(normalized[cat] / total, 4) for cat in ALLOWED_CATEGORIES}


def _normalized_category_counts(counts: Mapping[str, Any] | None) -> dict[str, int]:
    result: dict[str, int] = {}
    for cat in ALLOWED_CATEGORIES:
        try:
            result[cat] = max(0, int(counts.get(cat, 0))) if isinstance(counts, Mapping) else 0
        except (TypeError, ValueError):
            result[cat] = 0
    return result


def _summary_file_path() -> Path | None:
    raw = os.environ.get("DAILY_DJ_SUMMARY_FILE", "").strip()
    return Path(raw) if raw else None


def update_summary_file(updates: Mapping[str, Any]) -> None:
    """更新 runner 本地的运行摘要数据文件（仅用于 Actions 摘要，绝不作为恢复记录）。"""
    path = _summary_file_path()
    if path is None:
        return
    try:
        data: dict[str, Any] = {}
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except (OSError, json.JSONDecodeError):
                data = {}
        data.update(dict(updates))
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        logger.warning("写入运行摘要数据失败（不影响主流程）：%s", type(exc).__name__)


def _load_summary_file() -> dict[str, Any]:
    path = _summary_file_path()
    if path is None or not path.exists():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _plan_summary_fields(plan: Mapping[str, Any]) -> dict[str, Any]:
    counts = {cat: 0 for cat in ALLOWED_CATEGORIES}
    for track in plan.get("target_tracks", []):
        if isinstance(track, Mapping):
            counts[_pick_category(str(track.get("category") or ""))] += 1
    return {
        "plan_id": str(plan.get("plan_id") or ""),
        "pending_date": str(plan.get("date") or ""),
        "valid_tracks": len(plan.get("target_tracks", [])),
        "category_counts": counts,
        "quota_counts": _normalized_category_counts(plan.get("quota_counts")),
        "category_ratio": _ratio_from_counts(counts),
        "degraded": list(plan.get("degraded") or []),
        "apple_verified": False,
    }


def render_run_summary(
    summary: Mapping[str, Any],
    *,
    prepare_outcome: str = "",
    apply_outcome: str = "",
    git_plan_status: str = "",
    git_final_status: str = "",
    git_recovery_status: str = "",
) -> str:
    """生成 Actions 运行摘要：只含计数与状态，不含任何歌名、艺人或听歌记录。"""
    action = str(summary.get("action") or "")
    action_labels = {
        "prepared": "已生成并持久化更新计划",
        "resume_pending": "发现同日未完成计划，继续原计划",
        "stale_recovered": "已续跑跨日未完成计划",
        "recovered": "未完成计划已在恢复阶段执行并完成回读核对",
        "recovered_completed": "未完成计划已恢复完成，今日无需新计划",
        "recovery_required": "存在未完成计划，等待恢复阶段执行（prepare 未写入 Apple Music）",
        "scheduled_recovery_required": "刷新AM日推已停止，等待定时任务恢复未完成的计划",
        "completed_skip": "今日已完成，同日重复运行跳过",
        "applied": "已执行并完成回读核对",
        "apply_failed": "执行中断，恢复计划保留待续跑",
        "dry_run": "DRY RUN（只读，未写入）",
    }
    if action == "applied" and summary.get("stale_recovered"):
        result_text = "跨日未完成计划已在恢复阶段续跑；今日更新已执行并完成回读核对"
    elif action == "prepared" and summary.get("stale_recovered"):
        result_text = "跨日未完成计划已在恢复阶段续跑；今日新计划已持久化待执行"
    else:
        result_text = action_labels.get(action, "状态未知")
    if prepare_outcome == "failure" and action in {"stale_recovered", "recovered"}:
        result_text = "未完成计划已恢复并落盘，但今日准备阶段失败（未为今天创建新计划）"
    elif prepare_outcome == "failure" and action not in {
        "apply_failed",
        "recovered_completed",
    }:
        result_text = "准备阶段失败（未执行 Apple 写入）"
    if apply_outcome == "failure" and action not in {
        "completed_skip",
        "recovered_completed",
    }:
        result_text = action_labels["apply_failed"]
    if git_plan_status == "failed" and not summary.get("apple_verified"):
        result_text = "更新计划未能推送到远端，未执行本次 Apple 写入"

    counts = _normalized_category_counts(summary.get("category_counts"))
    total_counts = sum(counts.values())
    if total_counts > 0:
        ratio_text = " / ".join(
            f"{CATEGORY_LABELS[cat]} {counts[cat]}（{counts[cat] / total_counts * 100:.1f}%）"
            for cat in ALLOWED_CATEGORIES
        )
    else:
        ratio_text = "暂无"
    valid = summary.get("valid_tracks")
    target = summary.get("target_tracks")
    valid_text = f"{valid} / {target}" if valid is not None and target is not None else "暂无"
    degraded_raw = summary.get("degraded")
    degraded_items = (
        [str(x) for x in degraded_raw if str(x).strip()] if isinstance(degraded_raw, list) else []
    )
    degraded_text = "、".join(dict.fromkeys(degraded_items)) if degraded_items else "无"

    if summary.get("apple_verified") is True:
        apple_status = "已确认（回读与更新计划一致）"
    elif action == "scheduled_recovery_required":
        apple_status = "未执行（手动刷新不会改动近7天日推）"
    elif action == "completed_skip":
        apple_status = "跳过（同日已完成，未重复写入）"
    elif git_plan_status == "failed":
        apple_status = "未执行（更新计划未能推送到远端）"
    elif action == "apply_failed" or apply_outcome == "failure":
        apple_status = "未确认（执行中断，恢复计划已保留）"
    elif action in {
        "prepared",
        "resume_pending",
        "stale_recovered",
        "recovery_required",
    }:
        apple_status = "未确认（计划已持久化，等待 apply 执行）"
    else:
        apple_status = "未确认"

    git_labels = {
        "confirmed": "已推送确认",
        "unchanged": "无变化（远端已一致）",
        "skipped": "已跳过",
        "failed": "失败",
        "": "未知",
    }

    def _git_label(raw: str) -> str:
        return git_labels.get(raw, raw or "未知")

    git_parts: list[tuple[str, str]] = []
    if git_recovery_status:
        git_parts.append(("恢复记录", git_recovery_status))
    if git_plan_status:
        git_parts.append(("计划记录", git_plan_status))
    if git_final_status:
        git_parts.append(("最终 state", git_final_status))
    if any(status == "failed" for _, status in git_parts):
        git_detail = "；".join(f"{label}：{_git_label(status)}" for label, status in git_parts)
        git_text = f"未确认（{git_detail}）"
    elif git_parts:
        git_detail = "；".join(f"{label}：{_git_label(status)}" for label, status in git_parts)
        git_text = f"已确认（{git_detail}）"
    else:
        git_text = "未知（缺少 Git 步骤状态）"

    date_text = str(summary.get("date") or "未知")
    plan_id = str(summary.get("plan_id") or "-")
    stale_note = "是" if summary.get("stale_recovered") else "否"
    source_branch = str(summary.get("state_branch") or "").strip()
    source_commit = str(summary.get("state_commit") or "").strip()
    source_line = (
        f"| 状态来源 | {source_branch} @ {source_commit or '未知提交'} |"
        if source_branch
        else "| 状态来源 | 未同步（本地 / dry-run） |"
    )
    lines = [
        "### AM-Daily 运行摘要",
        "",
        "| 项目 | 状态 |",
        "| --- | --- |",
        f"| 东京日期 | {date_text} |",
        source_line,
        f"| 运行结果 | {result_text} |",
        f"| 有效曲目数 / 目标 | {valid_text} |",
        f"| 最终分类比例 | {ratio_text} |",
        f"| 降级项 | {degraded_text} |",
        f"| Apple 写入 | {apple_status} |",
        f"| Git 状态 | {git_text} |",
        f"| 跨日续跑 | {stale_note} |",
        f"| 计划 ID | {plan_id} |",
        "",
    ]
    return "\n".join(lines)


def write_github_step_summary(env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    summary: dict[str, Any] = {}
    raw_path = env.get("DAILY_DJ_SUMMARY_FILE", "").strip()
    if raw_path:
        try:
            loaded = json.loads(Path(raw_path).read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                summary = loaded
        except (OSError, json.JSONDecodeError):
            summary = {}
    markdown = render_run_summary(
        summary,
        prepare_outcome=env.get("PREPARE_OUTCOME", ""),
        apply_outcome=env.get("APPLY_OUTCOME", ""),
        git_plan_status=env.get("GIT_PLAN_STATUS", ""),
        git_final_status=env.get("GIT_FINAL_STATUS", ""),
        git_recovery_status=env.get("GIT_RECOVERY_STATUS", ""),
    )
    step_summary_path = env.get("GITHUB_STEP_SUMMARY", "").strip()
    if step_summary_path:
        try:
            with open(step_summary_path, "a", encoding="utf-8") as handle:
                handle.write(markdown + "\n")
        except OSError as exc:
            logger.warning("写入 GITHUB_STEP_SUMMARY 失败：%s", type(exc).__name__)
    else:
        print(markdown)
    return 0


def _print_dry_run(
    *,
    config: Config,
    today: date,
    theme: str,
    intro: str,
    picks: Sequence[Recommendation],
    feedback_result: FeedbackScanResult | None = None,
    library_refresh: RecentLibraryRefresh | None = None,
    taste_update: TasteProfileUpdate | None = None,
    selection_report: SelectionReport | None = None,
    pending_notice: str = "",
    printer: Callable[[str], Any] = print,
) -> None:
    description = format_playlist_description(today, theme, intro)
    lines = [
        "",
        "=" * 62,
        "今日推荐（DRY RUN，仅调试，不修改任何歌单与 state.json）",
        "=" * 62,
        f"日期：{today.isoformat()}    区服：{config.apple_storefront}",
    ]
    if pending_notice:
        lines.append(f"注意：{pending_notice}")
    if feedback_result is not None:
        lines.extend(_format_dry_run_feedback(feedback_result))
    if library_refresh is not None:
        lines.extend(_format_dry_run_library(library_refresh))
    if taste_update is not None:
        lines.extend(_format_dry_run_taste(taste_update))
    lines.extend(
        [
            "",
            "[今日拟推荐歌单]",
            f"主题：{theme}",
            f"简介：{intro}",
            f"歌单简介：{description}",
        ]
    )
    if selection_report is not None:
        counts = selection_report.actual_counts
        total = sum(counts.values()) or 1
        lines.append(
            "最终分类比例："
            + " / ".join(
                f"{CATEGORY_LABELS[cat]} {counts.get(cat, 0)}（{counts.get(cat, 0) / total * 100:.1f}%）"
                for cat in ALLOWED_CATEGORIES
            )
            + f"（配额 {selection_report.quota_counts}；补选 {'已使用' if selection_report.top_up_used else '未使用'}；其他档补齐 {sum(selection_report.fallback_added.values())} 首）"
        )
    lines.append(f"拟写入曲目（{len(picks)}/{config.daily_track_count} 首）：")
    for idx, pick in enumerate(picks, start=1):
        line = (
            f"{idx:2d}. {pick.title} — {pick.artist}"
            f"  [{CATEGORY_LABELS.get(pick.category, '推荐')}]"
            f"  (catalog_id={pick.catalog_id})"
        )
        if pick.album:
            line += f"  《{pick.album}》"
        if pick.reason:
            line += f"  理由：{pick.reason}"
        lines.append(line)
    lines.extend(["=" * 62, ""])
    printer("\n".join(lines))
