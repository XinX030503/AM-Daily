"""Build and apply resumable playlist update plans."""

from __future__ import annotations

import time
import uuid
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from typing import Any

from .apple import (
    AppleAdapter,
)
from .constants import (
    ALLOWED_CATEGORIES,
    AMBIGUOUS_RESEND_AFTER_HOURS,
    APPEND_CONFIRM_DELAYS,
    PLAN_APPEND_MAX_ROUNDS,
    PLAN_REMOVE_MAX_ROUNDS,
)
from .errors import (
    AppleMusicError,
    PlanApplyError,
)
from .models import (
    LibraryTrack,
    PlanApplyResult,
    Recommendation,
    SelectionReport,
)
from .rotation import (
    _ambiguous_marker_hint,
    _catalog_counter,
    _claim_resend,
    _missing_from_ids,
    _persist_cleared_intent_best_effort,
    _persist_intent_or_raise,
    _plan_now_iso,
    _poll_for_missing_ids,
    _write_error_may_have_written,
    archive_yesterday_tracks,
    cleanup_expired_history,
)
from .security import (
    logger,
    redact,
)
from .state import (
    parse_iso_date,
    prune_history_state,
    prune_recommended_ledger,
)
from .text import (
    clean_single_line,
    format_playlist_description,
)


def build_update_plan(
    *,
    run_date: date,
    theme: str,
    intro: str,
    picks: Sequence[Recommendation],
    original_tracks: Sequence[LibraryTrack],
    report: SelectionReport | None,
    degraded: Sequence[str],
    archive_history: bool,
    archive_tracks: Sequence[Mapping[str, str]],
) -> dict[str, Any]:
    now_iso = _plan_now_iso()
    description = format_playlist_description(run_date, theme, intro)
    plan: dict[str, Any] = {
        "plan_id": f"{run_date.isoformat()}-{uuid.uuid4().hex[:8]}",
        "date": run_date.isoformat(),
        "archive_history": archive_history,
        "archive_tracks": [dict(track) for track in archive_tracks],
        "theme": theme,
        "intro": intro,
        "description": description,
        "target_tracks": [
            {
                "catalog_id": pick.catalog_id,
                "title": pick.title,
                "artist": pick.artist,
                "album": pick.album,
                "reason": pick.reason,
                "category": pick.category,
                "url": pick.url,
                "requested_title": pick.requested_title,
                "requested_artist": pick.requested_artist,
            }
            for pick in picks
        ],
        "original_tracks": [
            {
                "library_id": track.library_id,
                "catalog_id": track.catalog_id,
                "title": track.title,
                "artist": track.artist,
                "album": track.album,
            }
            for track in original_tracks
        ],
        "quota_counts": dict(report.quota_counts) if report else {},
        "category_counts": dict(report.actual_counts) if report else {},
        "degraded": list(dict.fromkeys(d for d in degraded if d)),
        "created_at": now_iso,
        "updated_at": now_iso,
        "append_ambiguous": [],
        "archive_ambiguous": [],
        "ambiguous_at": "",
        "resent": [],
    }
    return plan


def plan_date_of(plan: Mapping[str, Any]) -> date:
    plan_date = parse_iso_date(plan.get("date"))
    if plan_date is None:
        raise PlanApplyError("更新计划日期非法，无法执行")
    return plan_date


def is_completed_for_date(state: Mapping[str, Any], day: date, *, scheduled: bool = False) -> bool:
    """分别检查当天定时更新和最近一次歌单更新的完成记录。"""
    if state.get("pending_update"):
        return False
    day_iso = day.isoformat()
    if scheduled:
        return state.get("last_scheduled_date") == day_iso
    completed = state.get("last_completed_update")
    if isinstance(completed, Mapping) and completed.get("date") == day_iso:
        return True
    last_run = state.get("last_run")
    return isinstance(last_run, Mapping) and last_run.get("date") == day_iso


def _library_tracks_from_plan(plan: Mapping[str, Any], field_name: str) -> list[LibraryTrack]:
    tracks: list[LibraryTrack] = []
    for raw in plan.get(field_name, []):
        if not isinstance(raw, Mapping):
            continue
        tracks.append(
            LibraryTrack(
                library_id=str(raw.get("library_id") or ""),
                catalog_id=str(raw.get("catalog_id") or ""),
                title=str(raw.get("title") or ""),
                artist=str(raw.get("artist") or ""),
                album=str(raw.get("album") or ""),
            )
        )
    return tracks


