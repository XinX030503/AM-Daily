"""Normalize, load, and atomically save the existing state format."""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Any

from .config import (
    Config,
)
from .constants import (
    ALLOWED_CATEGORIES,
)
from .errors import (
    DailyDJError,
)
from .models import (
    BlacklistEntry,
)
from .security import (
    logger,
)
from .text import (
    artist_keys,
    clean_single_line,
    format_playlist_description,
)


def default_taste_profile() -> dict[str, Any]:
    return {"summary": "", "updated_at": "", "processed_feedback_count": 0}


def empty_state() -> dict[str, Any]:
    return {
        "version": 1,
        "recommended": {},
        "history": [],
        "last_run": None,
        # ===== 以下为反馈闭环 / 资料库新增 / 品味画像新增字段（旧 state 缺失时自动初始化） =====
        "last_today_tracks": [],
        "feedback_log": [],
        "permanent_blacklist": [],
        "recent_library_adds": [],
        "taste_profile": default_taste_profile(),
        # ===== P0 可恢复更新记录 / P1 反馈来源 =====
        "pending_update": None,
        "last_completed_update": None,
        "last_scheduled_date": None,
        "deferred_archive_tracks": [],
        "permanent_blacklist_sources": {},
    }


def parse_iso_date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _normalize_last_today_tracks(value: Any) -> list[dict[str, str]]:
    if value is None:
        return []
    if not isinstance(value, list):
        logger.warning("state.json 的 last_today_tracks 不是数组，已重置为空")
        return []
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, Mapping):
            continue
        cid = str(item.get("catalog_id") or "").strip()
        if not cid or cid in seen:
            continue
        seen.add(cid)
        result.append(
            {
                "catalog_id": cid,
                "title": clean_single_line(item.get("title")),
                "artist": clean_single_line(item.get("artist")),
                "date": str(item.get("date") or item.get("recommended_date") or "").strip(),
            }
        )
    return result


def _normalize_feedback_log(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list):
        logger.warning("state.json 的 feedback_log 不是数组，已重置为空")
        return []
    by_id: dict[str, dict[str, Any]] = {}
    next_seq = 0
    for item in value:
        if not isinstance(item, Mapping):
            continue
        cid = str(item.get("catalog_id") or "").strip()
        signal = str(item.get("signal") or "").strip().lower()
        if not cid or signal not in {"like", "dislike"}:
            logger.warning("state.json 的 feedback_log 中存在无效条目，已忽略")
            continue
        reasons_raw = item.get("reasons")
        reasons = (
            [str(r) for r in reasons_raw if isinstance(r, str) and r.strip()]
            if isinstance(reasons_raw, list)
            else []
        )
        raw_seq = item.get("change_seq")
        if isinstance(raw_seq, int) and not isinstance(raw_seq, bool) and raw_seq > 0:
            seq = raw_seq
            next_seq = max(next_seq, seq)
        else:
            # 旧版 feedback_log 没有 change_seq：按原有顺序补成累计变化序号，兼容 processed_feedback_count
            next_seq += 1
            seq = next_seq
        entry = {
            "catalog_id": cid,
            "title": clean_single_line(item.get("title")),
            "artist": clean_single_line(item.get("artist")),
            "signal": signal,
            "reasons": list(dict.fromkeys(reasons)),
            "updated_at": str(item.get("updated_at") or "").strip(),
            "change_seq": seq,
        }
        # 同一 catalog_id 重复时以靠后的记录为准
        by_id.pop(cid, None)
        by_id[cid] = entry
    return list(by_id.values())


