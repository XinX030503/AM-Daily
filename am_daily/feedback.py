"""Collect feedback and maintain the listening profile."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from .apple import (
    AppleAdapter,
)
from .constants import (
    CJK_RE,
    FEEDBACK_API_BATCH_SIZE,
    FEEDBACK_LOG_RETENTION_DAYS,
    FEEDBACK_LOOKBACK_DAYS,
    FEEDBACK_RECENT_DAYS,
    MAX_FEEDBACK_BATCH_PER_PROFILE_UPDATE,
    MAX_PROMPT_LIBRARY_ADDS,
    RECENT_LIBRARY_KIND_LABELS,
    RECENT_LIBRARY_TTL_DAYS,
    TASTE_PROFILE_DELTA_THRESHOLD,
    TASTE_PROFILE_FIRST_THRESHOLD,
    TASTE_PROFILE_MAX_LEN,
    T,
)
from .llm import (
    LLMBackend,
)
from .models import (
    BlacklistEntry,
    FeedbackEntry,
    FeedbackScanResult,
    LibraryTrack,
    RecentLibraryAdd,
    RecentLibraryRefresh,
    RemovalDetection,
    TasteProfileUpdate,
)
from .prompts import (
    PROMPT_DATA_RULE,
    _prompt_data,
)
from .security import (
    logger,
    redact,
)
from .state import (
    _normalize_recent_kind,
    default_taste_profile,
    get_active_recommendations,
    parse_iso_date,
)
from .text import (
    clean_single_line,
    clip_text,
    normalize_match_text,
)


def _chunked(items: Sequence[T], size: int) -> list[list[T]]:
    return [list(items[start : start + size]) for start in range(0, len(items), size)]


def _feedback_entry_from_dict(item: Mapping[str, Any]) -> FeedbackEntry:
    reasons_raw = item.get("reasons")
    reasons = (
        tuple(str(r) for r in reasons_raw if isinstance(r, str) and r.strip())
        if isinstance(reasons_raw, list)
        else ()
    )
    return FeedbackEntry(
        catalog_id=str(item.get("catalog_id") or ""),
        title=clean_single_line(item.get("title")),
        artist=clean_single_line(item.get("artist")),
        signal=str(item.get("signal") or ""),
        reasons=tuple(dict.fromkeys(reasons)),
        updated_at=str(item.get("updated_at") or ""),
    )


def _collect_track_metadata(state: Mapping[str, Any]) -> dict[str, tuple[str, str]]:
    """汇总 state 中已知的 catalog_id -> (title, artist)，供反馈/黑名单展示与指纹过滤使用。"""
    meta: dict[str, tuple[str, str]] = {}

    def put(cid: Any, title: Any, artist: Any) -> None:
        cid_str = str(cid or "").strip()
        if not cid_str:
            return
        old_title, old_artist = meta.get(cid_str, ("", ""))
        meta[cid_str] = (
            clean_single_line(title) or old_title,
            clean_single_line(artist) or old_artist,
        )

    for entry in state.get("feedback_log", []) or []:
        if isinstance(entry, Mapping):
            put(entry.get("catalog_id"), entry.get("title"), entry.get("artist"))
    recommended = state.get("recommended")
    if isinstance(recommended, Mapping):
        for key, entry in recommended.items():
            if isinstance(entry, Mapping):
                put(
                    entry.get("catalog_id") or key,
                    entry.get("title"),
                    entry.get("artist"),
                )
    for collection_name in ("history", "last_today_tracks"):
        for entry in state.get(collection_name, []) or []:
            if isinstance(entry, Mapping):
                put(entry.get("catalog_id"), entry.get("title"), entry.get("artist"))
    return meta


def detect_removed_from_today(
    last_today_tracks: Sequence[Mapping[str, Any]],
    current_tracks: Sequence[LibraryTrack] | None,
) -> RemovalDetection:
    """对比上周快照与今日歌单实际剩余曲目，识别手动滑删；消失超过 80% 视为手动重置。"""
    detection = RemovalDetection()
    if current_tracks is None:
        return detection
    valid_last: list[Mapping[str, Any]] = []
    seen_last: set[str] = set()
    for track in last_today_tracks:
        cid = str(track.get("catalog_id") or "").strip()
        if cid and cid not in seen_last:
            seen_last.add(cid)
            valid_last.append(track)
    detection.total_last = len(valid_last)
    if not valid_last:
        return detection

    remaining = {str(track.catalog_id) for track in current_tracks if track.catalog_id}
    disappeared = [
        track for track in valid_last if str(track.get("catalog_id") or "").strip() not in remaining
    ]
    detection.disappeared_count = len(disappeared)
    if not disappeared:
        return detection
    if len(disappeared) / len(valid_last) > 0.8:
        detection.reset_guard_triggered = True
        return detection
    detection.candidates = [
        {
            "catalog_id": str(track.get("catalog_id") or "").strip(),
            "title": clean_single_line(track.get("title")),
            "artist": clean_single_line(track.get("artist")),
        }
        for track in disappeared
    ]
    return detection


def _feedback_items_with_seq(
    feedback_log: Any,
) -> list[tuple[int, dict[str, Any]]]:
    """给 feedback_log 条目附带累计变化序号；兼容没有 change_seq 的旧数据（按列表顺序推导）。"""
    if not isinstance(feedback_log, list):
        return []
    result: list[tuple[int, dict[str, Any]]] = []
    next_seq = 0
    for raw in feedback_log:
        if not isinstance(raw, Mapping):
            continue
        raw_seq = raw.get("change_seq")
        if isinstance(raw_seq, int) and not isinstance(raw_seq, bool) and raw_seq > 0:
            seq = raw_seq
            next_seq = max(next_seq, seq)
        else:
            next_seq += 1
            seq = next_seq
        result.append((seq, dict(raw)))
    return result


def _feedback_total_changes(feedback_log: Any) -> int:
    items = _feedback_items_with_seq(feedback_log)
    return max((seq for seq, _ in items), default=0)


def prune_feedback_log(state: dict[str, Any], today: date) -> int:
    """Forget old processed observations without losing blacklist metadata or sequence history."""
    items = _feedback_items_with_seq(state.get("feedback_log"))
    if not items:
        return 0
    profile = state.get("taste_profile")
    processed = profile.get("processed_feedback_count", 0) if isinstance(profile, Mapping) else 0
    if type(processed) is not int or processed <= 0:
        return 0
    newest = max(seq for seq, _ in items)
    protected_ids = set(state.get("permanent_blacklist") or ())
    protected_ids.update(
        row.get("catalog_id")
        for row in (state.get("last_today_tracks") or ())
        if isinstance(row, Mapping)
    )
    protected_ids.update(
        entry.catalog_id
        for entry in get_active_recommendations(state, today, FEEDBACK_LOOKBACK_DAYS)
    )
    kept = []
    for seq, row in items:
        updated = parse_iso_date(row.get("updated_at"))
        if (
            seq >= newest
            or seq > processed
            or row.get("catalog_id") in protected_ids
            or updated is None
            or (today - updated).days < FEEDBACK_LOG_RETENTION_DAYS
        ):
            # Persist inferred legacy sequence numbers before removing rows.
            kept.append({**row, "change_seq": seq})
    removed = len(items) - len(kept)
    if removed:
        state["feedback_log"] = kept
    return removed


def _upsert_feedback_entries(
    state: dict[str, Any], entries: Sequence[FeedbackEntry]
) -> list[FeedbackEntry]:
    """按 catalog_id 合并 feedback_log。

    - 只有信号或原因集合实际发生变化才写入 change_seq 与新的 updated_at；
    - 重复观测到相同反馈不刷新日期、不增加变化序号；
    - 返回本次实际发生变化的条目（供日志/测试使用）。
    """
    items = _feedback_items_with_seq(state.get("feedback_log"))
    by_id: dict[str, dict[str, Any]] = {}
    seq_by_id: dict[str, int] = {}
    profile = state.get("taste_profile")
    processed = profile.get("processed_feedback_count", 0) if isinstance(profile, Mapping) else 0
    next_seq = processed if type(processed) is int and processed > 0 else 0
    for seq, raw in items:
        cid = str(raw.get("catalog_id") or "").strip()
        if not cid:
            continue
        by_id[cid] = raw
        seq_by_id[cid] = seq
        next_seq = max(next_seq, seq)
    for entry in entries:
        cid = entry.catalog_id
        new_reasons = list(dict.fromkeys(entry.reasons))
        old = by_id.get(cid)
        if old is not None:
            old_signal = str(old.get("signal") or "")
            old_reasons_raw = old.get("reasons")
            old_reasons = (
                [str(r) for r in old_reasons_raw if isinstance(r, str)]
                if isinstance(old_reasons_raw, list)
                else []
            )
            same_feedback = old_signal == entry.signal and set(old_reasons) == set(new_reasons)
            if same_feedback:
                # 重复观测：只补全缺失的元数据，绝不刷新 updated_at / change_seq
                if entry.title and not clean_single_line(old.get("title")):
                    old["title"] = entry.title
                if entry.artist and not clean_single_line(old.get("artist")):
                    old["artist"] = entry.artist
                if "change_seq" not in old:
                    old["change_seq"] = seq_by_id.get(cid, 0)
                by_id[cid] = old
                continue
        next_seq += 1
        old_title = clean_single_line(old.get("title")) if old else ""
        old_artist = clean_single_line(old.get("artist")) if old else ""
        new_entry = {
            "catalog_id": cid,
            "title": entry.title or old_title,
            "artist": entry.artist or old_artist,
            "signal": entry.signal,
            "reasons": new_reasons,
            "updated_at": entry.updated_at,
            "change_seq": next_seq,
        }
        by_id[cid] = new_entry
        seq_by_id[cid] = next_seq
    state["feedback_log"] = list(by_id.values())
    return []  # 调用方按完整观测集合处理黑名单；实际变化已写入 change_seq


def scan_feedback(
    apple: AppleAdapter,
    state: dict[str, Any],
    *,
    today: date,
    current_today_tracks: Sequence[LibraryTrack] | None,
) -> FeedbackScanResult:
    """在归档/清空今日歌单之前采集原生反馈。所有新增读取接口独立容错，不阻断主流程。"""
    today_iso = today.isoformat()
    last_today = state.get("last_today_tracks", [])
    if not isinstance(last_today, list):
        last_today = []

    removal = detect_removed_from_today(last_today, current_today_tracks)
    result = FeedbackScanResult(
        removed_from_today=removal.candidates,
        manual_reset_detected=removal.reset_guard_triggered,
        disappeared_count=removal.disappeared_count,
        last_today_count=removal.total_last,
    )
    if removal.reset_guard_triggered:
        logger.warning(
            "今日歌单中有 %s/%s 首（%.0f%%）消失，超过 80%% 防误判阈值，视为手动重置，不批量记为负反馈",
            removal.disappeared_count,
            removal.total_last,
            removal.disappeared_count / removal.total_last * 100,
        )
    elif removal.candidates:
        logger.info(
            "今日歌单滑删候选：%s 首（%s）",
            len(removal.candidates),
            "、".join(c["title"] or c["catalog_id"] for c in removal.candidates),
        )
    elif removal.total_last == 0:
        logger.info("last_today_tracks 为空（升级后首次运行），跳过滑删检测")
    elif removal.disappeared_count == 0:
        logger.info("今日歌单与上次写入快照一致（%s 首），无滑删", removal.total_last)

    meta = _collect_track_metadata(state)
    query_ids: list[str] = []
    seen_query: set[str] = set()

    def add_query(cid: Any) -> None:
        cid_str = str(cid or "").strip()
        if cid_str and cid_str not in seen_query:
            seen_query.add(cid_str)
            query_ids.append(cid_str)

    last_ids = [
        str(t.get("catalog_id") or "").strip() for t in last_today if isinstance(t, Mapping)
    ]
    for cid in last_ids:
        add_query(cid)

    recommended = state.get("recommended")
    lookback_ids: list[str] = []
    if isinstance(recommended, Mapping):
        for key, entry in recommended.items():
            if not isinstance(entry, Mapping):
                continue
            rec_date = parse_iso_date(entry.get("recommended_date"))
            if rec_date is None or (today - rec_date).days >= FEEDBACK_LOOKBACK_DAYS:
                continue
            cid = str(entry.get("catalog_id") or key).strip()
            if cid:
                lookback_ids.append(cid)
    for cid in lookback_ids:
        add_query(cid)
    result.scanned_ids = len(query_ids)

    if not query_ids:
        logger.info("反馈扫描：近 %s 天无可查询的推荐曲目", FEEDBACK_LOOKBACK_DAYS)
        return result

    logger.info(
        "反馈扫描：共查询 %s 首（上次今日快照 %s 首 + 近 %s 天已推荐 %s 首，去重后 %s 首）",
        len(query_ids),
        len(last_ids),
        FEEDBACK_LOOKBACK_DAYS,
        len(lookback_ids),
        len(query_ids),
    )

    ratings: dict[str, int] = {}
    library_presence: dict[str, bool | None] = {}
    uncertain_ids: set[str] = set()
    for chunk in _chunked(query_ids, FEEDBACK_API_BATCH_SIZE):
        try:
            returned_ratings = apple.get_song_ratings(chunk)
            if not isinstance(returned_ratings, Mapping):
                raise TypeError("评分接口返回结构异常")
            ratings.update(returned_ratings)
        except Exception as exc:  # noqa: BLE001 - 新增读取接口必须独立容错
            uncertain_ids.update(chunk)
            if "评分查询降级" not in result.degraded:
                result.degraded.append("评分查询降级")
            logger.warning(
                "反馈扫描：查询星标/减少推荐失败（本批 %s 首，%s），该批未知不做负反馈推断并继续：%s",
                len(chunk),
                type(exc).__name__,
                redact(str(exc)),
            )
        try:
            returned_presence = apple.check_library_presence(chunk, kind="songs")
            if not isinstance(returned_presence, Mapping):
                raise TypeError("入库状态接口返回结构异常")
            for cid in chunk:
                value = returned_presence.get(cid)
                if value is True:
                    library_presence[cid] = True
                elif value is False:
                    library_presence[cid] = False
                else:
                    # 响应缺项或缺少判断所需的关系数据：保留为未知，绝不当成“未入库”
                    library_presence[cid] = None
            unknown_presence = [cid for cid in chunk if library_presence.get(cid) is None]
            if unknown_presence:
                uncertain_ids.update(unknown_presence)
                if "入库状态查询不完整" not in result.degraded:
                    result.degraded.append("入库状态查询不完整")
                logger.warning(
                    "反馈扫描：入库状态结果不完整或缺少关系数据（%s 个 ID 未知），这些项不按“未入库”推断",
                    len(unknown_presence),
                )
        except Exception as exc:  # noqa: BLE001 - 新增读取接口必须独立容错
            uncertain_ids.update(chunk)
            if "入库状态查询降级" not in result.degraded:
                result.degraded.append("入库状态查询降级")
            logger.warning(
                "反馈扫描：查询转正入库状态失败（本批 %s 首，%s），该批未知不做负反馈推断并继续：%s",
                len(chunk),
                type(exc).__name__,
                redact(str(exc)),
            )

    removed_map = {c["catalog_id"]: c for c in removal.candidates}
    updated_entries: list[FeedbackEntry] = []
    for cid in query_ids:
        reasons: list[str] = []
        if ratings.get(cid) == -1:
            reasons.append("disliked")
        if ratings.get(cid) == 1:
            reasons.append("favorited")
        if library_presence.get(cid) is True:
            reasons.append("added_to_library")
        if cid in removed_map:
            reasons.append("removed_from_today")
        if not reasons:
            continue
        # 查询失败的批次里，仅凭滑删无法确认“未收藏/未入库”，为避免误拉黑本次不判负反馈
        if reasons == ["removed_from_today"] and cid in uncertain_ids:
            logger.warning(
                "反馈扫描：catalog_id=%s 仅命中滑删，但本批评分/入库查询失败，无法排除误伤，本次不记为负反馈",
                cid,
            )
            continue
        if "disliked" in reasons:
            signal = "dislike"
        elif "favorited" in reasons or "added_to_library" in reasons:
            signal = "like"
        else:
            signal = "dislike"
        title, artist = meta.get(cid, ("", ""))
        if cid in removed_map:
            title = title or removed_map[cid]["title"]
            artist = artist or removed_map[cid]["artist"]
        updated_entries.append(
            FeedbackEntry(
                catalog_id=cid,
                title=title,
                artist=artist,
                signal=signal,
                reasons=tuple(dict.fromkeys(reasons)),
                updated_at=today_iso,
            )
        )

    if updated_entries:
        _upsert_feedback_entries(state, updated_entries)

    permanent = state.setdefault("permanent_blacklist", [])
    if not isinstance(permanent, list):
        permanent = []
        state["permanent_blacklist"] = permanent
    sources = state.setdefault("permanent_blacklist_sources", {})
    if not isinstance(sources, dict):
        sources = {}
        state["permanent_blacklist_sources"] = sources
    permanent_set = {str(cid) for cid in permanent}
    newly_permanent: list[str] = []
    lifted_permanent: list[str] = []
    for entry in updated_entries:
        cid = entry.catalog_id
        if entry.signal == "like":
            # 仅因滑删进入永久黑名单的弱负反馈可被后续星标/入库纠正；
            # 显式“减少推荐”或来源未知的旧黑名单保持屏蔽。
            if cid in permanent_set and sources.get(cid) == "removed_only":
                permanent.remove(cid)
                permanent_set.discard(cid)
                sources.pop(cid, None)
                lifted_permanent.append(cid)
            continue
        if cid not in permanent_set:
            permanent.append(cid)
            permanent_set.add(cid)
            newly_permanent.append(cid)
        if "disliked" in entry.reasons:
            sources[cid] = "explicit"
        elif set(entry.reasons) == {"removed_from_today"} and sources.get(cid) != "explicit":
            sources[cid] = "removed_only"
        elif cid not in sources:
            # 其它未知来源：保守保留屏蔽，但不臆测为可撤销
            sources[cid] = "explicit"
    # 清理不再位于黑名单中的来源记录
    state["permanent_blacklist_sources"] = {
        cid: src for cid, src in sources.items() if cid in permanent_set
    }

    result.updated_entries = updated_entries
    result.newly_permanent = newly_permanent
    result.lifted_permanent = lifted_permanent
    logger.info(
        "反馈扫描完成：like %s 首，dislike %s 首；新增永久黑名单 %s 首，解除弱滑删屏蔽 %s 首",
        sum(1 for e in updated_entries if e.signal == "like"),
        sum(1 for e in updated_entries if e.signal == "dislike"),
        len(newly_permanent),
        len(lifted_permanent),
    )
    return result


def get_permanent_blacklist_entries(state: Mapping[str, Any]) -> list[BlacklistEntry]:
    ids = state.get("permanent_blacklist")
    if not isinstance(ids, list):
        return []
    meta = _collect_track_metadata(state)
    entries: list[BlacklistEntry] = []
    seen: set[str] = set()
    for raw in ids:
        cid = str(raw or "").strip()
        if not cid or cid in seen:
            continue
        seen.add(cid)
        title, artist = meta.get(cid, ("", ""))
        entries.append(
            BlacklistEntry(catalog_id=cid, title=title, artist=artist, recommended_date="")
        )
    return entries


def get_recent_feedback_entries(
    state: Mapping[str, Any],
    today: date,
    signal: str,
    *,
    days: int = FEEDBACK_RECENT_DAYS,
) -> list[FeedbackEntry]:
    """返回最近 days 天内更新过的 like / dislike 反馈，用于 Prompt 正负反馈板块。"""
    entries: list[FeedbackEntry] = []
    log = state.get("feedback_log")
    if not isinstance(log, list):
        return entries
    for raw in log:
        if not isinstance(raw, Mapping):
            continue
        if str(raw.get("signal") or "") != signal:
            continue
        updated = parse_iso_date(raw.get("updated_at"))
        if updated is None or (today - updated).days >= days:
            continue
        entry = _feedback_entry_from_dict(raw)
        if entry.catalog_id:
            entries.append(entry)
    entries.sort(key=lambda e: (e.updated_at, e.catalog_id), reverse=True)
    return entries


def _recent_add_from_state_dict(item: Mapping[str, Any]) -> RecentLibraryAdd:
    genres_raw = item.get("genres")
    genres = (
        tuple(str(g) for g in genres_raw if isinstance(g, str) and g.strip())
        if isinstance(genres_raw, list)
        else ()
    )
    return RecentLibraryAdd(
        catalog_id=str(item.get("catalog_id") or "").strip(),
        title=clean_single_line(item.get("title")),
        artist=clean_single_line(item.get("artist")),
        kind=_normalize_recent_kind(item.get("kind")),
        album=clean_single_line(item.get("album")),
        genres=genres,
        first_seen=str(item.get("first_seen") or item.get("last_seen") or "").strip(),
        last_seen=str(item.get("last_seen") or item.get("first_seen") or "").strip(),
        library_id=str(item.get("library_id") or "").strip(),
    )


def _recent_add_to_state_dict(item: RecentLibraryAdd) -> dict[str, Any]:
    return {
        "catalog_id": item.catalog_id,
        "title": item.title,
        "artist": item.artist,
        "kind": item.kind,
        "album": item.album,
        "genres": list(item.genres),
        "first_seen": item.first_seen,
        "last_seen": item.last_seen,
        "library_id": item.library_id,
    }


def get_recent_library_catalog_ids(state: Mapping[str, Any]) -> set[str]:
    cached = state.get("recent_library_adds")
    if not isinstance(cached, list):
        return set()
    return {
        str(item.get("catalog_id")).strip()
        for item in cached
        if isinstance(item, Mapping) and str(item.get("catalog_id") or "").strip()
    }


def refresh_library_adds(
    apple: AppleAdapter, state: dict[str, Any], *, today: date
) -> RecentLibraryRefresh:
    """拉取资料库最近添加，合并 30 天缓存并用 relate=library 复查；全程容错不阻断主流程。"""
    today_iso = today.isoformat()
    current: list[RecentLibraryAdd] = []
    fetch_ok = True
    degraded: list[str] = []

    def add_degraded(label: str) -> None:
        if label not in degraded:
            degraded.append(label)

    try:
        current = apple.get_recently_added(limit=25)
    except Exception as exc:  # noqa: BLE001 - 新增读取接口必须独立容错
        fetch_ok = False
        add_degraded("recently-added 拉取降级")
        logger.warning(
            "获取资料库最近添加失败（%s），将沿用 30 天缓存并继续主流程：%s",
            type(exc).__name__,
            redact(str(exc)),
        )

    cached_raw = state.get("recent_library_adds")
    cached = (
        [_recent_add_from_state_dict(item) for item in cached_raw if isinstance(item, Mapping)]
        if isinstance(cached_raw, list)
        else []
    )
    by_key: dict[tuple[str, str], RecentLibraryAdd] = {
        (item.kind, item.catalog_id): item for item in cached if item.catalog_id
    }
    for item in current:
        if not item.catalog_id:
            continue
        key = (item.kind, item.catalog_id)
        existing = by_key.get(key)
        existing_first = existing.first_seen if existing else ""
        first_seen = existing_first if parse_iso_date(existing_first) is not None else today_iso
        by_key[key] = RecentLibraryAdd(
            catalog_id=item.catalog_id,
            title=item.title or (existing.title if existing else ""),
            artist=item.artist or (existing.artist if existing else ""),
            kind=item.kind,
            album=item.album or (existing.album if existing else ""),
            genres=item.genres or (existing.genres if existing else ()),
            first_seen=first_seen,
            last_seen=today_iso,
            library_id=item.library_id or (existing.library_id if existing else ""),
        )

    candidates: list[RecentLibraryAdd] = []
    for item in by_key.values():
        last_seen = parse_iso_date(item.last_seen)
        if last_seen is None or (today - last_seen).days >= RECENT_LIBRARY_TTL_DAYS:
            continue
        candidates.append(item)

    # 通过 relate=library 复查是否仍在资料库；失败批次视为未知并保留缓存
    presence_status: dict[tuple[str, str], bool | None] = {}
    for kind in ("song", "album"):
        ids = [item.catalog_id for item in candidates if item.kind == kind and item.catalog_id]
        if not ids:
            continue
        api_kind = "songs" if kind == "song" else "albums"
        for chunk in _chunked(ids, FEEDBACK_API_BATCH_SIZE):
            try:
                presence = apple.check_library_presence(chunk, kind=api_kind)
            except Exception as exc:  # noqa: BLE001 - 新增读取接口必须独立容错
                add_degraded("资料库新增复查降级")
                logger.warning(
                    "复查资料库新增是否仍在库失败（%s，本批 %s 个），保留缓存并继续：%s",
                    type(exc).__name__,
                    len(chunk),
                    redact(str(exc)),
                )
                for cid in chunk:
                    presence_status[(kind, cid)] = None
                continue
            unknown_count = 0
            for cid in chunk:
                value = presence.get(cid) if isinstance(presence, Mapping) else None
                if value is True:
                    presence_status[(kind, cid)] = True
                elif value is False:
                    presence_status[(kind, cid)] = False
                else:
                    presence_status[(kind, cid)] = None
                    unknown_count += 1
            if unknown_count:
                add_degraded("资料库新增复查不完整")
                logger.warning(
                    "复查资料库新增：%s 个条目在 relate=library 结果中缺项或缺少关系数据，保留缓存并视作未知",
                    unknown_count,
                )

    active: list[RecentLibraryAdd] = []
    removed_absent: list[RecentLibraryAdd] = []
    for item in candidates:
        status = presence_status.get((item.kind, item.catalog_id))
        if status is not True and item.library_id:
            # 实测部分仍存在的资料库专辑在 catalog?relate=library 中会漏报（返回空 library），
            # 结果未知时也不能直接丢弃；统一用已有的资料库条目直查独立确认：
            # 200 保留，404 才认为确实被删除，查询失败则保留缓存。
            try:
                still_in_library = apple.library_item_exists(item.library_id, kind=item.kind)
            except Exception as exc:  # noqa: BLE001 - 新增读取接口必须独立容错
                add_degraded("资料库条目复查降级")
                logger.warning(
                    "复查资料库条目是否存在失败（%s），保留缓存并继续：%s",
                    type(exc).__name__,
                    redact(str(exc)),
                )
                status = None
            else:
                status = bool(still_in_library)
        if status is False:
            removed_absent.append(item)
            logger.info(
                "资料库新增复查：已不在资料库，移出「近期新欢」（不加入黑名单）：[%s] %s — %s",
                RECENT_LIBRARY_KIND_LABELS.get(item.kind, item.kind),
                item.title,
                item.artist,
            )
        else:
            active.append(item)

    active.sort(key=lambda item: (item.last_seen, item.first_seen), reverse=True)
    state["recent_library_adds"] = [_recent_add_to_state_dict(item) for item in active]

    prompt_items: list[RecentLibraryAdd] = list(active)
    seen_keys = {
        (item.kind, normalize_match_text(item.title), normalize_match_text(item.artist))
        for item in prompt_items
    }
    for item in current:
        if item.catalog_id:
            continue
        key = (
            item.kind,
            normalize_match_text(item.title),
            normalize_match_text(item.artist),
        )
        if key in seen_keys:
            continue
        seen_keys.add(key)
        prompt_items.append(item)
    prompt_items = prompt_items[:MAX_PROMPT_LIBRARY_ADDS]

    logger.info(
        "资料库近期新增：本次拉取 %s 项，缓存有效 %s 项，复查移出 %s 项",
        len(current),
        len(active),
        len(removed_absent),
    )
    return RecentLibraryRefresh(
        prompt_items=prompt_items,
        removed_absent=removed_absent,
        fetch_ok=fetch_ok,
        fetched_count=len(current),
        active_count=len(active),
        degraded=degraded,
    )


def _select_feedback_batch(
    feedback_log: Sequence[Mapping[str, Any]], processed: int
) -> list[FeedbackEntry]:
    """返回 change_seq > processed 的待处理反馈变化，按变化序号升序排列。"""
    pending: list[tuple[int, int, FeedbackEntry]] = []
    for index, (seq, raw) in enumerate(_feedback_items_with_seq(list(feedback_log))):
        if seq <= processed:
            continue
        entry = _feedback_entry_from_dict(raw)
        if entry.catalog_id and entry.signal in {"like", "dislike"}:
            pending.append((seq, index, entry))
    pending.sort(key=lambda item: (item[0], item[1]))
    entries = [entry for _, _, entry in pending]
    return entries[-MAX_FEEDBACK_BATCH_PER_PROFILE_UPDATE:]


def should_update_taste_profile(state: Mapping[str, Any]) -> bool:
    feedback_log = state.get("feedback_log")
    total = _feedback_total_changes(feedback_log)
    profile = state.get("taste_profile")
    processed = 0
    if isinstance(profile, Mapping):
        try:
            processed = max(0, int(profile.get("processed_feedback_count", 0)))
        except (TypeError, ValueError):
            processed = 0
    if processed < TASTE_PROFILE_FIRST_THRESHOLD and total >= TASTE_PROFILE_FIRST_THRESHOLD:
        return True
    return total - processed >= TASTE_PROFILE_DELTA_THRESHOLD


def build_taste_profile_prompts(
    *,
    old_summary: str,
    feedback_batch: Sequence[FeedbackEntry],
    recent_library_items: Sequence[RecentLibraryAdd],
) -> tuple[str, str]:
    system_prompt = """你是一位资深音乐心理侧写师兼电台音乐总监。请根据旧版画像、最新一批 Apple Music 正负反馈和近期主动加入资料库的内容，滚动更新一份精炼、可执行的《用户音乐品味画像》。