def _archive_snapshot(
    state: Mapping[str, Any], original_tracks: Sequence[LibraryTrack], run_date: date
) -> list[dict[str, str]]:
    tracks = list(state["deferred_archive_tracks"])
    # 手动刷新即使发生在定时运行前，也只保留跨日旧歌，避免当天的中间版本进入历史。
    previous = state.get("last_completed_update") or state.get("last_run") or {}
    if previous.get("date") != run_date.isoformat():
        tracks.extend(
            {
                "library_id": track.library_id,
                "catalog_id": track.catalog_id,
                "title": track.title,
                "artist": track.artist,
                "album": track.album,
            }
            for track in original_tracks
        )
    unique = {}
    for track in tracks:
        key = (
            ("catalog", track["catalog_id"])
            if track["catalog_id"]
            else ("library", track["library_id"])
        )
        unique.setdefault(key, track)
    return list(unique.values())


def _missing_target_ids(
    target_tracks: Sequence[Mapping[str, Any]], current_tracks: Sequence[LibraryTrack]
) -> list[str]:
    available = _catalog_counter(current_tracks)
    missing: list[str] = []
    for track in target_tracks:
        cid = str(track.get("catalog_id") or "")
        if not cid:
            continue
        if available[cid] > 0:
            available[cid] -= 1
        else:
            missing.append(cid)
    return missing


def _old_tracks_safe_to_remove(
    current_tracks: Sequence[LibraryTrack],
    plan: Mapping[str, Any],
    target_counts: Counter[str],
) -> list[LibraryTrack]:
    """确认当前歌单完全可解释、且移除旧歌后恰好等于目标歌单；否则抛错停止删除。"""
    original_lib_ids = {
        str(t.get("library_id") or "").strip()
        for t in plan.get("original_tracks", [])
        if isinstance(t, Mapping) and str(t.get("library_id") or "").strip()
    }
    original_catalogs = {
        str(t.get("catalog_id") or "").strip()
        for t in plan.get("original_tracks", [])
        if isinstance(t, Mapping) and str(t.get("catalog_id") or "").strip()
    }
    allowed_catalogs = set(target_counts) | original_catalogs
    for track in current_tracks:
        if not track.catalog_id:
            # 计划快照内的旧条目（例如本地/无法映射 catalog 的歌）可按 library_id 安全移除；
            # 计划外且缺 catalog_id 的条目无法解释，必须停止删除。
            if track.library_id and track.library_id in original_lib_ids:
                continue
            raise PlanApplyError(
                "今日歌单中存在计划外或缺少 catalog_id 的条目，无法确认歌单完整性；已停止删除旧歌并保留恢复计划"
            )
        if track.catalog_id not in allowed_catalogs:
            raise PlanApplyError(
                "今日歌单中存在更新计划之外的曲目（可能被手动修改），已停止删除旧歌并保留恢复计划"
            )
    old_to_remove = [
        track
        for track in current_tracks
        if track.library_id in original_lib_ids
        and (not track.catalog_id or track.catalog_id not in target_counts)
    ]
    predicted = _catalog_counter(current_tracks)
    for track in old_to_remove:
        predicted[track.catalog_id] -= 1
    predicted = +predicted  # 去掉计数 <= 0 的键
    if predicted != target_counts:
        raise PlanApplyError(
            "按更新计划移除旧歌后无法恰好得到目标歌单（可能被手动修改、存在重复项或条目无法移除），已停止删除旧歌并保留恢复计划"
        )
    return old_to_remove


