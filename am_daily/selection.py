"""Catalog validation, deduplication, and selection quotas."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Sequence

from .apple import (
    AppleAdapter,
)
from .constants import (
    ALLOWED_CATEGORIES,
    CATEGORY_LABELS,
    MAX_CONSECUTIVE_SEARCH_ERRORS,
    SEARCH_INTERVAL_SECONDS,
    TOP_UP_BUFFER_PER_CATEGORY,
    T,
)
from .errors import (
    AppleAuthExpiredError,
    AppleMusicError,
    DailyDJError,
)
from .matching import (
    has_eligible_title_match,
    resolve_catalog_song,
)
from .models import (
    ExclusionIndex,
    Recommendation,
    RecommendationCandidate,
    SelectionReport,
)
from .prompts import (
    allocate_categories,
)
from .security import (
    logger,
    redact,
)
from .text import (
    _raw_norm,
    artist_keys,
    fingerprint,
    normalize_match_text,
)


class _TrackSelector:
    """有状态的单曲校验器：曲库搜索/防幻觉/防重/黑名单/同艺人限制全部复用。"""

    def __init__(
        self,
        *,
        apple: AppleAdapter,
        blacklist: ExclusionIndex,
        recent: ExclusionIndex,
        sleep: Callable[[float], None],
        allow_instrumental: bool,
        permanent: ExclusionIndex | None = None,
        library_added_ids: Iterable[str] | None = None,
        cooldown_artists: Iterable[str] = (),
    ) -> None:
        self.apple = apple
        self.blacklist = blacklist
        self.recent = recent
        self.permanent = permanent or ExclusionIndex()
        self.recent_library_ids = {str(cid) for cid in (library_added_ids or ()) if cid}
        self.sleep = sleep
        self.allow_instrumental = allow_instrumental
        self.seen_artists: set[str] = set()
        self.cooldown_artists = set(cooldown_artists)
        self._artist_aliases: dict[str, list[str]] = {}
        self.seen_request_fps: set[str] = set()
        self.selected_song_fps: set[str] = set()
        self.search_calls = 0
        self.skipped = {
            "recent": 0,
            "blacklist": 0,
            "permanent": 0,
            "library": 0,
            "artist": 0,
            "catalog": 0,
            "error": 0,
        }
        self._consecutive_search_errors = 0

    def _catalog_call(self, func: Callable[[], T]) -> T:
        """所有 catalog 搜索（含艺人别名查询）共用 0.25s 温和限速。"""
        if self.search_calls > 0:
            self.sleep(SEARCH_INTERVAL_SECONDS)
        self.search_calls += 1
        return func()

    def try_candidate(self, candidate: RecommendationCandidate, idx: int) -> Recommendation | None:
        """校验单个候选；个别搜索出错只跳过该首，授权失效或接口持续出错才中止。"""
        calls_before = self.search_calls
        try:
            result = self._validate_candidate(candidate, idx)
        except AppleAuthExpiredError:
            raise
        except AppleMusicError as exc:
            self.skipped["error"] += 1
            self._consecutive_search_errors += 1
            if self._consecutive_search_errors >= MAX_CONSECUTIVE_SEARCH_ERRORS:
                raise
            # 出错不代表候选无效，允许补选时再次尝试同一首
            self.seen_request_fps.discard(fingerprint(candidate.title, candidate.artist))
            logger.warning(
                "跳过（曲库搜索出错）候选 #%s：%s — %s：%s",
                idx,
                candidate.title,
                candidate.artist,
                redact(str(exc)),
            )
            return None
        if self.search_calls > calls_before:
            self._consecutive_search_errors = 0
        return result

    def _validate_candidate(
        self, candidate: RecommendationCandidate, idx: int
    ) -> Recommendation | None:
        req_fp = fingerprint(candidate.title, candidate.artist)
        if req_fp and req_fp in self.seen_request_fps:
            logger.info("跳过重复候选 #%s：%s — %s", idx, candidate.title, candidate.artist)
            return None
        if req_fp:
            self.seen_request_fps.add(req_fp)

        if req_fp and self.recent.matches_fingerprint(candidate.title, candidate.artist):
            self.skipped["recent"] += 1
            logger.info(
                "跳过（最近播放）候选 #%s：%s — %s",
                idx,
                candidate.title,
                candidate.artist,
            )
            return None
        if req_fp and self.permanent.matches_fingerprint(candidate.title, candidate.artist):
            self.skipped["permanent"] += 1
            logger.info(
                "跳过（永久黑名单）候选 #%s：%s — %s",
                idx,
                candidate.title,
                candidate.artist,
            )
            return None
        if req_fp and self.blacklist.matches_fingerprint(candidate.title, candidate.artist):
            self.skipped["blacklist"] += 1
            logger.info(
                "跳过（黑名单）候选 #%s：%s — %s",
                idx,
                candidate.title,
                candidate.artist,
            )
            return None
        req_artist_keys = artist_keys(candidate.artist)
        if req_artist_keys & self.cooldown_artists:
            self.skipped["artist"] += 1
            logger.info(
                "跳过（艺人冷却期）候选 #%s：%s — %s", idx, candidate.title, candidate.artist
            )
            return None
        if req_artist_keys & self.seen_artists:
            self.skipped["artist"] += 1
            logger.info(
                "跳过（同一艺人已入选）候选 #%s：%s — %s",
                idx,
                candidate.title,
                candidate.artist,
            )
            return None

        results = self._catalog_call(lambda c=candidate: self.apple.search_song(c.title, c.artist))
        song, reject_reason = resolve_catalog_song(
            results,
            candidate.title,
            candidate.artist,
            allow_instrumental=self.allow_instrumental,
        )
        alias_used = ""
        if song is None and has_eligible_title_match(
            results, candidate.title, allow_instrumental=self.allow_instrumental
        ):
            # 日区曲库常把欧美/老牌艺人登记为片假名或英文别名（Soundgarden → サウンドガーデン、
            # James Blake → ジェイムス・ブレイク、NUMBER GIRL → ナンバーガール）。歌名已匹配时，
            # 用艺人搜索取最匹配的日区官方名再做一次严格匹配，既不漏选也不放宽到翻唱/他人曲目。
            query_key = normalize_match_text(candidate.artist) or _raw_norm(candidate.artist)
            if query_key not in self._artist_aliases:
                self._artist_aliases[query_key] = self._catalog_call(
                    lambda: self.apple.search_artists(candidate.artist, limit=1)
                )
            official_aliases = self._artist_aliases[query_key]
            if official_aliases:
                official_name = official_aliases[0]
                if normalize_match_text(official_name) != normalize_match_text(candidate.artist):
                    alias_song, _ = resolve_catalog_song(
                        results,
                        candidate.title,
                        official_name,
                        allow_instrumental=self.allow_instrumental,
                    )
                    if alias_song is not None:
                        song = alias_song
                        alias_used = official_name
        if song is None:
            self.skipped["catalog"] += 1
            logger.info(
                "跳过（曲库校验未通过：%s）候选 #%s：%s — %s",
                reject_reason,
                idx,
                candidate.title,
                candidate.artist,
            )
            return None
        if alias_used:
            storefront_label = (
                "日区" if self.apple.storefront == "jp" else f"{self.apple.storefront} 区"
            )
            logger.info(
                "艺人名按%s曲库官方别名匹配：「%s」→「%s」",
                storefront_label,
                candidate.artist,
                alias_used,
            )

        if self.recent.matches_catalog(song.catalog_id, song.title, song.artist):
            self.skipped["recent"] += 1
            logger.info(
                "跳过（曲库命中最近播放）：%s — %s（catalog_id=%s）",
                song.title,
                song.artist,
                song.catalog_id,
            )
            return None
        if self.permanent.matches_catalog(song.catalog_id, song.title, song.artist):
            self.skipped["permanent"] += 1
            logger.info(
                "跳过（曲库命中永久黑名单）：%s — %s（catalog_id=%s）",
                song.title,
                song.artist,
                song.catalog_id,
            )
            return None
        if self.blacklist.matches_catalog(song.catalog_id, song.title, song.artist):
            self.skipped["blacklist"] += 1
            logger.info(
                "跳过（曲库命中黑名单）：%s — %s（catalog_id=%s）",
                song.title,
                song.artist,
                song.catalog_id,
            )
            return None
        if song.catalog_id in self.recent_library_ids:
            self.skipped["library"] += 1
            logger.info(
                "跳过（资料库近期已添加）：%s — %s（catalog_id=%s）",
                song.title,
                song.artist,
                song.catalog_id,
            )
            return None
        song_artist_keys = artist_keys(song.artist)
        if song_artist_keys & self.cooldown_artists:
            self.skipped["artist"] += 1
            logger.info("跳过（曲库艺人仍在冷却期）：%s — %s", song.title, song.artist)
            return None
        if song_artist_keys & self.seen_artists:
            self.skipped["artist"] += 1
            logger.info("跳过（曲库艺人重复）：%s — %s", song.title, song.artist)
            return None
        song_fp = fingerprint(song.title, song.artist)
        if song_fp and song_fp in self.selected_song_fps:
            logger.info("跳过（曲库结果与已入选曲目重复）：%s — %s", song.title, song.artist)
            return None

        recommendation = Recommendation(
            catalog_id=song.catalog_id,
            title=song.title,
            artist=song.artist,
            album=song.album,
            reason=candidate.reason,
            category=candidate.category,
            requested_title=candidate.title,
            requested_artist=candidate.artist,
            url=song.url,
        )
        self.seen_artists.update(req_artist_keys)
        self.seen_artists.update(song_artist_keys)
        if song_fp:
            self.selected_song_fps.add(song_fp)
        logger.info(
            "曲库校验通过 %s — %s（%s，catalog_id=%s）",
            song.title,
            song.artist,
            CATEGORY_LABELS.get(candidate.category, "推荐"),
            song.catalog_id,
        )
        return recommendation


def _pick_category(category: str) -> str:
    return category if category in ALLOWED_CATEGORIES else "preference"


def select_valid_tracks_report(
    candidates: Sequence[RecommendationCandidate],
    *,
    apple: AppleAdapter,
    daily_track_count: int,
    blacklist: ExclusionIndex,
    recent: ExclusionIndex,
    sleep: Callable[[float], None] = time.sleep,
    allow_instrumental: bool = False,
    permanent: ExclusionIndex | None = None,
    library_added_ids: Iterable[str] | None = None,
    cooldown_artists: Iterable[str] = (),
    top_up: Callable[
        [dict[str, int], Sequence[Recommendation], int],
        Sequence[RecommendationCandidate],
    ]
    | None = None,
) -> SelectionReport:
    """按 allocate_categories 的配额选出最终曲目。

    1. 先按 60/30/10 配额处理对应分类候选；
    2. 任一档不足时最多调用一次 top_up 补候选（每档缺口 + 3 缓冲）；
    3. 仍不足时用其他档剩余候选补齐，并记录实际分类比例；
    4. 所有候选（含补选/补齐）都走同一个 _TrackSelector，不绕过任何校验与限制。
    """
    if len(candidates) < daily_track_count and top_up is None:
        raise DailyDJError(
            f"大模型仅返回 {len(candidates)} 首候选，少于目标 {daily_track_count} 首；已中止，未修改任何歌单"
        )
    quotas = allocate_categories(daily_track_count)
    selector = _TrackSelector(
        apple=apple,
        blacklist=blacklist,
        recent=recent,
        sleep=sleep,
        allow_instrumental=allow_instrumental,
        permanent=permanent,
        library_added_ids=library_added_ids,
        cooldown_artists=cooldown_artists,
    )
    selected_by_cat: dict[str, list[Recommendation]] = {cat: [] for cat in ALLOWED_CATEGORIES}
    # 每条候选对应 entries 的一个位置；attempted 记录已经交给 selector 校验过的位置
    entries: list[tuple[int, RecommendationCandidate, str]] = []
    for idx, candidate in enumerate(candidates, start=1):
        entries.append((idx, candidate, _pick_category(candidate.category)))
    attempted: set[int] = set()
    by_cat_positions: dict[str, list[int]] = {cat: [] for cat in ALLOWED_CATEGORIES}
    for pos, (_, _, cat) in enumerate(entries):
        by_cat_positions[cat].append(pos)

    def try_position(pos: int) -> Recommendation | None:
        idx, candidate, cat = entries[pos]
        attempted.add(pos)
        rec = selector.try_candidate(candidate, idx)
        if rec is not None:
            selected_by_cat[cat].append(rec)
        return rec

    # 1) 配额主选：各分类只取到自己的配额为止，不再按 LLM 输出顺序先到先得
    for cat in ALLOWED_CATEGORIES:
        for pos in by_cat_positions[cat]:
            if len(selected_by_cat[cat]) >= quotas[cat]:
                break
            try_position(pos)

    report = SelectionReport(
        target_count=daily_track_count,
        quota_counts=dict(quotas),
    )
    deficits = {cat: max(0, quotas[cat] - len(selected_by_cat[cat])) for cat in ALLOWED_CATEGORIES}

    # 2) 某档不足：最多补候选一次
    if any(deficits.values()) and top_up is not None:
        requested = {
            cat: deficits[cat] + TOP_UP_BUFFER_PER_CATEGORY
            for cat in ALLOWED_CATEGORIES
            if deficits[cat] > 0
        }
        report.top_up_used = True
        report.top_up_requested = dict(requested)
        selected_so_far = [rec for cat in ALLOWED_CATEGORIES for rec in selected_by_cat[cat]]
        try:
            extra_candidates = list(
                top_up(dict(deficits), selected_so_far, sum(requested.values()))
            )
        except Exception as exc:  # noqa: BLE001 - 补选失败时降级为用其他档补齐
            extra_candidates = []
            report.top_up_degraded = f"补选候选失败（{type(exc).__name__}）"
            logger.warning(
                "补选候选调用失败（%s），将尝试用现有候选中其他档补齐：%s",
                type(exc).__name__,
                redact(str(exc)),
            )
        base_idx = len(entries)
        extra_by_cat: dict[str, list[int]] = {cat: [] for cat in ALLOWED_CATEGORIES}
        for offset, candidate in enumerate(extra_candidates):
            cat = _pick_category(candidate.category)
            pos = len(entries)
            entries.append((base_idx + offset + 1, candidate, cat))
            extra_by_cat[cat].append(pos)
        for cat in ALLOWED_CATEGORIES:
            if deficits[cat] <= 0:
                continue
            for pos in extra_by_cat[cat]:
                if len(selected_by_cat[cat]) >= quotas[cat]:
                    break
                try_position(pos)

    # 3) 仍不足：用其他档尚未校验过的候选补齐到总数，记录实际比例
    total_selected = sum(len(v) for v in selected_by_cat.values())
    if total_selected < daily_track_count:
        report.fallback_used = True
        logger.warning(
            "按 60/30/10 配额选歌后仍缺 %s 首（配额 %s，当前 %s），将用其他档候选补齐",
            daily_track_count - total_selected,
            quotas,
            {cat: len(v) for cat, v in selected_by_cat.items()},
        )
        for pos, (_, _, cat) in enumerate(entries):
            if sum(len(v) for v in selected_by_cat.values()) >= daily_track_count:
                break
            if pos in attempted:
                continue
            before = len(selected_by_cat[cat])
            rec = try_position(pos)
            if rec is not None and before >= quotas[cat]:
                report.fallback_added[cat] = report.fallback_added.get(cat, 0) + 1

    picks = [rec for cat in ALLOWED_CATEGORIES for rec in selected_by_cat[cat]]
    actual_counts = {cat: len(selected_by_cat[cat]) for cat in ALLOWED_CATEGORIES}
    report.picks = picks
    report.actual_counts = actual_counts
    report.search_errors = selector.skipped["error"]
    logger.info(
        "曲库校验共搜索 %s 次，通过 %s 首；跳过：最近播放 %s、黑名单 %s、永久黑名单 %s、"
        "资料库近期已添加 %s、同艺人 %s、曲库不匹配 %s、搜索出错 %s",
        selector.search_calls,
        len(picks),
        selector.skipped["recent"],
        selector.skipped["blacklist"],
        selector.skipped["permanent"],
        selector.skipped["library"],
        selector.skipped["artist"],
        selector.skipped["catalog"],
        selector.skipped["error"],
    )
    ratio_text = "、".join(
        f"{cat} {actual_counts[cat]}/{len(picks) or daily_track_count}"
        f"（{actual_counts[cat] / max(1, len(picks)) * 100:.1f}%）"
        for cat in ALLOWED_CATEGORIES
    )
    logger.info(
        "最终选歌分类：%s（配额 %s；补选 %s；其他档补齐 %s）",
        ratio_text,
        quotas,
        "已使用" if report.top_up_used else "未使用",
        report.fallback_added or "无",
    )
    if len(picks) < daily_track_count:
        raise DailyDJError(
            f"曲库校验后仅得到 {len(picks)} 首有效新歌，少于目标 {daily_track_count} 首；"
            "已中止，未修改任何歌单"
        )
    return report


def select_valid_tracks(
    candidates: Sequence[RecommendationCandidate],
    *,
    apple: AppleAdapter,
    daily_track_count: int,
    blacklist: ExclusionIndex,
    recent: ExclusionIndex,
    sleep: Callable[[float], None] = time.sleep,
    allow_instrumental: bool = False,
    permanent: ExclusionIndex | None = None,
    library_added_ids: Iterable[str] | None = None,
    top_up: Callable[
        [dict[str, int], Sequence[Recommendation], int],
        Sequence[RecommendationCandidate],
    ]
    | None = None,
) -> list[Recommendation]:
    report = select_valid_tracks_report(
        candidates,
        apple=apple,
        daily_track_count=daily_track_count,
        blacklist=blacklist,
        recent=recent,
        sleep=sleep,
        allow_instrumental=allow_instrumental,
        permanent=permanent,
        library_added_ids=library_added_ids,
        top_up=top_up,
    )
    return report.picks
