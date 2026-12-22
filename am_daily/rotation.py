"""Rotate Apple Music playlists and reconcile ambiguous writes."""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

from .apple import (
    AppleAdapter,
)
from .constants import (
    AMBIGUOUS_RESEND_AFTER_HOURS,
    APPEND_CONFIRM_DELAYS,
    PLAN_APPEND_MAX_ROUNDS,
)
from .errors import (
    AppleAuthExpiredError,
    AppleMusicError,
    AppleWriteError,
)
from .models import (
    LibraryTrack,
    Recommendation,
)
from .security import (
    logger,
    redact,
)
from .state import (
    prune_history_state,
    prune_recommended_ledger,
)
from .text import (
    format_playlist_description,
)


def _history_entry_for(
    track: LibraryTrack, today: date, ledger: Mapping[str, Any]
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "catalog_id": track.catalog_id,
        "title": track.title,
        "artist": track.artist,
        "archived_date": today.isoformat(),
    }
    ledger_entry = ledger.get(track.catalog_id) if isinstance(ledger, Mapping) else None
    if isinstance(ledger_entry, Mapping) and isinstance(ledger_entry.get("recommended_date"), str):
        entry["recommended_date"] = ledger_entry["recommended_date"]
    return entry


def _write_error_may_have_written(exc: Exception) -> bool:
    """只有明确未送达/被拒绝的异常才算确认未写入；未知异常保守视为可能已写入。"""
    if isinstance(exc, AppleWriteError):
        return exc.may_have_written
    if isinstance(exc, AppleAuthExpiredError):
        return False  # 401：请求在鉴权阶段被拒绝
    return True


def _missing_from_ids(
    wanted_ids: Sequence[str], current_tracks: Sequence[LibraryTrack]
) -> list[str]:
    available = _catalog_counter(current_tracks)
    missing: list[str] = []
    for raw_cid in wanted_ids:
        cid = str(raw_cid)
        if not cid:
            continue
        if available[cid] > 0:
            available[cid] -= 1
        else:
            missing.append(cid)
    return missing


def _poll_for_missing_ids(
    read_tracks: Callable[[], list[LibraryTrack]],
    wanted_ids: Sequence[str],
    *,
    initial: list[LibraryTrack] | None,
    delays: Sequence[float] = APPEND_CONFIRM_DELAYS,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[list[LibraryTrack], list[str]]:
    """有上限、带退避的只读回读：首次立即 GET，随后按 delays 等待并重试 GET。

    Apple 资料库读回存在短暂滞后（POST 成功后第一次 GET 仍可能返回旧列表），
    因此一次 GET 缺少目标曲目绝不能立刻判定写入失败并重发。
    """
    if not wanted_ids:
        return (list(initial) if initial is not None else []), []
    current = list(initial) if initial is not None else read_tracks()
    missing = _missing_from_ids(wanted_ids, current)
    for delay in delays:
        if not missing:
            break
        sleep(delay)
        current = read_tracks()
        missing = _missing_from_ids(wanted_ids, current)
    return current, missing


def _ambiguous_marker_hint(plan_id: str, source_label: str, marker_ids: Sequence[str]) -> str:
    ids_text = ",".join(list(dict.fromkeys(str(x) for x in marker_ids))[:10])
    if len(set(marker_ids)) > 10:
        ids_text += "…"
    return (
        f"{source_label}存在已发出但结果不确定的追加批次（plan_id={plan_id or '-'}，"
        f"catalog_id={ids_text or '-'}）：为避免重复，暂不重发该批次、也不删除旧歌。"
        f"请稍后重跑以只读确认；超过 {AMBIGUOUS_RESEND_AFTER_HOURS} 小时仍未出现时会自动补发一次。"
        "仍无法确认时，请核对歌单后手动运行并勾选 discard_pending（本地为 --discard-pending）放弃该计划。"
    )


def _claim_resend(plan: dict[str, Any], marker: str) -> bool:
    """判断不确定批次能否补发，并登记本次补发。

    必须超过等待期，且每个标记在同一计划内只补发一次：若 Apple 以另一个 catalog_id 返回曲目，
    无限补发会每天制造重复。缺少合法时间的旧标记从现在开始计时。
    """
    if marker in plan.get("resent", []):
        return False
    now = datetime.fromisoformat(_plan_now_iso())
    try:
        marked_at = datetime.fromisoformat(str(plan.get("ambiguous_at") or ""))
    except ValueError:
        marked_at = None
    if marked_at is None or marked_at.tzinfo is None:
        plan["ambiguous_at"] = now.isoformat(timespec="seconds")
        return False
    if now - marked_at < timedelta(hours=AMBIGUOUS_RESEND_AFTER_HOURS):
        return False
    plan["resent"] = [*plan.get("resent", []), marker]
    return True


def _persist_intent_or_raise(persist_intent: Callable[[], None] | None, source_label: str) -> None:
    """发出 POST 前持久化意图记录；失败则绝不发送 POST。"""
    if persist_intent is None:
        return
    try:
        persist_intent()
    except Exception as exc:  # noqa: BLE001
        raise AppleMusicError(
            f"{source_label}发 POST 前持久化不确定写入记录失败，已中止且未发送 POST：{redact(str(exc))}"
        ) from None


def _persist_cleared_intent_best_effort(
    persist_intent: Callable[[], None] | None, source_label: str
) -> None:
    """已确认 POST 未写入后清除意图记录；清除持久化失败只告警，远端旧标记会让下次继续保守确认。"""
    if persist_intent is None:
        return
    try:
        persist_intent()
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "%s清除已确认未写入的意图记录时持久化失败（下次将保守地继续只读确认，不会重复写入）：%s",
            source_label,
            redact(str(exc)),
        )