def apply_update_plan(
    apple: AppleAdapter,
    state: dict[str, Any],
    plan: dict[str, Any],
    *,
    today: date,
    today_playlist_id: str,
    history_playlist_id: str,
    history_retention_days: int,
    dedupe_days: int,
    sleep: Callable[[float], None] = time.sleep,
    persist_intent: Callable[[], None] | None = None,
) -> PlanApplyResult:
    """幂等执行已持久化的更新计划。

    顺序：定时计划归档旧歌快照并清理历史 -> 追加缺失新歌并回读 -> 核对可安全移除旧歌 ->
    移除旧歌并回读确认 -> 更新简介 -> 更新 state（由调用方原子落盘）。
    任何不确定情况都在删除旧歌前中止，并让 pending_update 保持待恢复状态。
    """
    plan_id = str(plan.get("plan_id") or "")
    plan_date = plan_date_of(plan)
    plan_date_iso = plan_date.isoformat()
    description = clean_single_line(plan.get("description")) or format_playlist_description(
        plan_date, str(plan.get("theme") or ""), str(plan.get("intro") or "")
    )
    target_tracks = [t for t in plan.get("target_tracks", []) if isinstance(t, Mapping)]
    target_counts = Counter(str(t.get("catalog_id") or "") for t in target_tracks)
    if not target_tracks or any(not cid for cid in target_counts):
        raise PlanApplyError("更新计划的目标曲目为空或缺少 catalog_id，已中止")

    def read_today(stage: str) -> list[LibraryTrack]:
        try:
            return apple.get_library_playlist_tracks(today_playlist_id)
        except Exception as exc:  # noqa: BLE001 - 歌单读取失败/不完整必须停止删除
            raise PlanApplyError(
                f"{stage}读取今日歌单失败或结果不完整（{type(exc).__name__}），"
                f"已停止删除旧歌并保留恢复计划：{redact(str(exc))}"
            ) from None

    # 1. 仅定时计划读取、追加或清理「近7天日推」，归档来源固定为保存的旧歌快照。
    archive_history = plan["archive_history"]
    archived = history_deleted = 0
    if archive_history:
        try:
            existing_history = apple.get_library_playlist_tracks(history_playlist_id)
            archive_stats = archive_yesterday_tracks(
                apple,
                state,
                yesterday_tracks=_library_tracks_from_plan(plan, "archive_tracks"),
                existing_history_tracks=existing_history,
                history_playlist_id=history_playlist_id,
                today=today,
                safe_append=True,
                plan=plan,
                sleep=sleep,
                persist_intent=persist_intent,
            )
            archived = archive_stats["archived"]
            history_before_prune = state.get("history", [])
            expired_entries = prune_history_state(state, today, history_retention_days)
            try:
                history_deleted = cleanup_expired_history(
                    apple,
                    state,
                    expired_entries=expired_entries,
                    history_playlist_id=history_playlist_id,
                    history_retention_days=history_retention_days,
                )
            except Exception:
                # 失败路径仍可能落盘 state；删除未成功就必须保留过期记录，供下次继续清理
                state["history"] = history_before_prune
                raise
        except PlanApplyError:
            raise
        except Exception as exc:  # noqa: BLE001 - 归档/清理失败时今日歌单尚未改动
            raise PlanApplyError(
                f"归档旧歌或清理「近7天日推」失败（{type(exc).__name__}），「今日推荐」尚未改动，"
                f"更新计划保持待恢复：{redact(str(exc))}"
            ) from None
    else:
        logger.info("刷新AM日推：仅更新「今日推荐」，跳过「近7天日推」归档和清理")

    # 2. 追加缺失的新歌：POST 前必须先持久化“可能写入的 ID + plan_id”，再做有上限只读确认
    #    - 已经发出且结果不确定的批次（append_ambiguous）后续先做只读确认，超过等待期仍缺失才补发；
    #    - 仅当请求被明确证明未送达/被拒绝时，才在同一意图下安全重试；
    #    - 任何确认失败/窗口结束仍缺失都会保留计划并停止，不删除旧歌。
    current = read_today("更新开始前")
    prior_raw = plan.get("append_ambiguous")
    prior_marker = (
        list(dict.fromkeys(str(x) for x in prior_raw if str(x or "").strip()))
        if isinstance(prior_raw, list)
        else []
    )
    if prior_marker:
        prior_missing = _missing_from_ids(prior_marker, current)
        if prior_missing:
            logger.info(
                "今日歌单检测到上次已发出但结果不确定的追加（%s 首）：先做只读确认，不重发 POST",
                len(prior_missing),
            )
            try:
                current, still_prior = _poll_for_missing_ids(
                    lambda: read_today("追加确认回读"),
                    prior_missing,
                    initial=current,
                    delays=APPEND_CONFIRM_DELAYS,
                    sleep=sleep,
                )
            except Exception as exc:  # noqa: BLE001
                raise PlanApplyError(
                    f"{_ambiguous_marker_hint(plan_id, '今日歌单', prior_marker)}"
                    f"（只读确认暂时失败：{redact(str(exc))}）"
                ) from None
            if still_prior:
                still_unique = list(dict.fromkeys(still_prior))
                plan["append_ambiguous"] = still_unique
                # 保留首次标记时间，否则每次重跑都会重置补发等待期
                if not _claim_resend(plan, "append"):
                    raise PlanApplyError(_ambiguous_marker_hint(plan_id, "今日歌单", still_unique))
                logger.warning(
                    "今日歌单上次不确定追加已超过 %s 小时仍有 %s 首未出现，认定未写入并补发",
                    AMBIGUOUS_RESEND_AFTER_HOURS,
                    len(still_unique),
                )
        plan["append_ambiguous"] = []
        plan["ambiguous_at"] = ""
        logger.info("今日歌单上次不确定追加已处理完毕，清除不确定标记")

    append_attempts = 0
    while True:
        missing_ids = _missing_target_ids(target_tracks, current)
        if not missing_ids:
            break
        if append_attempts >= PLAN_APPEND_MAX_ROUNDS:
            plan["append_ambiguous"] = []
            plan["ambiguous_at"] = ""
            _persist_cleared_intent_best_effort(persist_intent, "今日歌单")
            raise PlanApplyError(
                f"追加新歌连续 {PLAN_APPEND_MAX_ROUNDS} 次明确失败、未写入目标曲目；"
                "已清除未写入意图并保留恢复计划"
            )
        append_attempts += 1
        logger.info(
            "追加缺失新歌（第 %s/%s 轮）：%s 首",
            append_attempts,
            PLAN_APPEND_MAX_ROUNDS,
            len(missing_ids),
        )
        # 发 POST 前：先把本次可能写入的曲目 ID 与原 plan_id 写入计划并持久化
        plan["append_ambiguous"] = list(dict.fromkeys(missing_ids))
        plan["ambiguous_at"] = _plan_now_iso()
        try:
            _persist_intent_or_raise(persist_intent, "今日歌单")
        except AppleMusicError as exc:
            raise PlanApplyError(str(exc)) from None

        post_may_have_written = True
        try:
            apple.add_tracks_to_playlist(today_playlist_id, missing_ids, max_attempts=1)
            logger.info(
                "追加请求已返回，进入只读确认窗口（首次 GET + 最多 %s 次退避 GET，不立即重发）",
                len(APPEND_CONFIRM_DELAYS),
            )
        except Exception as exc:  # noqa: BLE001 - 按错误是否明确未写入分类处理
            post_may_have_written = _write_error_may_have_written(exc)
            if post_may_have_written:
                logger.warning(
                    "追加新歌请求异常/超时（%s），结果不确定；进入只读确认窗口，不立即重发：%s",
                    type(exc).__name__,
                    redact(str(exc)),
                )
            else:
                logger.warning(
                    "追加新歌请求明确失败、未写入（%s），回读确认后才会在同一意图下补发缺失：%s",
                    type(exc).__name__,
                    redact(str(exc)),
                )
        if not post_may_have_written:
            try:
                current = read_today("追加明确失败后")
            except PlanApplyError:
                # 已确认未写入，不能因为回读失败而留下不确定标记
                plan["append_ambiguous"] = []
                plan["ambiguous_at"] = ""
                _persist_cleared_intent_best_effort(persist_intent, "今日歌单")
                raise
            continue

        # POST 成功、超时或 5xx：结果不确定，只能做多轮只读确认；标记已在 POST 前持久化
        try:
            current, still_missing = _poll_for_missing_ids(
                lambda: read_today("追加确认回读"),
                missing_ids,
                initial=None,
                delays=APPEND_CONFIRM_DELAYS,
                sleep=sleep,
            )
        except Exception as exc:  # noqa: BLE001 - 回读报错/超时时标记必须保持
            marker = list(plan.get("append_ambiguous") or missing_ids)
            raise PlanApplyError(
                f"{_ambiguous_marker_hint(plan_id, '今日歌单', marker)}"
                f"（追加后只读确认失败：{redact(str(exc))}）"
            ) from None
        if not still_missing:
            plan["append_ambiguous"] = []
            plan["ambiguous_at"] = ""
            break
        still_unique = list(dict.fromkeys(still_missing))
        plan["append_ambiguous"] = still_unique
        plan["ambiguous_at"] = _plan_now_iso()
        raise PlanApplyError(_ambiguous_marker_hint(plan_id, "今日歌单", still_unique))
    logger.info("追加回读确认：%s 首目标曲目已全部在今日歌单中", len(target_tracks))

    # 3. 只有当前歌单完全可解释、且移除计划内旧歌后恰好等于目标歌单时，才允许删除
    old_to_remove = _old_tracks_safe_to_remove(current, plan, target_counts)
    for round_index in range(1, PLAN_REMOVE_MAX_ROUNDS + 1):
        if not old_to_remove:
            break
        remove_ids = list(dict.fromkeys(t.library_id for t in old_to_remove if t.library_id))
        if not remove_ids:
            raise PlanApplyError("存在缺少 library_id 的旧歌无法移除，已停止删除并保留恢复计划")
        logger.info(
            "移除今日歌单中的旧歌（第 %s/%s 轮）：%s 首",
            round_index,
            PLAN_REMOVE_MAX_ROUNDS,
            len(remove_ids),
        )
        try:
            apple.remove_tracks_from_playlist(today_playlist_id, remove_ids, max_attempts=1)
            logger.info("移除旧歌请求已返回，回读今日歌单确认")
        except Exception as exc:  # noqa: BLE001 - 结果不确定，交由回读裁决
            logger.warning(
                "移除旧歌请求异常/超时（%s），服务端可能已移除，先回读确认：%s",
                type(exc).__name__,
                redact(str(exc)),
            )
        current = read_today("移除旧歌后")
        if _catalog_counter(current) == target_counts and all(
            track.catalog_id for track in current
        ):
            old_to_remove = []
            break
        # 重新核对：若出现计划外曲目、缺少 catalog_id 或无法恰好收敛到目标，立即停止继续删除
        old_to_remove = _old_tracks_safe_to_remove(current, plan, target_counts)

    final_counts = _catalog_counter(current)
    if (
        old_to_remove
        or final_counts != target_counts
        or any(not track.catalog_id for track in current)
    ):
        raise PlanApplyError("多次回读后今日歌单仍未达到目标状态，已停止进一步删除并保留恢复计划")
    logger.info("今日歌单最终回读核对通过：%s 首，与更新计划完全一致", len(target_tracks))

    # 4. 核对通过后更新简介（失败时保留计划，下次可幂等重试）
    try:
        apple.update_playlist_description(today_playlist_id, description)
    except Exception as exc:  # noqa: BLE001 - 保留恢复计划
        raise PlanApplyError(
            f"今日歌单曲目已核对完成，但更新简介失败（{type(exc).__name__}），"
            f"已保留恢复计划，下次运行会重试：{redact(str(exc))}"
        ) from None

    # 5. 更新 state（调用方负责原子落盘）
    category_counts = {cat: 0 for cat in ALLOWED_CATEGORIES}
    for track in target_tracks:
        raw_cat = str(track.get("category") or "")
        category = raw_cat if raw_cat in ALLOWED_CATEGORIES else "preference"
        category_counts[category] += 1
    pruned_ledger = prune_recommended_ledger(state, today, dedupe_days)
    recommended = state.setdefault("recommended", {})
    for track in target_tracks:
        cid = str(track["catalog_id"])
        recommended[cid] = {
            "catalog_id": cid,
            "title": clean_single_line(track.get("title")),
            "artist": clean_single_line(track.get("artist")),
            "recommended_date": plan_date_iso,
        }
    state["last_today_tracks"] = [
        {
            "catalog_id": str(track["catalog_id"]),
            "title": clean_single_line(track.get("title")),
            "artist": clean_single_line(track.get("artist")),
            "date": plan_date_iso,
        }
        for track in target_tracks
    ]
    completed_at = today.isoformat()
    state["last_run"] = {
        "date": plan_date_iso,
        "theme": str(plan.get("theme") or ""),
        "intro": str(plan.get("intro") or ""),
        "playlist_description": description,
        "track_count": len(target_tracks),
        "category_counts": category_counts,
        "completed_at": completed_at,
        "plan_id": plan_id,
    }
    state["last_completed_update"] = {
        "date": plan_date_iso,
        "completed_at": completed_at,
        "track_count": len(target_tracks),
        "category_counts": category_counts,
        "plan_id": plan_id,
    }
    if archive_history:
        state["last_scheduled_date"] = plan_date_iso
        state["deferred_archive_tracks"] = []
    else:
        state["deferred_archive_tracks"] = plan["archive_tracks"]
    state["pending_update"] = None
    state["version"] = 1
    logger.info(
        "state 更新：清理推荐黑名单过期记录 %s 条，写入推荐 %s 首，「近7天日推」归档 %s 首，清理超期 %s 首",
        pruned_ledger,
        len(target_tracks),
        archived,
        history_deleted,
    )
    return PlanApplyResult(
        plan_id=plan_id,
        plan_date=plan_date_iso,
        description=description,
        archived=archived,
        history_deleted=history_deleted,
        track_count=len(target_tracks),
        category_counts=category_counts,
        apple_verified=True,
    )
