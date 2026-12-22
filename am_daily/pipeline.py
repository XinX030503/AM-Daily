"""Coordinate selection, planning, recovery, and execution."""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

from .apple import (
    AppleAdapter,
)
from .config import (
    Config,
    current_date,
)
from .constants import (
    FEEDBACK_RECENT_DAYS,
)
from .errors import (
    ConfigError,
    DailyDJError,
    PlanApplyError,
)
from .feedback import (
    _feedback_total_changes,
    get_permanent_blacklist_entries,
    get_recent_feedback_entries,
    get_recent_library_catalog_ids,
    maybe_update_taste_profile,
    prune_feedback_log,
    refresh_library_adds,
    scan_feedback,
)
from .git_sync import (
    persist_state_to_remote,
)
from .llm import (
    LLMBackend,
)
from .models import (
    ExclusionIndex,
    FeedbackScanResult,
    LibraryTrack,
    RecentLibraryRefresh,
    Recommendation,
    RecommendationCandidate,
    SelectionReport,
    TasteProfileUpdate,
)
from .planner import (
    _archive_snapshot,
    apply_update_plan,
    build_update_plan,
    is_completed_for_date,
    plan_date_of,
)
from .prompts import (
    generate_recommendations,
    generate_top_up_candidates,
)
from .security import (
    logger,
    redact,
)
from .selection import (
    select_valid_tracks_report,
)
from .state import (
    _ledger_retention_days,
    get_active_recommendations,
    get_artist_cooldown_keys,
    load_state,
    save_state,
)
from .summary import (
    _load_summary_file,
    _normalized_category_counts,
    _plan_summary_fields,
    _print_dry_run,
    _ratio_from_counts,
    update_summary_file,
)
from .text import (
    clean_single_line,
)