def archive_yesterday_tracks(
    apple: AppleAdapter,
    state: dict[str, Any],
    *,
    yesterday_tracks: Sequence[LibraryTrack],
    existing_history_tracks: Sequence[LibraryTrack],
    history_playlist_id: str,
    today: date,
    safe_append: bool = False,
    plan: dict[str, Any] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    persist_intent: Callable[[], None] | None = None,
) -> dict[str, int]:
    """把昨日「今日推荐」去重后追加到「近7天日推」，并在 state.history 记录 catalog_id / archived_date。

    safe_append=True 时，每次 POST 前先把本批可能写入的 catalog_id 写入计划标记
    `archive_ambiguous` 并通过 persist_intent 持久化（本地原子写 / Actions 提交推送远端），
    再进行单次 POST + 退避只读确认；结果不确定时本次不重发，后续运行先只读确认，超过等待期才补发。
    """
    plan_id = str((plan or {}).get("plan_id") or "")
    existing_catalog = {track.catalog_id for track in existing_history_tracks if track.catalog_id}
    state_catalog = {
        str(entry.get("catalog_id"))
        for entry in state.get("history", [])
        if isinstance(entry, dict) and entry.get("catalog_id")
    }
    ledger = state.get("recommended", {}) if isinstance(state.get("recommended"), dict) else {}

    def read_history() -> list[LibraryTrack]:
        try:
            return apple.get_library_playlist_tracks(history_playlist_id)
        except Exception as exc:  # noqa: BLE001 - 回读失败必须停止，不猜测
            raise AppleMusicError(
                f"「近7天日推」回读失败（{type(exc).__name__}），无法确认追加结果：{redact(str(exc))}"
            ) from None

    if safe_append and plan is not None:
        prior_raw = plan.get("archive_ambiguous")
        prior_marker = (
            list(dict.fromkeys(str(x) for x in prior_raw if str(x or "").strip()))
            if isinstance(prior_raw, list)
            else []
        )
        if prior_marker:
            current = read_history()
            existing_catalog = {track.catalog_id for track in current if track.catalog_id}
            prior_missing = [cid for cid in prior_marker if cid not in existing_catalog]
            if prior_missing:
                logger.info(
                    "「近7天日推」检测到上次已发出但结果不确定的追加（%s 首）：先做只读确认，不重发 POST",
                    len(prior_missing),
                )
                try:
                    current, still_prior = _poll_for_missing_ids(
                        read_history,
                        prior_missing,
                        initial=current,
                        delays=APPEND_CONFIRM_DELAYS,
                        sleep=sleep,
                    )
                except Exception as exc:  # noqa: BLE001
                    raise AppleMusicError(
                        f"{_ambiguous_marker_hint(plan_id, '「近7天日推」', prior_marker)}"
                        f"（只读确认暂时失败：{redact(str(exc))}）"
                    ) from None
                existing_catalog = {track.catalog_id for track in current if track.catalog_id}
                if still_prior:
                    still_unique = list(dict.fromkeys(still_prior))
                    plan["archive_ambiguous"] = still_unique
                    # 保留首次标记时间，否则每次重跑都会重置补发等待期
                    if not _claim_resend(plan, "archive"):
                        raise AppleMusicError(
                            _ambiguous_marker_hint(plan_id, "「近7天日推」", still_unique)
                        )
                    logger.warning(
                        "「近7天日推」上次不确定追加已超过 %s 小时仍有 %s 首未出现，认定未写入并补发",
                        AMBIGUOUS_RESEND_AFTER_HOURS,
                        len(still_unique),
                    )
            plan["archive_ambiguous"] = []
            plan["ambiguous_at"] = ""
            logger.info("「近7天日推」上次不确定追加已处理完毕，清除不确定标记")

    seen_yesterday: set[str] = set()
    to_add: list[str] = []
    new_entries: list[dict[str, Any]] = []
    duplicates = 0
    missing_catalog = 0

    for track in yesterday_tracks:
        if not track.catalog_id:
            missing_catalog += 1
            logger.warning("昨日曲目缺少 catalog_id，无法归档：%s — %s", track.title, track.artist)
            continue
        cid = str(track.catalog_id)
        if cid in seen_yesterday:
            duplicates += 1
            continue
        seen_yesterday.add(cid)

        if cid in existing_catalog:
            duplicates += 1
            if cid not in state_catalog:
                # 歌单里已有但 state 缺失（例如上次中断），补记一条归档日期为今天的记录，确保将来能被清理
                state.setdefault("history", []).append(_history_entry_for(track, today, ledger))
                state_catalog.add(cid)
            continue
        if cid in state_catalog:
            # state 认为已归档但歌单里没有（可能被手动移除），不重复写回
            duplicates += 1
            continue

        to_add.append(cid)
        new_entries.append(_history_entry_for(track, today, ledger))
        state_catalog.add(cid)

    if to_add:
        if safe_append:
            present = set(existing_catalog)
            attempts = 0
            while True:
                missing = [cid for cid in to_add if cid not in present]
                if not missing:
                    break
                if attempts >= PLAN_APPEND_MAX_ROUNDS:
                    if plan is not None:
                        plan["archive_ambiguous"] = []
                        plan["ambiguous_at"] = ""
                    _persist_cleared_intent_best_effort(persist_intent, "「近7天日推」")
                    raise AppleMusicError(
                        f"「近7天日推」追加连续 {PLAN_APPEND_MAX_ROUNDS} 次明确失败、未写入目标曲目，"
                        "已清除未写入意图并保留恢复计划"
                    )
                attempts += 1
                # POST 前先持久化本批可能写入的 catalog_id 与原 plan_id
                if plan is not None:
                    plan["archive_ambiguous"] = list(dict.fromkeys(missing))
                    plan["ambiguous_at"] = _plan_now_iso()
                _persist_intent_or_raise(persist_intent, "「近7天日推」")
                post_may_have_written = True
                try:
                    apple.add_tracks_to_playlist(history_playlist_id, missing, max_attempts=1)
                    logger.info(
                        "「近7天日推」追加请求已返回（第 %s/%s 轮），进入只读确认窗口",
                        attempts,
                        PLAN_APPEND_MAX_ROUNDS,
                    )
                except Exception as exc:  # noqa: BLE001 - 按错误是否明确未写入分类处理
                    post_may_have_written = _write_error_may_have_written(exc)
                    if post_may_have_written:
                        logger.warning(
                            "「近7天日推」追加请求异常/超时（%s），结果不确定；进入只读确认窗口，不立即重发：%s",
                            type(exc).__name__,
                            redact(str(exc)),
                        )
                    else:
                        logger.warning(
                            "「近7天日推」追加请求明确失败、未写入（%s），回读确认后才会在同一意图下重试：%s",
                            type(exc).__name__,
                            redact(str(exc)),
                        )
                if not post_may_have_written:
                    try:
                        current = read_history()
                    except AppleMusicError:
                        # 已确认未写入，不能因为回读失败而留下不确定标记
                        if plan is not None:
                            plan["archive_ambiguous"] = []
                            plan["ambiguous_at"] = ""
                        _persist_cleared_intent_best_effort(persist_intent, "「近7天日推」")
                        raise
                    present = {track.catalog_id for track in current if track.catalog_id}
                    continue

                # POST 成功、超时或 5xx：结果不确定，只能做有界只读确认；绝不重发该批次
                try:
                    current, still_missing = _poll_for_missing_ids(
                        read_history,
                        missing,
                        initial=None,
                        delays=APPEND_CONFIRM_DELAYS,
                        sleep=sleep,
                    )
                except Exception as exc:  # noqa: BLE001
                    marker = (
                        plan.get("archive_ambiguous")
                        if plan is not None and plan.get("archive_ambiguous")
                        else missing
                    )
                    raise AppleMusicError(
                        f"{_ambiguous_marker_hint(plan_id, '「近7天日推」', list(marker))}"
                        f"（追加后只读确认失败：{redact(str(exc))}）"
                    ) from None
                present = {track.catalog_id for track in current if track.catalog_id}
                if not still_missing:
                    if plan is not None:
                        plan["archive_ambiguous"] = []
                        plan["ambiguous_at"] = ""
                    break
                still_unique = list(dict.fromkeys(still_missing))
                if plan is not None:
                    plan["archive_ambiguous"] = still_unique
                    plan["ambiguous_at"] = _plan_now_iso()
                raise AppleMusicError(
                    _ambiguous_marker_hint(plan_id, "「近7天日推」", still_unique)
                )
        else:
            apple.add_tracks_to_playlist(history_playlist_id, to_add)
        state.setdefault("history", []).extend(new_entries)
    logger.info(
        "归档「今日推荐」昨日曲目到「近7天日推」：新增 %s 首，去重跳过 %s 首%s",
        len(to_add),
        duplicates,
        f"，缺少 catalog_id {missing_catalog} 首" if missing_catalog else "",
    )
    return {
        "archived": len(to_add),
        "skipped": duplicates,
        "missing_catalog": missing_catalog,
    }


