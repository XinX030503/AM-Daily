"""Environment-based configuration and input validation."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from .constants import (
    _FALLBACK_TZ_OFFSETS,
    DEFAULT_APP_TIMEZONE,
    DEFAULT_DAILY_TRACK_COUNT,
    DEFAULT_DEDUPE_DAYS,
    DEFAULT_HISTORY_RETENTION_DAYS,
    DEFAULT_LLM_BASE_URL,
    DEFAULT_LLM_MODEL,
    DEFAULT_LLM_TEMPERATURE,
    STATE_FILE,
)
from .errors import (
    ConfigError,
)
from .security import (
    register_secret,
)


@dataclass(frozen=True)
class LLMEndpoint:
    base_url: str
    api_key: str = field(repr=False)
    model: str
    temperature: float | None


@dataclass(frozen=True)
class Config:
    apple_storefront: str
    today_playlist_id: str
    history_playlist_id: str
    llm_base_url: str
    llm_api_key: str = field(repr=False)
    llm_model: str
    daily_track_count: int = DEFAULT_DAILY_TRACK_COUNT
    history_retention_days: int = DEFAULT_HISTORY_RETENTION_DAYS
    dedupe_days: int = DEFAULT_DEDUPE_DAYS
    llm_temperature: float | None = DEFAULT_LLM_TEMPERATURE
    app_timezone: str = DEFAULT_APP_TIMEZONE
    allow_instrumental: bool = False
    dry_run: bool = False
    force: bool = False
    state_path: Path = STATE_FILE
    listener_preferences: str = ""
    artist_cooldown_days: int = 0
    llm_fallback: LLMEndpoint | None = None
    archive_history: bool = False


def _env_value(env: Mapping[str, str], name: str, default: str = "") -> str:
    value = env.get(name)
    if value is None:
        return default
    stripped = value.strip()
    return stripped if stripped else default


def _env_int(env: Mapping[str, str], name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = _env_value(env, name, str(default))
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"环境变量 {name} 必须是整数，当前值不是合法整数") from None
    if not minimum <= value <= maximum:
        raise ConfigError(f"环境变量 {name} 需在 {minimum}~{maximum} 之间，当前为 {value}")
    return value


def _env_bool(env: Mapping[str, str], name: str, default: bool = False) -> bool:
    raw = _env_value(env, name, "true" if default else "false").lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"环境变量 {name} 必须是 true/false")


def _parse_temperature(
    env: Mapping[str, str],
    name: str = "LLM_TEMPERATURE",
    default: float | None = DEFAULT_LLM_TEMPERATURE,
) -> float | None:
    """未设置时使用给定默认值。空字符串或 none 表示不传 temperature。"""
    if name not in env:
        return default
    raw = env.get(name)
    stripped = "" if raw is None else str(raw).strip()
    if stripped == "" or stripped.lower() == "none":
        return None
    try:
        value = float(stripped)
    except ValueError:
        raise ConfigError(f"环境变量 {name} 必须是数字、none 或留空") from None
    if not math.isfinite(value) or not 0.0 <= value <= 2.0:
        raise ConfigError(f"环境变量 {name} 需在 0~2 之间，设为 none 可关闭该参数")
    return value


def _load_llm_fallback(env: Mapping[str, str]) -> LLMEndpoint | None:
    names = ("LLM_FALLBACK_BASE_URL", "LLM_FALLBACK_API_KEY", "LLM_FALLBACK_MODEL")
    values = {name: _env_value(env, name) for name in names}
    if not any(values.values()) and not _env_value(env, "LLM_FALLBACK_TEMPERATURE"):
        return None
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise ConfigError("备用大模型配置不完整，缺少：" + "、".join(missing))
    base_url = values[names[0]].rstrip("/")
    try:
        parsed = urlparse(base_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError
        _ = parsed.port
    except ValueError:
        raise ConfigError(
            "LLM_FALLBACK_BASE_URL 必须是有效的 HTTP(S) 地址，且不包含凭据、查询参数或片段"
        ) from None
    return LLMEndpoint(
        base_url=base_url,
        api_key=values[names[1]],
        model=values[names[2]],
        temperature=_parse_temperature(env, "LLM_FALLBACK_TEMPERATURE", None),
    )


def load_config(env: Mapping[str, str], *, dry_run: bool = False, force: bool = False) -> Config:
    required = {
        "LLM_API_KEY": _env_value(env, "LLM_API_KEY"),
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        raise ConfigError(
            "缺少必填环境变量："
            + "、".join(missing)
            + "（本地请写入 .env，云端请配置 GitHub Secrets）"
        )

    storefront = _env_value(env, "APPLE_STOREFRONT", "jp").lower()
    if not re.fullmatch(r"[a-z]{2}", storefront):
        raise ConfigError("环境变量 APPLE_STOREFRONT 应为两位区服代码，例如 jp / us")

    today_playlist_id = _env_value(env, "TODAY_PLAYLIST_ID")
    history_playlist_id = _env_value(env, "HISTORY_PLAYLIST_ID")
    if not dry_run:
        missing_playlists = [
            name
            for name, value in (
                ("TODAY_PLAYLIST_ID", today_playlist_id),
                ("HISTORY_PLAYLIST_ID", history_playlist_id),
            )
            if not value
        ]
        if missing_playlists:
            raise ConfigError(
                "正式运行缺少歌单环境变量："
                + "、".join(missing_playlists)
                + "（dry-run 模式可不填）"
            )

    for value in (today_playlist_id, history_playlist_id):
        if value and not re.fullmatch(r"p\.[A-Za-z0-9._-]+", value):
            raise ConfigError("Apple Music 资料库歌单 ID 必须以 p. 开头")
    if today_playlist_id and today_playlist_id == history_playlist_id:
        raise ConfigError("今日推荐和近7天日推必须使用不同的资料库歌单")

    llm_base_url = _env_value(env, "LLM_BASE_URL", DEFAULT_LLM_BASE_URL).rstrip("/")
    parsed = urlparse(llm_base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ConfigError("环境变量 LLM_BASE_URL 不是合法的 http(s) 地址")

    timezone_name = _env_value(env, "APP_TIMEZONE", DEFAULT_APP_TIMEZONE)

    return Config(
        apple_storefront=storefront,
        today_playlist_id=today_playlist_id,
        history_playlist_id=history_playlist_id,
        llm_base_url=llm_base_url,
        llm_api_key=required["LLM_API_KEY"],
        llm_model=_env_value(env, "LLM_MODEL", DEFAULT_LLM_MODEL),
        daily_track_count=_env_int(
            env, "DAILY_TRACK_COUNT", DEFAULT_DAILY_TRACK_COUNT, minimum=1, maximum=50
        ),
        history_retention_days=_env_int(
            env,
            "HISTORY_RETENTION_DAYS",
            DEFAULT_HISTORY_RETENTION_DAYS,
            minimum=1,
            maximum=365,
        ),
        dedupe_days=_env_int(env, "DEDUPE_DAYS", DEFAULT_DEDUPE_DAYS, minimum=1, maximum=3650),
        llm_temperature=_parse_temperature(env),
        app_timezone=timezone_name,
        allow_instrumental=_env_bool(env, "ALLOW_INSTRUMENTAL", False),
        dry_run=dry_run,
        force=force,
        state_path=STATE_FILE,
        listener_preferences=_env_value(env, "LISTENER_PREFERENCES")[:2000],
        llm_fallback=_load_llm_fallback(env),
        archive_history=_env_bool(env, "DAILY_DJ_SCHEDULED"),
        artist_cooldown_days=_env_int(env, "ARTIST_COOLDOWN_DAYS", 0, minimum=0, maximum=3650),
    )


def _resolve_timezone(name: str):
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError):
        hours = _FALLBACK_TZ_OFFSETS.get(name)
        if hours is None:
            raise ConfigError(
                f"无法识别时区 APP_TIMEZONE={name}；Windows 本地可改用 Asia/Tokyo、Asia/Shanghai 或 UTC"
            ) from None
        return timezone(timedelta(hours=hours), name)


def current_date(timezone_name: str) -> date:
    return datetime.now(_resolve_timezone(timezone_name)).date()


def register_config_secrets(config: Config) -> None:
    register_secret(config.llm_api_key)
    if config.llm_fallback:
        register_secret(config.llm_fallback.api_key)
    register_secret(config.today_playlist_id)
    register_secret(config.history_playlist_id)