def _analyze_selection(
    config: Config,
    apple: AppleAdapter,
    llm: LLMBackend,
    state: dict[str, Any],
    *,
    run_date: date,
    sleep: Callable[[float], None],
) -> dict[str, Any]:
    """只读分析与选歌（不触碰歌单、不落盘）；供 dry-run 与 prepare 共用。"""
    degraded: list[str] = []

    # 1. 正负反馈扫描：读取当前今日歌单必须在归档/清空之前
    current_today_tracks: list[LibraryTrack] | None = None
    if config.today_playlist_id:
        try:
            current_today_tracks = apple.get_library_playlist_tracks(config.today_playlist_id)
        except Exception as exc:  # noqa: BLE001 - 新增读取接口必须独立容错
            logger.warning(
                "读取今日歌单当前曲目以扫描反馈失败（%s），本次跳过滑删检测并继续：%s",
                type(exc).__name__,
                redact(str(exc)),
            )
            degraded.append("今日歌单反馈读取降级")
    else:
        logger.info(
            "未配置 TODAY_PLAYLIST_ID（dry-run 可省略），跳过今日歌单滑删检测，仍会查询近期推荐反馈"
        )
    try:
        feedback_result = scan_feedback(
            apple,
            state,
            today=run_date,
            current_today_tracks=current_today_tracks,
        )
    except Exception as exc:  # noqa: BLE001 - 反馈扫描任何异常都不能阻断每日歌单
        logger.warning(
            "反馈扫描出现未预期异常（%s），已跳过并继续主流程：%s",
            type(exc).__name__,
            redact(str(exc)),
        )
        feedback_result = FeedbackScanResult(degraded=["反馈扫描降级"])
    degraded.extend(feedback_result.degraded)

    # 2. 资料库最近新增（30 天缓存 + relate=library 复查，独立容错）
    try:
        library_refresh = refresh_library_adds(apple, state, today=run_date)
    except Exception as exc:  # noqa: BLE001 - 新增读取接口必须独立容错
        logger.warning(
            "资料库近期新增刷新出现未预期异常（%s），已跳过并继续主流程：%s",
            type(exc).__name__,
            redact(str(exc)),
        )
        library_refresh = RecentLibraryRefresh(fetch_ok=False, degraded=["资料库新增刷新降级"])
    degraded.extend(library_refresh.degraded)

    # 3. 动态品味画像压缩（达到阈值才额外调用 LLM；失败保留旧画像与待处理变化）
    try:
        taste_update = maybe_update_taste_profile(
            llm,
            state,
            today=run_date,
            recent_library_items=library_refresh.prompt_items,
        )
    except Exception as exc:  # noqa: BLE001 - 画像压缩失败绝不能阻断主流程
        logger.warning(
            "品味画像压缩出现未预期异常（%s），保留旧画像并继续主流程：%s",
            type(exc).__name__,
            redact(str(exc)),
        )
        taste_update = TasteProfileUpdate(
            total_feedback=_feedback_total_changes(state.get("feedback_log")),
            error=redact(str(exc)),
            triggered=True,
        )
    if taste_update.triggered and not taste_update.updated:
        degraded.append("品味画像压缩降级")

    # 4. 组装选歌上下文并调用大模型 + 日区曲库校验（含 60/30/10 最终配额与一次补选）
    blacklist_entries = get_active_recommendations(state, run_date, config.dedupe_days)
    permanent_entries = get_permanent_blacklist_entries(state)
    taste_summary = clean_single_line((state.get("taste_profile") or {}).get("summary"))
    recent_likes = get_recent_feedback_entries(state, run_date, "like")
    recent_dislikes = get_recent_feedback_entries(state, run_date, "dislike")
    logger.info(
        "黑名单：近 %s 天已推荐 %s 首，永久黑名单 %s 首；近 %s 天反馈 like %s / dislike %s，"
        "资料库近期新欢 %s 项",
        config.dedupe_days,
        len(blacklist_entries),
        len(permanent_entries),
        FEEDBACK_RECENT_DAYS,
        len(recent_likes),
        len(recent_dislikes),
        len(library_refresh.prompt_items),
    )
    profile = apple.get_listening_profile()
    prompt_kwargs: dict[str, Any] = {
        "today": run_date,
        "storefront": config.apple_storefront,
        "daily_track_count": config.daily_track_count,
        "profile": profile,
        "blacklist": blacklist_entries,
        "dedupe_days": config.dedupe_days,
        "permanent_blacklist": permanent_entries,
        "taste_profile_summary": taste_summary,
        "recent_likes": recent_likes,
        "recent_library_adds": library_refresh.prompt_items,
        "recent_dislikes": recent_dislikes,
        "listener_preferences": config.listener_preferences,
    }
    theme, intro, candidates = generate_recommendations(
        llm,
        config=config,
        today=run_date,
        profile=profile,
        blacklist=blacklist_entries,
        permanent_blacklist=permanent_entries,
        taste_profile_summary=taste_summary,
        recent_likes=recent_likes,
        recent_library_adds=library_refresh.prompt_items,
        recent_dislikes=recent_dislikes,
    )
    blacklist_index = ExclusionIndex.from_entries(blacklist_entries)
    recent_index = ExclusionIndex.from_profile_items([*profile.recent, *profile.heavy])
    permanent_index = ExclusionIndex.from_entries(permanent_entries)

    def top_up(
        deficits: dict[str, int],
        selected: Sequence[Recommendation],
        requested_total: int,
    ) -> list[RecommendationCandidate]:
        return generate_top_up_candidates(
            llm,
            config=config,
            prompt_args=prompt_kwargs,
            deficits=deficits,
            selected=selected,
            requested_total=requested_total,
        )

    report = select_valid_tracks_report(
        candidates,
        apple=apple,
        daily_track_count=config.daily_track_count,
        blacklist=blacklist_index,
        recent=recent_index,
        sleep=sleep,
        allow_instrumental=config.allow_instrumental,
        permanent=permanent_index,
        library_added_ids=get_recent_library_catalog_ids(state),
        cooldown_artists=get_artist_cooldown_keys(state, run_date, config.artist_cooldown_days),
        top_up=top_up,
    )
    if report.top_up_degraded:
        degraded.append("补选候选降级")
    if report.search_errors:
        degraded.append("部分候选曲库搜索出错")
    return {
        "theme": theme,
        "intro": intro,
        "report": report,
        "feedback_result": feedback_result,
        "library_refresh": library_refresh,
        "taste_update": taste_update,
        "degraded": list(dict.fromkeys(degraded)),
    }