def cleanup_expired_history(
    apple: AppleAdapter,
    state: dict[str, Any],
    *,
    expired_entries: Sequence[Mapping[str, Any]],
    history_playlist_id: str,
    history_retention_days: int,
) -> int:
    """按 catalog_id 在「近7天日推」里找到 library-song ID，再分批 DELETE 超期曲目。"""
    if not expired_entries:
        logger.info("「近7天日推」无超过 %s 天的超期曲目", history_retention_days)
        return 0

    fresh_history = apple.get_library_playlist_tracks(history_playlist_id)
    library_ids_by_catalog: dict[str, list[str]] = {}
    for track in fresh_history:
        if track.catalog_id and track.library_id:
            library_ids_by_catalog.setdefault(str(track.catalog_id), []).append(track.library_id)

    expired_catalog_ids = {
        str(entry.get("catalog_id"))
        for entry in expired_entries
        if isinstance(entry, Mapping) and entry.get("catalog_id")
    }
    delete_ids: list[str] = []
    for cid in expired_catalog_ids:
        delete_ids.extend(library_ids_by_catalog.get(cid, []))
    delete_ids = list(dict.fromkeys(delete_ids))

    if delete_ids:
        apple.remove_tracks_from_playlist(history_playlist_id, delete_ids)
    logger.info(
        "清理「近7天日推」超期曲目：state 超期 %s 条，歌单内实际删除 %s 首",
        len(expired_entries),
        len(delete_ids),
    )
    return len(delete_ids)


