"""Value objects used by the recommendation and write pipeline."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from .constants import (
    ALLOWED_CATEGORIES,
    FEEDBACK_REASON_LABELS,
)
from .text import (
    fingerprint,
)


@dataclass(frozen=True)
class ProfileItem:
    kind: str  # track / albums / playlists / ...
    title: str
    artist: str
    album: str = ""
    genres: tuple[str, ...] = ()
    catalog_id: str = ""


@dataclass
class ListeningProfile:
    recent: list[ProfileItem] = field(default_factory=list)
    heavy: list[ProfileItem] = field(default_factory=list)


@dataclass(frozen=True)
class LibraryTrack:
    library_id: str
    catalog_id: str
    title: str
    artist: str
    album: str = ""


@dataclass(frozen=True)
class CatalogSong:
    catalog_id: str
    title: str
    artist: str
    album: str = ""
    genres: tuple[str, ...] = ()
    release_date: str = ""
    url: str = ""


@dataclass(frozen=True)
class RecommendationCandidate:
    title: str
    artist: str
    reason: str = ""
    category: str = ""


@dataclass(frozen=True)
class Recommendation:
    catalog_id: str
    title: str
    artist: str
    album: str = ""
    reason: str = ""
    category: str = ""
    requested_title: str = ""
    requested_artist: str = ""
    url: str = ""


@dataclass(frozen=True)
class BlacklistEntry:
    catalog_id: str
    title: str
    artist: str
    recommended_date: str


@dataclass
class ExclusionIndex:
    catalog_ids: set[str] = field(default_factory=set)
    fingerprints: set[str] = field(default_factory=set)

    @classmethod
    def from_entries(cls, entries: Iterable[BlacklistEntry]) -> ExclusionIndex:
        index = cls()
        for entry in entries:
            if entry.catalog_id:
                index.catalog_ids.add(str(entry.catalog_id))
            fp = fingerprint(entry.title, entry.artist)
            if fp:
                index.fingerprints.add(fp)
        return index

    @classmethod
    def from_profile_items(cls, items: Iterable[ProfileItem]) -> ExclusionIndex:
        index = cls()
        for item in items:
            if item.kind != "track":
                continue
            if item.catalog_id:
                index.catalog_ids.add(str(item.catalog_id))
            fp = fingerprint(item.title, item.artist)
            if fp:
                index.fingerprints.add(fp)
        return index

    def matches_catalog(self, catalog_id: str, title: str = "", artist: str = "") -> bool:
        if catalog_id and str(catalog_id) in self.catalog_ids:
            return True
        fp = fingerprint(title, artist)
        return bool(fp and fp in self.fingerprints)

    def matches_fingerprint(self, title: str, artist: str) -> bool:
        fp = fingerprint(title, artist)
        return bool(fp and fp in self.fingerprints)


@dataclass(frozen=True)
class FeedbackEntry:
    catalog_id: str
    title: str
    artist: str
    signal: str  # "like" / "dislike"
    reasons: tuple[str, ...] = ()
    updated_at: str = ""

    def reason_labels(self) -> str:
        return "、".join(FEEDBACK_REASON_LABELS.get(r, r) for r in self.reasons)


@dataclass(frozen=True)
class RecentLibraryAdd:
    catalog_id: str
    title: str
    artist: str
    kind: str = "song"  # "song" / "album"
    album: str = ""
    genres: tuple[str, ...] = ()
    first_seen: str = ""
    last_seen: str = ""
    library_id: str = ""


@dataclass
class RemovalDetection:
    candidates: list[dict[str, str]] = field(default_factory=list)
    disappeared_count: int = 0
    total_last: int = 0
    reset_guard_triggered: bool = False


@dataclass
class FeedbackScanResult:
    updated_entries: list[FeedbackEntry] = field(default_factory=list)
    removed_from_today: list[dict[str, str]] = field(default_factory=list)
    newly_permanent: list[str] = field(default_factory=list)
    scanned_ids: int = 0
    manual_reset_detected: bool = False
    disappeared_count: int = 0
    last_today_count: int = 0
    degraded: list[str] = field(default_factory=list)
    lifted_permanent: list[str] = field(default_factory=list)

    @property
    def likes(self) -> list[FeedbackEntry]:
        return [entry for entry in self.updated_entries if entry.signal == "like"]

    @property
    def dislikes(self) -> list[FeedbackEntry]:
        return [entry for entry in self.updated_entries if entry.signal == "dislike"]


@dataclass
class RecentLibraryRefresh:
    prompt_items: list[RecentLibraryAdd] = field(default_factory=list)
    removed_absent: list[RecentLibraryAdd] = field(default_factory=list)
    fetch_ok: bool = True
    fetched_count: int = 0
    active_count: int = 0
    degraded: list[str] = field(default_factory=list)


@dataclass
class TasteProfileUpdate:
    triggered: bool = False
    updated: bool = False
    summary: str = ""
    error: str = ""
    batch_size: int = 0
    total_feedback: int = 0
    processed_before: int = 0
    processed_after: int = 0


@dataclass
class SelectionReport:
    picks: list[Recommendation] = field(default_factory=list)
    target_count: int = 0
    quota_counts: dict[str, int] = field(default_factory=dict)
    actual_counts: dict[str, int] = field(default_factory=dict)
    top_up_used: bool = False
    top_up_requested: dict[str, int] = field(default_factory=dict)
    top_up_degraded: str = ""
    fallback_used: bool = False
    fallback_added: dict[str, int] = field(default_factory=dict)
    search_errors: int = 0

    @property
    def actual_ratio(self) -> dict[str, float]:
        total = sum(self.actual_counts.values())
        if total <= 0:
            return {cat: 0.0 for cat in ALLOWED_CATEGORIES}
        return {cat: round(self.actual_counts.get(cat, 0) / total, 4) for cat in ALLOWED_CATEGORIES}


@dataclass
class PlanApplyResult:
    plan_id: str
    plan_date: str
    description: str = ""
    archived: int = 0
    history_deleted: int = 0
    track_count: int = 0
    category_counts: dict[str, int] = field(default_factory=dict)
    apple_verified: bool = True