def _prepare_summary_base(
    *,
    run_date: date,
    config: Config,
    report: SelectionReport,
    degraded: Sequence[str],
) -> dict[str, Any]:
    return {
        "action": "prepared",
        "date": run_date.isoformat(),
        "valid_tracks": len(report.picks),
        "target_tracks": config.daily_track_count,
        "category_counts": dict(report.actual_counts),
        "quota_counts": dict(report.quota_counts),
        "category_ratio": dict(report.actual_ratio),
        "degraded": list(dict.fromkeys(d for d in degraded if d)),
        "apple_verified": False,
        "top_up_used": report.top_up_used,
        "fallback_used": report.fallback_used,
    }


def run_dry_pipeline(
    config: Config,
    apple: AppleAdapter,
    llm: LLMBackend,
    *,
    today: date | None = None,
    sleep: Callable[[float], None] = time.sleep,
    printer: Callable[[str], Any] = print,
) -> int:
    run_date = today or current_date(config.app_timezone)
    logger.info(
        "开始 DRY RUN：日期 %s，区服 %s，目标 %s 首，模型 %s",
        run_date.isoformat(),
        config.apple_storefront,
        config.daily_track_count,
        config.llm_model,
    )
    state = load_state(config.state_path)
    pending = state.get("pending_update")
    pending_notice = ""
    if pending:
        pending_notice = f"检测到未完成更新记录（计划日期 {pending.get('date')}）；DRY RUN 只读，不会恢复、修改或清理该记录"
        logger.warning("%s", pending_notice)
    analysis = _analyze_selection(config, apple, llm, state, run_date=run_date, sleep=sleep)
    _print_dry_run(
        config=config,
        today=run_date,
        theme=analysis["theme"],
        intro=analysis["intro"],
        picks=analysis["report"].picks,
        feedback_result=analysis["feedback_result"],
        library_refresh=analysis["library_refresh"],
        taste_update=analysis["taste_update"],
        selection_report=analysis["report"],
        pending_notice=pending_notice,
        printer=printer,
    )
    if analysis["degraded"]:
        logger.info("DRY RUN 降级项：%s", "、".join(analysis["degraded"]))
    logger.info(
        "DRY RUN 完成：未修改任何 Apple Music 歌单、state.json 或恢复记录，也未提交任何内容（分析结果仅用于展示，不落盘）"
    )
    return 0


def _plan_ambiguity_signature(plan: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        tuple(plan.get("append_ambiguous") or []),
        tuple(plan.get("archive_ambiguous") or []),
        str(plan.get("ambiguous_at") or ""),
    )


def _persist_ambiguity_marker_if_needed(
    config: Config,
    state: dict[str, Any],
    plan: Mapping[str, Any],
    before_signature: tuple[Any, ...],
) -> None:
    if _plan_ambiguity_signature(plan) == before_signature:
        return
    try:
        save_state(config.state_path, state)
        logger.warning(
            "已把追加结果不确定的标记写入 state.json 的 pending_update，供下次续跑先做只读确认"
        )
    except DailyDJError as exc:
        logger.warning("保存追加不确定标记失败（不影响保留恢复计划）：%s", redact(str(exc)))