def _normalize_permanent_blacklist(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        logger.warning("state.json 的 permanent_blacklist 不是数组，已重置为空")
        return []
    result: list[str] = []
    seen: set[str] = set()
    for item in value:
        cid = str(item or "").strip()
        if cid and cid not in seen:
            seen.add(cid)
            result.append(cid)
    return result


def _normalize_recent_kind(value: Any) -> str:
    raw = str(value or "song").strip().lower()
    return "album" if raw in {"album", "albums", "library-albums"} else "song"


def _normalize_recent_library_adds(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list):
        logger.warning("state.json 的 recent_library_adds 不是数组，已重置为空")
        return []
    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for item in value:
        if not isinstance(item, Mapping):
            continue
        cid = str(item.get("catalog_id") or "").strip()
        if not cid:
            continue
        kind = _normalize_recent_kind(item.get("kind"))
        genres_raw = item.get("genres")
        genres = (
            [str(g) for g in genres_raw if isinstance(g, str) and g.strip()]
            if isinstance(genres_raw, list)
            else []
        )
        first_seen = str(item.get("first_seen") or item.get("last_seen") or "").strip()
        last_seen = str(item.get("last_seen") or first_seen).strip()
        by_key[(kind, cid)] = {
            "catalog_id": cid,
            "title": clean_single_line(item.get("title")),
            "artist": clean_single_line(item.get("artist")),
            "kind": kind,
            "album": clean_single_line(item.get("album")),
            "genres": list(dict.fromkeys(genres)),
            "first_seen": first_seen,
            "last_seen": last_seen,
            "library_id": str(item.get("library_id") or "").strip(),
        }
    return list(by_key.values())


def _normalize_permanent_blacklist_sources(value: Any) -> dict[str, str]:
    if not isinstance(value, Mapping):
        return {}
    result: dict[str, str] = {}
    for key, source in value.items():
        cid = str(key or "").strip()
        src = str(source or "").strip().lower()
        if cid and src in {"removed_only", "explicit"}:
            result[cid] = src
    return result


def _normalize_plan_target_track(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, Mapping):
        return None
    cid = str(item.get("catalog_id") or "").strip()
    if not cid:
        return None
    category = str(item.get("category") or "").strip().lower()
    if category not in ALLOWED_CATEGORIES:
        category = ""
    return {
        "catalog_id": cid,
        "title": clean_single_line(item.get("title")),
        "artist": clean_single_line(item.get("artist")),
        "album": clean_single_line(item.get("album")),
        "reason": clean_single_line(item.get("reason")),
        "category": category,
        "url": clean_single_line(item.get("url")),
        "requested_title": clean_single_line(item.get("requested_title")),
        "requested_artist": clean_single_line(item.get("requested_artist")),
    }


def _normalize_plan_original_track(item: Any) -> dict[str, str] | None:
    if not isinstance(item, Mapping):
        return None
    library_id = str(item.get("library_id") or "").strip()
    catalog_id = str(item.get("catalog_id") or "").strip()
    if not library_id and not catalog_id:
        return None
    return {
        "library_id": library_id,
        "catalog_id": catalog_id,
        "title": clean_single_line(item.get("title")),
        "artist": clean_single_line(item.get("artist")),
        "album": clean_single_line(item.get("album")),
    }


def _normalize_track_snapshot(value: Any, field_name: str) -> list[dict[str, str]]:
    if not isinstance(value, list):
        raise DailyDJError(f"state.json 的 {field_name} 缺失或不是数组")
    tracks = [track for item in value if (track := _normalize_plan_original_track(item))]
    if len(tracks) != len(value):
        raise DailyDJError(f"state.json 的 {field_name} 存在无效条目，已中止")
    return tracks


def _normalize_pending_update(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise DailyDJError("state.json 的 pending_update 不是对象，已中止以免破坏可恢复更新")
    plan_date = parse_iso_date(value.get("date"))
    if plan_date is None:
        raise DailyDJError("state.json 的 pending_update.date 非法，已中止以免覆盖恢复记录")
    raw_targets = value.get("target_tracks")
    if not isinstance(raw_targets, list):
        raise DailyDJError("state.json 的 pending_update.target_tracks 缺失或不是数组")
    targets = [t for t in (_normalize_plan_target_track(i) for i in raw_targets) if t]
    if not targets or len(targets) != len(raw_targets):
        raise DailyDJError("state.json 的 pending_update.target_tracks 存在无效条目，已中止")
    originals = _normalize_track_snapshot(
        value.get("original_tracks"), "pending_update.original_tracks"
    )
    archive_history = value.get("archive_history", True)
    if not isinstance(archive_history, bool):
        raise DailyDJError("state.json 的 pending_update.archive_history 必须是布尔值")
    archive_tracks = _normalize_track_snapshot(
        value.get("archive_tracks", originals if archive_history else []),
        "pending_update.archive_tracks",
    )
    theme = clean_single_line(value.get("theme"))
    intro = clean_single_line(value.get("intro"))
    description = clean_single_line(value.get("description")) or format_playlist_description(
        plan_date, theme, intro
    )
    quota_raw = value.get("quota_counts")
    actual_raw = value.get("category_counts")
    quota: dict[str, int] = {}
    actual: dict[str, int] = {}
    for cat in ALLOWED_CATEGORIES:
        for source, dest in ((quota_raw, quota), (actual_raw, actual)):
            if isinstance(source, Mapping):
                try:
                    dest[cat] = max(0, int(source.get(cat, 0)))
                except (TypeError, ValueError):
                    dest[cat] = 0
    degraded_raw = value.get("degraded")
    degraded = (
        [clean_single_line(x) for x in degraded_raw if clean_single_line(x)]
        if isinstance(degraded_raw, list)
        else []
    )
    plan_id = str(value.get("plan_id") or f"{plan_date.isoformat()}-recovered").strip()
    created_at = str(value.get("created_at") or "").strip()

    def _str_list(raw: Any) -> list[str]:
        if not isinstance(raw, list):
            return []
        return list(dict.fromkeys(str(x).strip() for x in raw if str(x or "").strip()))

    return {
        "plan_id": plan_id,
        "date": plan_date.isoformat(),
        "theme": theme,
        "intro": intro,
        "description": description,
        "target_tracks": targets,
        "original_tracks": originals,
        "archive_history": archive_history,
        "archive_tracks": archive_tracks,
        "quota_counts": quota,
        "category_counts": actual,
        "degraded": degraded,
        "created_at": created_at,
        "updated_at": str(value.get("updated_at") or created_at).strip(),
        "append_ambiguous": _str_list(value.get("append_ambiguous")),
        "archive_ambiguous": _str_list(value.get("archive_ambiguous")),
        "ambiguous_at": str(value.get("ambiguous_at") or "").strip(),
        "resent": _str_list(value.get("resent")),
    }


def _normalize_last_completed_update(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    if parse_iso_date(value.get("date")) is None:
        return None
    result = dict(value)
    result["date"] = str(value.get("date"))
    return result


def _normalize_taste_profile(value: Any) -> dict[str, Any]:
    profile = default_taste_profile()
    if value is None:
        return profile
    if not isinstance(value, Mapping):
        logger.warning("state.json 的 taste_profile 不是对象，已重置为默认值")
        return profile
    profile["summary"] = clean_single_line(value.get("summary"))
    profile["updated_at"] = str(value.get("updated_at") or "").strip()
    processed = value.get("processed_feedback_count", 0)
    if isinstance(processed, bool):
        processed = 0
    try:
        profile["processed_feedback_count"] = max(0, int(processed))
    except (TypeError, ValueError):
        profile["processed_feedback_count"] = 0
    return profile


def load_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        logger.info("未找到 state.json，按全新状态启动")
        return empty_state()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise DailyDJError(f"读取 {path.name} 失败（{type(exc).__name__})") from None
    except json.JSONDecodeError:
        raise DailyDJError(f"{path.name} 不是合法 JSON，已中止以免覆盖历史防重记录") from None
    if not isinstance(raw, dict):
        raise DailyDJError(f"{path.name} 顶层必须是 JSON 对象")

    recommended_raw = raw.get("recommended", {})
    history_raw = raw.get("history", [])
    if not isinstance(recommended_raw, dict):
        raise DailyDJError(f"{path.name} 的 recommended 字段必须是对象")
    if not isinstance(history_raw, list):
        raise DailyDJError(f"{path.name} 的 history 字段必须是数组")

    state = empty_state()
    # 严格向后兼容：保留既有字段以及历史/自定义字段（例如旧结构里的 history_pool、recent_recommended）
    known_keys = set(state.keys())
    for key, value in raw.items():
        if key not in known_keys:
            state[key] = value
    state["recommended"] = {
        str(key): value for key, value in recommended_raw.items() if isinstance(value, dict)
    }
    state["history"] = [entry for entry in history_raw if isinstance(entry, dict)]
    state["deferred_archive_tracks"] = _normalize_track_snapshot(
        raw.get("deferred_archive_tracks", []), "deferred_archive_tracks"
    )
    state["last_run"] = raw.get("last_run") if isinstance(raw.get("last_run"), dict) else None
    state["last_today_tracks"] = _normalize_last_today_tracks(raw.get("last_today_tracks"))
    state["feedback_log"] = _normalize_feedback_log(raw.get("feedback_log"))
    state["permanent_blacklist"] = _normalize_permanent_blacklist(raw.get("permanent_blacklist"))
    state["recent_library_adds"] = _normalize_recent_library_adds(raw.get("recent_library_adds"))
    state["taste_profile"] = _normalize_taste_profile(raw.get("taste_profile"))
    state["pending_update"] = _normalize_pending_update(raw.get("pending_update"))
    state["last_completed_update"] = _normalize_last_completed_update(
        raw.get("last_completed_update")
    )
    previous = state["last_completed_update"] or state["last_run"] or {}
    scheduled_date = parse_iso_date(raw.get("last_scheduled_date", previous.get("date")))
    state["last_scheduled_date"] = scheduled_date.isoformat() if scheduled_date else None
    state["permanent_blacklist_sources"] = _normalize_permanent_blacklist_sources(
        raw.get("permanent_blacklist_sources")
    )
    return state


def save_state(path: Path, state: dict[str, Any]) -> None:
    """原子落盘：先写同目录临时文件，再 os.replace 替换。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".state-", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(state, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    except OSError as exc:
        raise DailyDJError(f"写入 {path.name} 失败（{type(exc).__name__}）") from None


def get_active_recommendations(
    state: Mapping[str, Any], today: date, dedupe_days: int
) -> list[BlacklistEntry]:
    """返回仍在 DEDUPE_DAYS 黑名单窗口内的已推荐曲目。"""
    active: list[BlacklistEntry] = []
    recommended = state.get("recommended") if isinstance(state.get("recommended"), Mapping) else {}
    for key, entry in recommended.items():
        if not isinstance(entry, Mapping):
            continue
        rec_date = parse_iso_date(entry.get("recommended_date"))
        if rec_date is None:
            logger.warning("state.json 中推荐记录 %s 缺少合法日期，已忽略", key)
            continue
        if (today - rec_date).days >= dedupe_days:
            continue
        catalog_id = str(entry.get("catalog_id") or key)
        active.append(
            BlacklistEntry(
                catalog_id=catalog_id,
                title=clean_single_line(entry.get("title")),
                artist=clean_single_line(entry.get("artist")),
                recommended_date=rec_date.isoformat(),
            )
        )
    active.sort(key=lambda item: (item.recommended_date, item.catalog_id), reverse=True)
    return active


def get_artist_cooldown_keys(state: Mapping[str, Any], today: date, days: int) -> set[str]:
    """Artist names from the preceding N calendar days in the recommendation ledger."""
    artists: set[str] = set()
    recommended = state.get("recommended")
    if days <= 0 or not isinstance(recommended, Mapping):
        return artists
    for entry in recommended.values():
        if not isinstance(entry, Mapping):
            continue
        recommended_date = parse_iso_date(entry.get("recommended_date"))
        if recommended_date is not None and 1 <= (today - recommended_date).days <= days:
            artists.update(artist_keys(clean_single_line(entry.get("artist"))))
    return artists


def _ledger_retention_days(config: Config) -> int:
    # A later refresh on the same date must still see the oldest cooldown day.
    return max(config.dedupe_days, config.artist_cooldown_days + 1)


def prune_recommended_ledger(state: dict[str, Any], today: date, dedupe_days: int) -> int:
    recommended = state.setdefault("recommended", {})
    expired_keys = [
        key
        for key, entry in recommended.items()
        if not isinstance(entry, Mapping)
        or parse_iso_date(entry.get("recommended_date")) is None
        or (today - parse_iso_date(entry.get("recommended_date"))).days >= dedupe_days  # type: ignore[operator]
    ]
    for key in expired_keys:
        recommended.pop(key, None)
    return len(expired_keys)


def prune_history_state(
    state: dict[str, Any], today: date, retention_days: int
) -> list[dict[str, Any]]:
    """移除 state 中超过保留期的历史记录，并返回被移除的条目供歌单删除。"""
    kept: list[dict[str, Any]] = []
    expired: list[dict[str, Any]] = []
    for entry in state.get("history", []):
        if not isinstance(entry, dict):
            continue
        archived_date = parse_iso_date(entry.get("archived_date"))
        if archived_date is None or (today - archived_date).days >= retention_days:
            expired.append(entry)
        else:
            kept.append(entry)
    state["history"] = kept
    return expired