def roll_playlists(
    apple: AppleAdapter,
    state: dict[str, Any],
    *,
    picks: Sequence[Recommendation],
    today: date,
    today_playlist_id: str,
    history_playlist_id: str,
    theme: str,
    intro: str,
    history_retention_days: int,
    dedupe_days: int,
) -> dict[str, Any]:
    """双歌单滚动归档 1~5 步；任何异常都会向上抛出，由调用方决定不写 state。"""
    today_iso = today.isoformat()

    # 1. 读取 TODAY 歌单中的昨日曲目（空歌单 404 由客户端兼容）
    yesterday_tracks = apple.get_library_playlist_tracks(today_playlist_id)
    logger.info("读取「今日推荐」旧曲目：%s 首", len(yesterday_tracks))
    existing_history_tracks = apple.get_library_playlist_tracks(history_playlist_id)

    # 2. 去重后追加到 HISTORY，并记录 catalog_id / archived_date
    archive_stats = archive_yesterday_tracks(
        apple,
        state,
        yesterday_tracks=yesterday_tracks,
        existing_history_tracks=existing_history_tracks,
        history_playlist_id=history_playlist_id,
        today=today,
    )

    # 3. 清理 state 中超过 HISTORY_RETENTION_DAYS 的记录，并删除「近7天日推」中的超期曲目
    expired_entries = prune_history_state(state, today, history_retention_days)
    cleanup_expired_history(
        apple,
        state,
        expired_entries=expired_entries,
        history_playlist_id=history_playlist_id,
        history_retention_days=history_retention_days,
    )

    # 4. 清空 TODAY 旧曲目，分批写入今日新歌，再更新歌单简介
    old_library_ids = list(
        dict.fromkeys(track.library_id for track in yesterday_tracks if track.library_id)
    )
    if old_library_ids:
        apple.remove_tracks_from_playlist(today_playlist_id, old_library_ids)
    else:
        logger.info("「今日推荐」旧歌单为空，无需清空")
    apple.add_tracks_to_playlist(today_playlist_id, [pick.catalog_id for pick in picks])
    description = format_playlist_description(today, theme, intro)
    apple.update_playlist_description(today_playlist_id, description)
    logger.info("已更新「今日推荐」歌单简介：%s", description)

    # 5. 更新 state：先按 DEDUPE_DAYS 清理旧黑名单，再写入今日推荐
    pruned_ledger = prune_recommended_ledger(state, today, dedupe_days)
    recommended = state.setdefault("recommended", {})
    for pick in picks:
        recommended[pick.catalog_id] = {
            "catalog_id": pick.catalog_id,
            "title": pick.title,
            "artist": pick.artist,
            "recommended_date": today_iso,
        }
    state["last_today_tracks"] = [
        {
            "catalog_id": pick.catalog_id,
            "title": pick.title,
            "artist": pick.artist,
            "date": today_iso,
        }
        for pick in picks
    ]
    state["version"] = 1
    state["last_run"] = {
        "date": today_iso,
        "theme": theme,
        "intro": intro,
        "playlist_description": description,
        "track_count": len(picks),
    }
    logger.info(
        "state 更新：清理黑名单过期记录 %s 条，写入今日推荐 %s 首，历史记录保留 %s 条",
        pruned_ledger,
        len(picks),
        len(state.get("history", [])),
    )
    return {
        "description": description,
        "archived": archive_stats["archived"],
        "history_deleted": len(expired_entries),
    }


def _plan_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _catalog_counter(tracks: Iterable[LibraryTrack]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for track in tracks:
        if track.catalog_id:
            counts[str(track.catalog_id)] += 1
    return counts