def prepare_update(
    config: Config,
    apple: AppleAdapter,
    llm: LLMBackend,
    *,
    today: date | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """prepare 阶段：绝不执行任何 Apple 写入。

    - 若仍有待恢复计划（同日或跨日）：不覆盖、不执行，只提示先运行 --recover；
    - 若今日已完成：默认跳过；
    - 否则生成今天的新计划并原子落盘，等待恢复/提交计划后由 apply 阶段写入。
    """
    run_date = today or current_date(config.app_timezone)
    if not config.today_playlist_id or not config.history_playlist_id:
        raise ConfigError("正式运行必须配置 TODAY_PLAYLIST_ID 与 HISTORY_PLAYLIST_ID")
    logger.info(
        "开始 PREPARE：日期 %s，区服 %s，目标 %s 首，模型 %s",
        run_date.isoformat(),
        config.apple_storefront,
        config.daily_track_count,
        config.llm_model,
    )
    state = load_state(config.state_path)
    pending = state.get("pending_update")
    existing_summary = _load_summary_file()

    if pending:
        pending_date = plan_date_of(pending)
        logger.warning(
            "检测到未完成更新计划（计划日期 %s，今天 %s，plan_id=%s）：PREPARE 不写入 Apple Music、"
            "不覆盖原计划；请先运行 --recover 恢复阶段执行并落盘后再准备今天的新计划",
            pending_date.isoformat(),
            run_date.isoformat(),
            pending.get("plan_id"),
        )
        update_summary_file(
            {
                "action": "recovery_required",
                "date": run_date.isoformat(),
                "target_tracks": config.daily_track_count,
                "stale_recovered": pending_date != run_date,
                **_plan_summary_fields(pending),
            }
        )
        return 0

    if not config.force and is_completed_for_date(
        state, run_date, scheduled=config.archive_history
    ):
        if existing_summary.get("action") == "recovered":
            logger.info(
                "今日（%s）计划已在恢复阶段完成并落盘，无需重新选歌或生成新计划",
                run_date.isoformat(),
            )
            update_summary_file(
                {
                    "action": "recovered_completed",
                    "date": run_date.isoformat(),
                    "stale_recovered": bool(existing_summary.get("stale_recovered")),
                }
            )
            return 0
        logger.info(
            "今日（%s）更新已完成；同日重复运行默认跳过（如需强制重跑请使用 --force）",
            run_date.isoformat(),
        )
        completed = state.get("last_completed_update") or {}
        last_run = state.get("last_run") if isinstance(state.get("last_run"), Mapping) else {}
        counts = completed.get("category_counts") or last_run.get("category_counts") or {}
        track_count = completed.get("track_count", last_run.get("track_count", 0))
        update_summary_file(
            {
                "action": "completed_skip",
                "date": run_date.isoformat(),
                "valid_tracks": track_count,
                "target_tracks": config.daily_track_count,
                "category_counts": _normalized_category_counts(counts),
                "category_ratio": _ratio_from_counts(counts),
                "degraded": [],
                "apple_verified": False,
                "stale_recovered": bool(existing_summary.get("stale_recovered")),
                "plan_id": completed.get("plan_id") or last_run.get("plan_id") or "-",
                "pending_date": None,
            }
        )
        return 0

    # 跨日计划已在恢复阶段续跑时，通过落盘的 last_completed_update 或摘要识别 stale_recovered
    completed_meta = (
        state.get("last_completed_update")
        if isinstance(state.get("last_completed_update"), Mapping)
        else {}
    )
    inferred_stale = (
        completed_meta.get("completed_at") == run_date.isoformat()
        and completed_meta.get("date") != run_date.isoformat()
    )
    stale_recovered = bool(existing_summary.get("stale_recovered")) or inferred_stale

    analysis = _analyze_selection(config, apple, llm, state, run_date=run_date, sleep=sleep)
    report: SelectionReport = analysis["report"]
    if pruned_feedback := prune_feedback_log(state, run_date):
        logger.info("清理已处理且超过保留期的反馈记录 %s 条", pruned_feedback)

    # 原始歌单快照：必须完整读到才能创建计划；读取失败/不完整则中止，不写入任何歌单
    try:
        original_tracks = apple.get_library_playlist_tracks(config.today_playlist_id)
    except Exception as exc:  # noqa: BLE001 - 无法完整读取原始歌单时绝不继续
        raise DailyDJError(
            f"读取「今日推荐」原始歌单快照失败或结果不完整（{type(exc).__name__}），"
            f"未创建更新计划、未改动任何歌单：{redact(str(exc))}"
        ) from None

    plan = build_update_plan(
        run_date=run_date,
        theme=analysis["theme"],
        intro=analysis["intro"],
        picks=report.picks,
        original_tracks=original_tracks,
        report=report,
        degraded=analysis["degraded"],
        archive_history=config.archive_history,
        archive_tracks=_archive_snapshot(state, original_tracks, run_date),
    )
    state["pending_update"] = plan
    save_state(config.state_path, state)
    summary = _prepare_summary_base(
        run_date=run_date, config=config, report=report, degraded=analysis["degraded"]
    )
    summary.update(
        {
            "plan_id": plan["plan_id"],
            "pending_date": plan["date"],
            "stale_recovered": stale_recovered,
        }
    )
    update_summary_file(summary)
    logger.info(
        "更新计划已持久化：plan_id=%s，目标 %s 首，原始歌单快照 %s 首，分类 %s；"
        "PREPARE 阶段未执行任何 Apple 写操作",
        plan["plan_id"],
        len(plan["target_tracks"]),
        len(plan["original_tracks"]),
        report.actual_counts,
    )
    return 0


def _make_intent_persister(
    config: Config, state: dict[str, Any], *, remote_persist: bool
) -> Callable[[], None]:
    """POST 前持久化不确定写入意图：本地原子落盘；Actions 用 git 提交并推送远端并确认 tip。"""
    branch_name = os.environ.get("STATE_BRANCH", "").strip()

    def persist() -> None:
        # 先把内存中的意图原子写入本地 state.json，再提交并推送到远端并确认 tip
        save_state(config.state_path, state)
        if remote_persist:
            persist_state_to_remote(config.state_path, branch=branch_name)

    return persist


def _require_compatible_update(config: Config, plan: Mapping[str, Any]) -> None:
    if plan["archive_history"] and not config.archive_history:
        update_summary_file({**_plan_summary_fields(plan), "action": "scheduled_recovery_required"})
        raise DailyDJError(
            "存在尚未完成的定时更新计划，刷新AM日推已停止。"
            "请等下一次定时运行恢复该计划，手动刷新不会改动「近7天日推」。"
            "如需放弃该计划，请手动运行并勾选 discard_pending。"
        )


def discard_pending_update(state_path: Path) -> int:
    """用户明确要求时放弃待恢复计划：只改 state.json，不访问 Apple Music。"""
    state = load_state(state_path)
    plan = state.get("pending_update")
    if not plan:
        logger.info("没有待恢复的 pending_update，无需放弃")
        return 0
    # 计划可能只执行了一半：保留待归档旧歌，由后续定时运行去重后归档
    state["deferred_archive_tracks"] = plan["archive_tracks"]
    # 歌单可能已被该计划改动，清空快照以免把程序移除的旧歌误判为用户滑删并永久拉黑
    state["last_today_tracks"] = []
    state["pending_update"] = None
    save_state(state_path, state)
    logger.warning(
        "已按要求放弃更新计划 %s（日期 %s）；未改动任何歌单，下次准备阶段会按歌单现状重新生成计划",
        plan.get("plan_id"),
        plan.get("date"),
    )
    return 0


def recover_pending_update(
    config: Config,
    apple: AppleAdapter,
    *,
    today: date | None = None,
    sleep: Callable[[float], None] = time.sleep,
    remote_persist: bool = False,
) -> int:
    """明确的恢复阶段：只执行已持久化的 pending_update（同日或跨日），成功后立即落盘 state.json。

    没有 pending_update 时安全返回 0；恢复失败会保存追加不确定标记（如有）并向上抛错，
    由 Actions 阻止进入当天 Prepare。
    """
    run_date = today or current_date(config.app_timezone)
    if not config.today_playlist_id or not config.history_playlist_id:
        raise ConfigError("正式运行必须配置 TODAY_PLAYLIST_ID 与 HISTORY_PLAYLIST_ID")
    state = load_state(config.state_path)
    plan = state.get("pending_update")
    if not plan:
        logger.info("恢复阶段：没有待恢复的 pending_update，无需执行恢复")
        return 0
    _require_compatible_update(config, plan)
    pending_date = plan_date_of(plan)
    stale_recovered = pending_date != run_date
    if stale_recovered:
        logger.warning(
            "恢复阶段：检测到跨日未完成计划（计划日期 %s，今天 %s），先按原计划幂等续跑并落盘恢复结果，"
            "再进入今天的准备阶段",
            pending_date.isoformat(),
            run_date.isoformat(),
        )
    else:
        logger.info(
            "恢复阶段：检测到同日未完成计划（%s，plan_id=%s），按原计划幂等续跑",
            pending_date.isoformat(),
            plan.get("plan_id"),
        )
    before_signature = _plan_ambiguity_signature(plan)
    persist_intent = _make_intent_persister(config, state, remote_persist=remote_persist)
    try:
        result = apply_update_plan(
            apple,
            state,
            plan,
            today=run_date,
            today_playlist_id=config.today_playlist_id,
            history_playlist_id=config.history_playlist_id,
            history_retention_days=config.history_retention_days,
            dedupe_days=_ledger_retention_days(config),
            sleep=sleep,
            persist_intent=persist_intent,
        )
    except PlanApplyError:
        _persist_ambiguity_marker_if_needed(config, state, plan, before_signature)
        update_summary_file(
            {
                "action": "apply_failed",
                "date": run_date.isoformat(),
                "target_tracks": len(plan.get("target_tracks", [])),
                "stale_recovered": stale_recovered,
                **_plan_summary_fields(plan),
            }
        )
        raise
    try:
        save_state(config.state_path, state)
    except DailyDJError:
        update_summary_file(
            {
                "action": "apply_failed",
                "date": run_date.isoformat(),
                "target_tracks": len(plan.get("target_tracks", [])),
                "stale_recovered": stale_recovered,
                **_plan_summary_fields(plan),
                "apple_verified": True,
                "pending_date": pending_date.isoformat(),
            }
        )
        raise
    update_summary_file(
        {
            "action": "recovered",
            "date": run_date.isoformat(),
            "plan_id": result.plan_id,
            "pending_date": None,
            "valid_tracks": result.track_count,
            "target_tracks": len(plan.get("target_tracks", [])),
            "category_counts": result.category_counts,
            "quota_counts": _normalized_category_counts(plan.get("quota_counts")),
            "category_ratio": _ratio_from_counts(result.category_counts),
            "degraded": list(plan.get("degraded") or []),
            "apple_verified": True,
            "stale_recovered": stale_recovered,
        }
    )
    logger.info(
        "恢复阶段完成：原计划 %s（日期 %s）%s 首已回读核对完成，pending_update 已清除且恢复结果已落盘；"
        "请先确认该 state.json 已成功推送到远端，再进入当天 Prepare",
        result.plan_id,
        pending_date.isoformat(),
        result.track_count,
    )
    return 0


def apply_pending_update(
    config: Config,
    apple: AppleAdapter,
    *,
    today: date | None = None,
    sleep: Callable[[float], None] = time.sleep,
    remote_persist: bool = False,
) -> int:
    """apply 阶段：幂等执行已持久化的 pending_update，并原子落盘最终 state.json。"""
    run_date = today or current_date(config.app_timezone)
    if not config.today_playlist_id or not config.history_playlist_id:
        raise ConfigError("正式运行必须配置 TODAY_PLAYLIST_ID 与 HISTORY_PLAYLIST_ID")
    state = load_state(config.state_path)
    plan = state.get("pending_update")
    if not plan:
        if is_completed_for_date(state, run_date, scheduled=config.archive_history):
            logger.info("今日（%s）更新已完成，无需重复执行 apply", run_date.isoformat())
            return 0
        raise DailyDJError("没有待执行的更新计划（请先运行 --prepare 生成并持久化计划）")
    _require_compatible_update(config, plan)
    pending_date = plan_date_of(plan)
    if pending_date != run_date:
        logger.warning(
            "正在执行跨日未完成更新计划（计划日期 %s，今天 %s），将按原计划幂等续跑",
            pending_date.isoformat(),
            run_date.isoformat(),
        )
    logger.info(
        "开始 APPLY：plan_id=%s，计划日期 %s，目标 %s 首，原快照 %s 首",
        plan.get("plan_id"),
        pending_date.isoformat(),
        len(plan.get("target_tracks", [])),
        len(plan.get("original_tracks", [])),
    )
    before_signature = _plan_ambiguity_signature(plan)
    persist_intent = _make_intent_persister(config, state, remote_persist=remote_persist)
    try:
        result = apply_update_plan(
            apple,
            state,
            plan,
            today=run_date,
            today_playlist_id=config.today_playlist_id,
            history_playlist_id=config.history_playlist_id,
            history_retention_days=config.history_retention_days,
            dedupe_days=_ledger_retention_days(config),
            sleep=sleep,
            persist_intent=persist_intent,
        )
    except PlanApplyError:
        _persist_ambiguity_marker_if_needed(config, state, plan, before_signature)
        update_summary_file(
            {
                "action": "apply_failed",
                "date": run_date.isoformat(),
                "target_tracks": len(plan.get("target_tracks", [])),
                **_plan_summary_fields(plan),
            }
        )
        raise
    try:
        save_state(config.state_path, state)
    except DailyDJError:
        update_summary_file(
            {
                "action": "apply_failed",
                "date": run_date.isoformat(),
                "target_tracks": len(plan.get("target_tracks", [])),
                **_plan_summary_fields(plan),
                "apple_verified": True,
                "pending_date": pending_date.isoformat(),
            }
        )
        raise
    previous_summary = _load_summary_file()
    update_summary_file(
        {
            "action": "applied",
            "date": run_date.isoformat(),
            "plan_id": result.plan_id,
            "pending_date": None,
            "valid_tracks": result.track_count,
            "target_tracks": len(plan.get("target_tracks", [])),
            "category_counts": result.category_counts,
            "quota_counts": _normalized_category_counts(plan.get("quota_counts")),
            "category_ratio": _ratio_from_counts(result.category_counts),
            "degraded": list(plan.get("degraded") or []),
            "apple_verified": True,
            "stale_recovered": bool(previous_summary.get("stale_recovered")),
        }
    )
    logger.info(
        "全部完成：今日推荐 %s 首已回读核对写入，简介为「%s」，state.json 已原子落盘并清除 pending_update",
        result.track_count,
        result.description,
    )
    return 0


def run_pipeline(
    config: Config,
    apple: AppleAdapter,
    llm: LLMBackend,
    *,
    today: date | None = None,
    sleep: Callable[[float], None] = time.sleep,
    printer: Callable[[str], Any] = print,
) -> int:
    """统一入口：dry-run 只读试跑；正式模式按 恢复 → 准备 → 执行 三阶段依次运行。

    - 恢复阶段先执行并落盘遗留的 pending_update（同日或跨日），失败则中止；
    - 准备阶段绝不写 Apple Music，只生成并持久化今天的新计划；
    - 执行阶段只写 Apple Music 并落盘最终 state。
    GitHub Actions 会拆成 --sync-state → --recover → 提交恢复结果 → --prepare →
    提交计划 → --apply → 提交最终 state，确保每个持久化门槛都先于 Apple 写入。
    """
    if config.dry_run:
        return run_dry_pipeline(config, apple, llm, today=today, sleep=sleep, printer=printer)
    run_date = today or current_date(config.app_timezone)
    recover_pending_update(config, apple, today=run_date, sleep=sleep)
    prepare_update(config, apple, llm, today=run_date, sleep=sleep)
    return apply_pending_update(config, apple, today=run_date, sleep=sleep)