【输出格式】
只输出一个合法 JSON 对象，不要 Markdown 代码块，也不要任何额外解释：
{"summary": "200 字以内的中文《用户音乐品味画像》"}

【写作要求】
1. 使用简体中文，严格不超过 200 字，写成一段连贯的话，不要分点、不要换行。
2. 重点提炼：偏好的编曲质感与器乐、语种/年代倾向、情绪氛围与听歌场景；以及明确排斥的曲风、唱腔、制作雷区。
3. 负反馈（减少推荐/滑删）是强信号：要具体写出应避开的艺人与风格特征，但不要把单首个例过度泛化。
4. 正反馈（星标/转正入库）与近期新入库内容代表当前口味迁移方向；要结合旧画像滚动更新，而不是简单罗列歌名。
5. 不要编造未提供的信息，不要出现“根据数据/根据反馈”等元话术，直接陈述用户品味。"""
    system_prompt += "\n\n" + PROMPT_DATA_RULE

    feedback_lines: list[str] = []
    for entry in feedback_batch:
        signal_label = "正反馈" if entry.signal == "like" else "负反馈"
        feedback_lines.append(
            f"- [{signal_label}｜{entry.reason_labels() or entry.signal}] "
            f"{entry.title or '（未知歌名）'} — {entry.artist or '（未知艺人）'}"
        )
    library_lines = [
        f"- [{RECENT_LIBRARY_KIND_LABELS.get(item.kind, item.kind)}] "
        f"{item.title} — {item.artist or '未知艺人'}"
        for item in recent_library_items[:MAX_PROMPT_LIBRARY_ADDS]
    ]
    user_prompt = "\n".join(
        [
            "【旧版画像】",
            _prompt_data("taste_profile", clean_single_line(old_summary))
            if clean_single_line(old_summary)
            else "（暂无，请首次建立画像）",
            "",
            "【最新一批正负反馈】",
            _prompt_data("track_metadata", "\n".join(feedback_lines or ["（暂无）"])),
            "",
            "【近期主动加入资料库的新歌/新专辑】",
            _prompt_data("track_metadata", "\n".join(library_lines or ["（暂无）"])),
            "",
            '请综合以上信息输出 JSON 对象：{"summary": "200 字以内的中文《用户音乐品味画像》"}。',
        ]
    )
    return system_prompt, user_prompt


def validate_taste_profile_payload(payload: Any) -> str:
    if not isinstance(payload, dict):
        raise ValueError("顶层必须是 JSON 对象")  # noqa: TRY004 - 统一按响应字段校验错误处理
    raw = payload.get("summary")
    if not isinstance(raw, str) or not raw.strip():
        raw = payload.get("taste_profile")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("字段 summary 必须是非空字符串")
    summary, clipped = clip_text(raw, TASTE_PROFILE_MAX_LEN)
    if clipped:
        logger.warning("品味画像超过 %s 字，已自动截断", TASTE_PROFILE_MAX_LEN)
    if not CJK_RE.search(summary):
        logger.warning("品味画像中未检测到中文")
    return summary


def maybe_update_taste_profile(
    llm: LLMBackend,
    state: dict[str, Any],
    *,
    today: date,
    recent_library_items: Sequence[RecentLibraryAdd],
) -> TasteProfileUpdate:
    """feedback_log 首次达到 5 条，或新增反馈达到 15 条时，额外调用 LLM 压缩画像；失败仅告警。"""
    feedback_log = state.get("feedback_log")
    if not isinstance(feedback_log, list):
        feedback_log = []
    profile = state.get("taste_profile")
    if not isinstance(profile, dict):
        profile = default_taste_profile()
    try:
        processed = max(0, int(profile.get("processed_feedback_count", 0)))
    except (TypeError, ValueError):
        processed = 0
    total_changes = _feedback_total_changes(feedback_log)
    update = TasteProfileUpdate(
        total_feedback=total_changes,
        processed_before=processed,
        processed_after=processed,
    )
    if not should_update_taste_profile(state):
        logger.info(
            "品味画像：暂不压缩（累计变化 %s 条，已处理 %s 条；首次阈值 %s，增量阈值 %s）",
            total_changes,
            processed,
            TASTE_PROFILE_FIRST_THRESHOLD,
            TASTE_PROFILE_DELTA_THRESHOLD,
        )
        return update

    update.triggered = True
    batch = _select_feedback_batch(feedback_log, processed)
    update.batch_size = len(batch)
    system_prompt, user_prompt = build_taste_profile_prompts(
        old_summary=str(profile.get("summary") or ""),
        feedback_batch=batch,
        recent_library_items=recent_library_items,
    )
    logger.info(
        "品味画像：达到压缩条件（累计变化 %s 条，较上次新增 %s 条），额外请求大模型更新画像",
        total_changes,
        max(0, total_changes - processed),
    )
    try:
        summary = llm.chat_json(system_prompt, user_prompt, validate_taste_profile_payload)
    except Exception as exc:  # noqa: BLE001 - 画像总结失败必须降级，不阻断主流程
        update.error = redact(str(exc)) or type(exc).__name__
        logger.warning(
            "品味画像压缩失败（%s），保留旧画像并继续主流程：%s",
            type(exc).__name__,
            update.error,
        )
        return update

    state["taste_profile"] = {
        "summary": summary,
        "updated_at": today.isoformat(),
        "processed_feedback_count": total_changes,
    }
    update.updated = True
    update.summary = summary
    update.processed_after = total_changes
    logger.info("品味画像已更新（已处理累计变化 %s 条）：%s", total_changes, summary)
    return update
