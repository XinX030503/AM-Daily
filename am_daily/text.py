"""Text cleanup, normalization, and comparison helpers."""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from typing import Any


def clean_single_line(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def clip_text(text: str, limit: int) -> tuple[str, bool]:
    """裁剪到 limit 个字符以内；发生裁剪时末尾用省略号补足。"""
    clean = clean_single_line(text)
    if len(clean) <= limit:
        return clean, False
    if limit <= 1:
        return clean[:limit], True
    return clean[: limit - 1].rstrip() + "…", True


def _raw_norm(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text or "").casefold()).strip()


def normalize_match_text(text: str) -> str:
    """用于歌名/艺人匹配：NFKC + casefold，去掉空白与标点。"""
    normalized = unicodedata.normalize("NFKC", text or "").casefold()
    return re.sub(r"[\W_]+", "", normalized, flags=re.UNICODE)


def fingerprint(title: str, artist: str) -> str:
    norm_title = normalize_match_text(title)
    norm_artist = normalize_match_text(artist)
    if not norm_title or not norm_artist:
        return ""
    return f"{norm_title}|{norm_artist}"


def artist_keys(artist: str) -> set[str]:
    """艺人归一化键：完整名 + 合作曲的主要艺人，用于「同一歌手最多 1 首」。"""
    norm = normalize_match_text(artist)
    if not norm:
        return set()
    keys = {norm}
    raw = unicodedata.normalize("NFKC", artist or "").casefold()
    primary = re.split(r"\s+(?:feat\.?|featuring|with|and)\s+|\s*[&×,、]\s*", raw, maxsplit=1)[0]
    primary_norm = normalize_match_text(primary)
    if primary_norm:
        keys.add(primary_norm)
    return keys


def _contains_at_ascii_boundary(needle: str, haystack: str) -> bool:
    if not needle or not haystack:
        return False
    start = 0
    while True:
        idx = haystack.find(needle, start)
        if idx < 0:
            return False
        before = haystack[idx - 1] if idx > 0 else ""
        after_idx = idx + len(needle)
        after = haystack[after_idx] if after_idx < len(haystack) else ""
        first_char = needle[0]
        last_char = needle[-1]
        left_ok = not (
            first_char.isascii() and first_char.isalnum() and before.isascii() and before.isalnum()
        )
        right_ok = not (
            last_char.isascii() and last_char.isalnum() and after.isascii() and after.isalnum()
        )
        if left_ok and right_ok:
            return True
        start = idx + 1


def _phrase_contained(a: str, b: str) -> bool:
    raw_a = _raw_norm(a)
    raw_b = _raw_norm(b)
    if not raw_a or not raw_b:
        return False
    return _contains_at_ascii_boundary(raw_a, raw_b) or _contains_at_ascii_boundary(raw_b, raw_a)


def format_playlist_description(today: date, theme: str, intro: str) -> str:
    return f"[{today.isoformat()}] {theme} — {intro}"
