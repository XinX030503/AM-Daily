"""Shared runtime defaults and repository paths."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TypeVar

BASE_DIR = Path(__file__).resolve().parents[1]


ENV_FILE = BASE_DIR / ".env"


STATE_FILE = BASE_DIR / "state.json"


DEFAULT_LLM_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


DEFAULT_LLM_MODEL = "gemini-4-helium"


DEFAULT_LLM_TEMPERATURE = 0.85


DEFAULT_DAILY_TRACK_COUNT = 20


DEFAULT_HISTORY_RETENTION_DAYS = 7


DEFAULT_DEDUPE_DAYS = 30


DEFAULT_APP_TIMEZONE = "Asia/Tokyo"


CANDIDATE_BUFFER = 10


SEARCH_INTERVAL_SECONDS = 0.25


LLM_MAX_RETRIES = 3


LLM_FAILOVER_MAX_RETRIES = 1


LLM_MAX_RETRY_AFTER = 30.0


MAX_PROMPT_HISTORY_ITEMS = 60


MAX_PROMPT_BLACKLIST_ITEMS = 200


# 正负反馈闭环 / 资料库新增 / 动态品味画像
FEEDBACK_LOOKBACK_DAYS = 7


FEEDBACK_RECENT_DAYS = 14


FEEDBACK_LOG_RETENTION_DAYS = 90


RECENT_LIBRARY_TTL_DAYS = 30


FEEDBACK_API_BATCH_SIZE = 25


TASTE_PROFILE_FIRST_THRESHOLD = 5


TASTE_PROFILE_DELTA_THRESHOLD = 15


TASTE_PROFILE_MAX_LEN = 200


MAX_PROMPT_FEEDBACK_ITEMS = 80


MAX_PROMPT_PERMANENT_ITEMS = 100


MAX_PROMPT_LIBRARY_ADDS = 40


MAX_FEEDBACK_BATCH_PER_PROFILE_UPDATE = 80


PLAN_APPEND_MAX_ROUNDS = 3


PLAN_REMOVE_MAX_ROUNDS = 3


# 结果不确定的追加超过该时长后仍读不到，即可认定当时未写入并补发（每日定时间隔约 24 小时）
AMBIGUOUS_RESEND_AFTER_HOURS = 12


# 单首搜索出错只跳过该候选；连续出错达到该次数说明接口整体不可用，直接中止
MAX_CONSECUTIVE_SEARCH_ERRORS = 3


TOP_UP_BUFFER_PER_CATEGORY = 3


# 追加后只读回读确认的退避间隔（秒）：首次 GET 立即执行，随后依次等待这些间隔再 GET，总窗口 15 秒
APPEND_CONFIRM_DELAYS = (1.0, 2.0, 4.0, 8.0)


THEME_MAX_LEN = 15


INTRO_MAX_LEN = 60


REASON_MAX_LEN = 40


ALLOWED_CATEGORIES = ("preference", "adjacent", "wild")


CATEGORY_LABELS = {
    "preference": "贴合偏好",
    "adjacent": "关联破圈",
    "wild": "大胆破圈",
    "": "推荐",
}


FEEDBACK_REASON_LABELS = {
    "disliked": "减少推荐",
    "favorited": "星标收藏",
    "added_to_library": "转正入库",
    "removed_from_today": "从今日歌单滑删",
}


RECENT_LIBRARY_KIND_LABELS = {"song": "单曲", "album": "专辑"}


# Apple 前端 JS 里的 ES256 JWT：既可能是 eyJhbGciOiJFUzI1Ni...（alg 在前的紧凑头），
# 也可能是 eyJ0eXAiOiJKV1QiLCJhbGciOiJFUzI1Ni...（typ 在前的真实线上格式）。
# 因此先按通用 JWT 形态提取，再解码 header 校验 alg == ES256 并用曲库接口探测可用性。
THINK_BLOCK_RE = re.compile(r"<think\b[^>]*>.*?</think\s*>", re.IGNORECASE | re.DOTALL)


FENCED_BLOCK_RE = re.compile(r"```[ \t]*(?:json)?[ \t]*\r?\n?(.*?)```", re.IGNORECASE | re.DOTALL)


CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


# 歌名/专辑名命中即跳过的非原版关键词（ASCII 关键词按词边界匹配，避免误伤 Undercover 等）
INSTRUMENTAL_VERSION_KEYWORDS = (
    "Off Vocal",
    "Instrumental",
    "インストゥルメンタル",
    "オフボーカル",
    "Inst Version",
    "Inst.",
)


NON_ORIGINAL_VERSION_KEYWORDS = (
    "カラオケ",
    "Karaoke",
    "オルゴール",
    "Music Box",
    "TV Size",
    "Cover",
    "弾いてみた",
    "カバー",
)


EXCLUDED_VERSION_KEYWORDS = (
    "カラオケ",
    "Karaoke",
    "Off Vocal",
    "Instrumental",
    "オルゴール",
    "Music Box",
    "TV Size",
    "Cover",
    "弾いてみた",
    "カバー",
    "インストゥルメンタル",
    "オフボーカル",
    "Inst Version",
    "Inst.",
)


ORIGINAL_VERSION_PENALTY_KEYWORDS = (
    "remix",
    "live",
    "acoustic",
    "edit",
    "ver",
    "version",
    "mix",
    "medley",
    "mashup",
    "piano",
    "sped up",
    "slowed",
    "reverb",
    "ライブ",
    "リミックス",
    "アコースティック",
    "ピアノ",
    "メドレー",
)


STOREFRONT_LABELS = {
    "jp": "日本区（jp）",
    "us": "美国区（us）",
    "cn": "中国大陆区（cn）",
    "hk": "中国香港区（hk）",
    "tw": "中国台湾区（tw）",
    "sg": "新加坡区（sg）",
    "kr": "韩国区（kr）",
    "gb": "英国区（gb）",
}


_FALLBACK_TZ_OFFSETS = {
    "Asia/Tokyo": 9,
    "Asia/Shanghai": 8,
    "Asia/Hong_Kong": 8,
    "Asia/Taipei": 8,
    "Asia/Seoul": 9,
    "UTC": 0,
    "Etc/UTC": 0,
}


T = TypeVar("T")
