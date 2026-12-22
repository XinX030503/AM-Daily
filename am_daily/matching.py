"""Parse catalog data and validate song and artist matches."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from difflib import SequenceMatcher
from typing import Any

from .constants import (
    EXCLUDED_VERSION_KEYWORDS,
    NON_ORIGINAL_VERSION_KEYWORDS,
    ORIGINAL_VERSION_PENALTY_KEYWORDS,
)
from .models import (
    CatalogSong,
    LibraryTrack,
    ProfileItem,
    RecentLibraryAdd,
)
from .text import (
    _phrase_contained,
    _raw_norm,
    clean_single_line,
    normalize_match_text,
)


def summarize_music_items(items: Iterable[Any]) -> list[ProfileItem]:
    """把 Apple Music 返回的 songs / albums / playlists 统一压成画像条目。"""
    result: list[ProfileItem] = []

    def add_track(item: Mapping[str, Any]) -> None:
        attrs = item.get("attributes") if isinstance(item.get("attributes"), Mapping) else {}
        title = clean_single_line(attrs.get("name"))
        artist = clean_single_line(attrs.get("artistName"))
        if not title or not artist:
            return
        item_type = str(item.get("type") or "")
        catalog_id = ""
        if item_type == "songs" and item.get("id"):
            catalog_id = str(item.get("id"))
        else:
            catalog_id = extract_catalog_id(item)
        genres = tuple(
            str(g) for g in (attrs.get("genreNames") or []) if isinstance(g, str) and g.strip()
        )
        result.append(
            ProfileItem(
                kind="track",
                title=title,
                artist=artist,
                album=clean_single_line(attrs.get("albumName")),
                genres=genres,
                catalog_id=catalog_id,
            )
        )

    for item in items:
        if not isinstance(item, Mapping):
            continue
        item_type = str(item.get("type") or "")
        attrs = item.get("attributes") if isinstance(item.get("attributes"), Mapping) else {}
        relationships = (
            item.get("relationships") if isinstance(item.get("relationships"), Mapping) else {}
        )
        tracks_rel = (
            relationships.get("tracks") if isinstance(relationships.get("tracks"), Mapping) else {}
        )
        nested_tracks = tracks_rel.get("data") if isinstance(tracks_rel.get("data"), list) else []

        if item_type in {"songs", "library-songs"} or ("albumName" in attrs and not nested_tracks):
            add_track(item)
            continue

        # 专辑 / 歌单等集合资源：保留集合名（对 heavy rotation 很有价值），并展开其中附带的曲目
        title = clean_single_line(attrs.get("name"))
        artist = clean_single_line(attrs.get("artistName"))
        if title:
            genres = tuple(
                str(g) for g in (attrs.get("genreNames") or []) if isinstance(g, str) and g.strip()
            )
            result.append(
                ProfileItem(
                    kind=item_type or "collection",
                    title=title,
                    artist=artist,
                    genres=genres,
                )
            )
        for nested in nested_tracks:
            if isinstance(nested, Mapping):
                add_track(nested)

    # 保序去重
    deduped: list[ProfileItem] = []
    seen: set[tuple[str, str, str, str]] = set()
    for item in result:
        key = (
            item.kind,
            normalize_match_text(item.title),
            normalize_match_text(item.artist),
            item.catalog_id,
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped


def extract_catalog_id(item: Mapping[str, Any]) -> str:
    """从 catalog song 或 library song 资源中尽量提取 catalog ID。"""
    attrs = item.get("attributes") if isinstance(item.get("attributes"), Mapping) else {}
    play_params = attrs.get("playParams") if isinstance(attrs.get("playParams"), Mapping) else {}

    for container in (play_params, attrs, item):
        if not isinstance(container, Mapping):
            continue
        for key in ("catalogId", "catalogID", "catalog_id"):
            value = container.get(key)
            if value not in (None, ""):
                return str(value)

    relationships = (
        item.get("relationships") if isinstance(item.get("relationships"), Mapping) else {}
    )
    catalog_rel = (
        relationships.get("catalog") if isinstance(relationships.get("catalog"), Mapping) else {}
    )
    catalog_data = catalog_rel.get("data") if isinstance(catalog_rel.get("data"), list) else []
    if catalog_data and isinstance(catalog_data[0], Mapping) and catalog_data[0].get("id"):
        return str(catalog_data[0]["id"])

    play_id = play_params.get("id")
    if play_id not in (None, "") and not str(play_id).startswith("i."):
        return str(play_id)

    item_id = str(item.get("id") or "")
    if item.get("type") == "songs" and item_id and not item_id.startswith("i."):
        return item_id
    return ""


def parse_library_track(item: Mapping[str, Any]) -> LibraryTrack | None:
    attrs = item.get("attributes") if isinstance(item.get("attributes"), Mapping) else {}
    library_id = str(item.get("id") or "").strip()
    catalog_id = extract_catalog_id(item)
    title = clean_single_line(attrs.get("name"))
    artist = clean_single_line(attrs.get("artistName"))
    album = clean_single_line(attrs.get("albumName"))
    if not library_id and not catalog_id:
        return None
    return LibraryTrack(
        library_id=library_id,
        catalog_id=catalog_id,
        title=title,
        artist=artist,
        album=album,
    )


def parse_catalog_song(item: Mapping[str, Any]) -> CatalogSong | None:
    attrs = item.get("attributes") if isinstance(item.get("attributes"), Mapping) else {}
    play_params = attrs.get("playParams") if isinstance(attrs.get("playParams"), Mapping) else {}
    catalog_id = str(
        item.get("id") or play_params.get("id") or attrs.get("catalogId") or ""
    ).strip()
    title = clean_single_line(attrs.get("name"))
    artist = clean_single_line(attrs.get("artistName"))
    if not catalog_id or not title or not artist:
        return None
    genres = tuple(
        str(g) for g in (attrs.get("genreNames") or []) if isinstance(g, str) and g.strip()
    )
    return CatalogSong(
        catalog_id=catalog_id,
        title=title,
        artist=artist,
        album=clean_single_line(attrs.get("albumName")),
        genres=genres,
        release_date=clean_single_line(attrs.get("releaseDate")),
        url=clean_single_line(attrs.get("url")),
    )


def parse_recently_added(items: Iterable[Any]) -> list[RecentLibraryAdd]:
    """解析 /v1/me/library/recently-added 的 library-songs / library-albums（忽略歌单等其它类型）。"""
    parsed: list[RecentLibraryAdd] = []
    seen: set[tuple[str, ...]] = set()
    for item in items:
        if not isinstance(item, Mapping):
            continue
        item_type = str(item.get("type") or "")
        if item_type in {"library-songs", "songs"}:
            kind = "song"
        elif item_type in {"library-albums", "albums"}:
            kind = "album"
        else:
            continue
        attrs = item.get("attributes") if isinstance(item.get("attributes"), Mapping) else {}
        title = clean_single_line(attrs.get("name"))
        artist = clean_single_line(attrs.get("artistName"))
        if not title:
            continue
        catalog_id = extract_catalog_id(item)
        library_id = str(item.get("id") or "").strip()
        album = clean_single_line(attrs.get("albumName")) if kind == "song" else title
        genres = tuple(
            str(g) for g in (attrs.get("genreNames") or []) if isinstance(g, str) and g.strip()
        )
        if catalog_id:
            dedupe_key: tuple[str, ...] = (kind, "catalog", catalog_id)
        elif library_id:
            dedupe_key = (kind, "library", library_id)
        else:
            dedupe_key = (
                kind,
                "title",
                normalize_match_text(title),
                normalize_match_text(artist),
            )
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        parsed.append(
            RecentLibraryAdd(
                catalog_id=catalog_id,
                title=title,
                artist=artist,
                kind=kind,
                album=album,
                genres=genres,
                library_id=library_id,
            )
        )
    return parsed


def _keyword_in_text(text_norm: str, keyword: str) -> bool:
    kw = unicodedata.normalize("NFKC", keyword).casefold()
    if not kw:
        return False
    if kw.isascii():
        pattern = r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])"
        return re.search(pattern, text_norm) is not None
    return kw in text_norm


def is_excluded_version(title: str, album: str = "", *, allow_instrumental: bool = False) -> bool:
    """卡拉 OK / 伴奏 / 翻唱 / TV Size / 音乐盒等非原版条目过滤。"""
    text = _raw_norm(f"{title} {album}")
    keywords = NON_ORIGINAL_VERSION_KEYWORDS if allow_instrumental else EXCLUDED_VERSION_KEYWORDS
    return any(_keyword_in_text(text, keyword) for keyword in keywords)


def _version_penalty(title: str, album: str) -> int:
    text = _raw_norm(f"{title} {album}")
    return sum(
        1 for keyword in ORIGINAL_VERSION_PENALTY_KEYWORDS if _keyword_in_text(text, keyword)
    )


def score_artist_match(requested: str, candidate: str) -> int:
    q = normalize_match_text(requested)
    c = normalize_match_text(candidate)
    if not q or not c:
        return 0
    if q == c:
        return 100
    if _phrase_contained(requested, candidate):
        return 88
    ratio = SequenceMatcher(None, q, c).ratio()
    return round(ratio * 80)


def score_title_match(requested: str, candidate: str) -> int:
    q = normalize_match_text(requested)
    c = normalize_match_text(candidate)
    if not q or not c:
        return 0
    if q == c:
        return 100
    if _phrase_contained(requested, candidate):
        return 82
    ratio = SequenceMatcher(None, q, c).ratio()
    return round(ratio * 70)


ARTIST_MATCH_THRESHOLD = 72


TITLE_MATCH_THRESHOLD = 60


def resolve_catalog_song(
    songs: Sequence[CatalogSong],
    requested_title: str,
    requested_artist: str,
    *,
    allow_instrumental: bool = False,
) -> tuple[CatalogSong | None, str]:
    """从日区搜索结果中选出艺人匹配度最高、优先原版且非伴奏/翻唱的条目。"""
    ranked: list[tuple[tuple[int, int, int, int], CatalogSong]] = []
    skipped_non_original = 0
    for idx, song in enumerate(songs):
        if is_excluded_version(song.title, song.album, allow_instrumental=allow_instrumental):
            skipped_non_original += 1
            continue
        artist_score = score_artist_match(requested_artist, song.artist)
        title_score = score_title_match(requested_title, song.title)
        if artist_score < ARTIST_MATCH_THRESHOLD or title_score < TITLE_MATCH_THRESHOLD:
            continue
        penalty = _version_penalty(song.title, song.album)
        # 艺人匹配度优先；其次歌名匹配度；再优先非 Live/Remix 等原版；最后保留 Apple 原始排序
        ranked.append(((artist_score, title_score, -penalty, -idx), song))

    if not ranked:
        if skipped_non_original and skipped_non_original == len(songs):
            return None, "搜索结果均为伴奏/翻唱/卡拉OK等非原版条目"
        return None, "搜索结果中没有艺人名与歌名同时匹配的原版曲目"
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return ranked[0][1], ""


def has_eligible_title_match(
    songs: Sequence[CatalogSong],
    requested_title: str,
    *,
    allow_instrumental: bool = False,
) -> bool:
    """是否存在歌名匹配且非伴奏/翻唱的结果（用于判断是否值得做艺人别名回退）。"""
    for song in songs:
        if is_excluded_version(song.title, song.album, allow_instrumental=allow_instrumental):
            continue
        if score_title_match(requested_title, song.title) >= TITLE_MATCH_THRESHOLD:
            return True
    return False
