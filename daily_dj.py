#!/usr/bin/env python3
"""Compatible CLI and import facade for AM-Daily.

Implementation lives in am_daily. Existing adapters and integrations can
continue importing their symbols from daily_dj.
"""

from __future__ import annotations

import argparse as argparse
import importlib as importlib
import json as json
import logging as logging
import math as math
import os as os
import random as random
import re as re
import subprocess as subprocess
import sys as sys
import tempfile as tempfile
import time as time
import unicodedata as unicodedata
import uuid as uuid
from collections import Counter as Counter
from collections.abc import (
    Callable as Callable,
    Iterable as Iterable,
    Iterator as Iterator,
    Mapping as Mapping,
    Sequence as Sequence,
)
from contextlib import (
    AbstractContextManager,
    ExitStack as ExitStack,
    contextmanager as contextmanager,
)
from dataclasses import dataclass as dataclass, field as field
from datetime import (
    UTC as UTC,
    date as date,
    datetime as datetime,
    timedelta as timedelta,
    timezone as timezone,
)
from difflib import SequenceMatcher as SequenceMatcher
from html import escape as escape
from pathlib import Path as Path
from typing import Any as Any, Protocol as Protocol, Self as Self, TypeVar as TypeVar
from urllib.parse import urlparse as urlparse
from zoneinfo import ZoneInfo as ZoneInfo

import httpx as httpx
from dotenv import load_dotenv as load_dotenv

from am_daily.apple import (
    AppleAdapter as AppleAdapter,
    load_apple_adapter as load_apple_adapter,
)
from am_daily.cli import (
    parse_args as parse_args,
    run_cli as _run_cli,
)
from am_daily.config import (
    Config as Config,
    LLMEndpoint as LLMEndpoint,
    _env_bool as _env_bool,
    _env_int as _env_int,
    _env_value as _env_value,
    _load_llm_fallback as _load_llm_fallback,
    _parse_temperature as _parse_temperature,
    _resolve_timezone as _resolve_timezone,
    current_date as current_date,
    load_config as load_config,
    register_config_secrets as register_config_secrets,
)
from am_daily.constants import (
    _FALLBACK_TZ_OFFSETS as _FALLBACK_TZ_OFFSETS,
    ALLOWED_CATEGORIES as ALLOWED_CATEGORIES,
    APPEND_CONFIRM_DELAYS as APPEND_CONFIRM_DELAYS,
    BASE_DIR as BASE_DIR,
    CANDIDATE_BUFFER as CANDIDATE_BUFFER,
    CATEGORY_LABELS as CATEGORY_LABELS,
    CJK_RE as CJK_RE,
    DEFAULT_APP_TIMEZONE as DEFAULT_APP_TIMEZONE,
    DEFAULT_DAILY_TRACK_COUNT as DEFAULT_DAILY_TRACK_COUNT,
    DEFAULT_DEDUPE_DAYS as DEFAULT_DEDUPE_DAYS,
    DEFAULT_HISTORY_RETENTION_DAYS as DEFAULT_HISTORY_RETENTION_DAYS,
    DEFAULT_LLM_BASE_URL as DEFAULT_LLM_BASE_URL,
    DEFAULT_LLM_MODEL as DEFAULT_LLM_MODEL,
    DEFAULT_LLM_TEMPERATURE as DEFAULT_LLM_TEMPERATURE,
    ENV_FILE as ENV_FILE,
    EXCLUDED_VERSION_KEYWORDS as EXCLUDED_VERSION_KEYWORDS,
    FEEDBACK_API_BATCH_SIZE as FEEDBACK_API_BATCH_SIZE,
    FEEDBACK_LOG_RETENTION_DAYS as FEEDBACK_LOG_RETENTION_DAYS,
    FEEDBACK_LOOKBACK_DAYS as FEEDBACK_LOOKBACK_DAYS,
    FEEDBACK_REASON_LABELS as FEEDBACK_REASON_LABELS,
    FEEDBACK_RECENT_DAYS as FEEDBACK_RECENT_DAYS,
    FENCED_BLOCK_RE as FENCED_BLOCK_RE,
    INSTRUMENTAL_VERSION_KEYWORDS as INSTRUMENTAL_VERSION_KEYWORDS,
    INTRO_MAX_LEN as INTRO_MAX_LEN,
    LLM_FAILOVER_MAX_RETRIES as LLM_FAILOVER_MAX_RETRIES,
    LLM_MAX_RETRIES as LLM_MAX_RETRIES,
    LLM_MAX_RETRY_AFTER as LLM_MAX_RETRY_AFTER,
    MAX_FEEDBACK_BATCH_PER_PROFILE_UPDATE as MAX_FEEDBACK_BATCH_PER_PROFILE_UPDATE,
    MAX_PROMPT_BLACKLIST_ITEMS as MAX_PROMPT_BLACKLIST_ITEMS,
    MAX_PROMPT_FEEDBACK_ITEMS as MAX_PROMPT_FEEDBACK_ITEMS,
    MAX_PROMPT_HISTORY_ITEMS as MAX_PROMPT_HISTORY_ITEMS,
    MAX_PROMPT_LIBRARY_ADDS as MAX_PROMPT_LIBRARY_ADDS,
    MAX_PROMPT_PERMANENT_ITEMS as MAX_PROMPT_PERMANENT_ITEMS,
    NON_ORIGINAL_VERSION_KEYWORDS as NON_ORIGINAL_VERSION_KEYWORDS,
    ORIGINAL_VERSION_PENALTY_KEYWORDS as ORIGINAL_VERSION_PENALTY_KEYWORDS,
    PLAN_APPEND_MAX_ROUNDS as PLAN_APPEND_MAX_ROUNDS,
    PLAN_REMOVE_MAX_ROUNDS as PLAN_REMOVE_MAX_ROUNDS,
    REASON_MAX_LEN as REASON_MAX_LEN,
    RECENT_LIBRARY_KIND_LABELS as RECENT_LIBRARY_KIND_LABELS,
    RECENT_LIBRARY_TTL_DAYS as RECENT_LIBRARY_TTL_DAYS,
    SEARCH_INTERVAL_SECONDS as SEARCH_INTERVAL_SECONDS,
    STATE_FILE as STATE_FILE,
    STOREFRONT_LABELS as STOREFRONT_LABELS,
    TASTE_PROFILE_DELTA_THRESHOLD as TASTE_PROFILE_DELTA_THRESHOLD,
    TASTE_PROFILE_FIRST_THRESHOLD as TASTE_PROFILE_FIRST_THRESHOLD,
    TASTE_PROFILE_MAX_LEN as TASTE_PROFILE_MAX_LEN,
    THEME_MAX_LEN as THEME_MAX_LEN,
    THINK_BLOCK_RE as THINK_BLOCK_RE,
    TOP_UP_BUFFER_PER_CATEGORY as TOP_UP_BUFFER_PER_CATEGORY,
    T as T,
)
from am_daily.errors import (
    AppleAuthExpiredError as AppleAuthExpiredError,
    AppleMusicError as AppleMusicError,
    AppleWriteError as AppleWriteError,
    ConfigError as ConfigError,
    DailyDJError as DailyDJError,
    LLMError as LLMError,
    PlanApplyError as PlanApplyError,
)
from am_daily.feedback import (
    _chunked as _chunked,
    _collect_track_metadata as _collect_track_metadata,
    _feedback_entry_from_dict as _feedback_entry_from_dict,
    _feedback_items_with_seq as _feedback_items_with_seq,
    _feedback_total_changes as _feedback_total_changes,
    _recent_add_from_state_dict as _recent_add_from_state_dict,
    _recent_add_to_state_dict as _recent_add_to_state_dict,
    _select_feedback_batch as _select_feedback_batch,
    _upsert_feedback_entries as _upsert_feedback_entries,
    build_taste_profile_prompts as build_taste_profile_prompts,
    detect_removed_from_today as detect_removed_from_today,
    get_permanent_blacklist_entries as get_permanent_blacklist_entries,
    get_recent_feedback_entries as get_recent_feedback_entries,
    get_recent_library_catalog_ids as get_recent_library_catalog_ids,
    maybe_update_taste_profile as maybe_update_taste_profile,
    prune_feedback_log as prune_feedback_log,
    refresh_library_adds as refresh_library_adds,
    scan_feedback as scan_feedback,
    should_update_taste_profile as should_update_taste_profile,
    validate_taste_profile_payload as validate_taste_profile_payload,
)
from am_daily.git_sync import (
    has_verified_update as has_verified_update,
    persist_state_to_remote as persist_state_to_remote,
    sync_state_from_remote as sync_state_from_remote,
)
from am_daily.llm import (
    FailoverLLMClient as FailoverLLMClient,
    LLMBackend as LLMBackend,
    LLMClient as LLMClient,
    _extract_choice_content as _extract_choice_content,
    _extract_provider_error as _extract_provider_error,
    _rejects_response_format as _rejects_response_format,
    chat_completions_url as chat_completions_url,
    open_llm_client as _open_llm_client,
    parse_llm_json as parse_llm_json,
    strip_think_tags as strip_think_tags,
)
from am_daily.matching import (
    ARTIST_MATCH_THRESHOLD as ARTIST_MATCH_THRESHOLD,
    TITLE_MATCH_THRESHOLD as TITLE_MATCH_THRESHOLD,
    _keyword_in_text as _keyword_in_text,
    _version_penalty as _version_penalty,
    extract_catalog_id as extract_catalog_id,
    has_eligible_title_match as has_eligible_title_match,
    is_excluded_version as is_excluded_version,
    parse_catalog_song as parse_catalog_song,
    parse_library_track as parse_library_track,
    parse_recently_added as parse_recently_added,
    resolve_catalog_song as resolve_catalog_song,
    score_artist_match as score_artist_match,
    score_title_match as score_title_match,
    summarize_music_items as summarize_music_items,
)
from am_daily.models import (
    BlacklistEntry as BlacklistEntry,
    CatalogSong as CatalogSong,
    ExclusionIndex as ExclusionIndex,
    FeedbackEntry as FeedbackEntry,
    FeedbackScanResult as FeedbackScanResult,
    LibraryTrack as LibraryTrack,
    ListeningProfile as ListeningProfile,
    PlanApplyResult as PlanApplyResult,
    ProfileItem as ProfileItem,
    RecentLibraryAdd as RecentLibraryAdd,
    RecentLibraryRefresh as RecentLibraryRefresh,
    Recommendation as Recommendation,
    RecommendationCandidate as RecommendationCandidate,
    RemovalDetection as RemovalDetection,
    SelectionReport as SelectionReport,
    TasteProfileUpdate as TasteProfileUpdate,
)
from am_daily.pipeline import (
    _analyze_selection as _analyze_selection,
    _make_intent_persister as _make_intent_persister,
    _persist_ambiguity_marker_if_needed as _persist_ambiguity_marker_if_needed,
    _plan_ambiguity_signature as _plan_ambiguity_signature,
    _prepare_summary_base as _prepare_summary_base,
    _require_compatible_update as _require_compatible_update,
    apply_pending_update as apply_pending_update,
    discard_pending_update as discard_pending_update,
    prepare_update as prepare_update,
    recover_pending_update as recover_pending_update,
    run_dry_pipeline as run_dry_pipeline,
    run_pipeline as run_pipeline,
)
from am_daily.planner import (
    _archive_snapshot as _archive_snapshot,
    _library_tracks_from_plan as _library_tracks_from_plan,
    _missing_target_ids as _missing_target_ids,
    _old_tracks_safe_to_remove as _old_tracks_safe_to_remove,
    apply_update_plan as apply_update_plan,
    build_update_plan as build_update_plan,
    is_completed_for_date as is_completed_for_date,
    plan_date_of as plan_date_of,
)
from am_daily.prompts import (
    PROMPT_DATA_RULE as PROMPT_DATA_RULE,
    _format_blacklist_section as _format_blacklist_section,
    _format_feedback_entries as _format_feedback_entries,
    _format_library_adds as _format_library_adds,
    _format_profile_section as _format_profile_section,
    _prompt_data as _prompt_data,
    allocate_categories as allocate_categories,
    build_system_prompt as build_system_prompt,
    build_top_up_addendum as build_top_up_addendum,
    build_user_prompt as build_user_prompt,
    generate_recommendations as generate_recommendations,
    generate_top_up_candidates as generate_top_up_candidates,
    validate_recommendations_payload as validate_recommendations_payload,
)
from am_daily.rotation import (
    _ambiguous_marker_hint as _ambiguous_marker_hint,
    _catalog_counter as _catalog_counter,
    _history_entry_for as _history_entry_for,
    _missing_from_ids as _missing_from_ids,
    _persist_cleared_intent_best_effort as _persist_cleared_intent_best_effort,
    _persist_intent_or_raise as _persist_intent_or_raise,
    _plan_now_iso as _plan_now_iso,
    _poll_for_missing_ids as _poll_for_missing_ids,
    _write_error_may_have_written as _write_error_may_have_written,
    archive_yesterday_tracks as archive_yesterday_tracks,
    cleanup_expired_history as cleanup_expired_history,
    roll_playlists as roll_playlists,
)
from am_daily.security import (
    _BEARER_RE as _BEARER_RE,
    _JWT_RE as _JWT_RE,
    _SECRET_VALUES as _SECRET_VALUES,
    RedactingFilter as RedactingFilter,
    _ensure_utf8_stdio as _ensure_utf8_stdio,
    configure_logging as configure_logging,
    logger as logger,
    redact as redact,
    register_secret as register_secret,
)
from am_daily.selection import (
    _pick_category as _pick_category,
    _TrackSelector as _TrackSelector,
    select_valid_tracks as select_valid_tracks,
    select_valid_tracks_report as select_valid_tracks_report,
)
from am_daily.state import (
    _ledger_retention_days as _ledger_retention_days,
    _normalize_feedback_log as _normalize_feedback_log,
    _normalize_last_completed_update as _normalize_last_completed_update,
    _normalize_last_today_tracks as _normalize_last_today_tracks,
    _normalize_pending_update as _normalize_pending_update,
    _normalize_permanent_blacklist as _normalize_permanent_blacklist,
    _normalize_permanent_blacklist_sources as _normalize_permanent_blacklist_sources,
    _normalize_plan_original_track as _normalize_plan_original_track,
    _normalize_plan_target_track as _normalize_plan_target_track,
    _normalize_recent_kind as _normalize_recent_kind,
    _normalize_recent_library_adds as _normalize_recent_library_adds,
    _normalize_taste_profile as _normalize_taste_profile,
    _normalize_track_snapshot as _normalize_track_snapshot,
    default_taste_profile as default_taste_profile,
    empty_state as empty_state,
    get_active_recommendations as get_active_recommendations,
    get_artist_cooldown_keys as get_artist_cooldown_keys,
    load_state as load_state,
    parse_iso_date as parse_iso_date,
    prune_history_state as prune_history_state,
    prune_recommended_ledger as prune_recommended_ledger,
    save_state as save_state,
)
from am_daily.summary import (
    _format_dry_run_feedback as _format_dry_run_feedback,
    _format_dry_run_library as _format_dry_run_library,
    _format_dry_run_taste as _format_dry_run_taste,
    _load_summary_file as _load_summary_file,
    _normalized_category_counts as _normalized_category_counts,
    _plan_summary_fields as _plan_summary_fields,
    _print_dry_run as _print_dry_run,
    _ratio_from_counts as _ratio_from_counts,
    _summary_file_path as _summary_file_path,
    render_run_summary as render_run_summary,
    update_summary_file as update_summary_file,
    write_github_step_summary as write_github_step_summary,
)
from am_daily.text import (
    _contains_at_ascii_boundary as _contains_at_ascii_boundary,
    _phrase_contained as _phrase_contained,
    _raw_norm as _raw_norm,
    artist_keys as artist_keys,
    clean_single_line as clean_single_line,
    clip_text as clip_text,
    fingerprint as fingerprint,
    format_playlist_description as format_playlist_description,
    normalize_match_text as normalize_match_text,
)


def open_llm_client(config: Config) -> AbstractContextManager[LLMBackend]:
    return _open_llm_client(config, client_factory=LLMClient)


def main(argv: Sequence[str] | None = None) -> int:
    return _run_cli(argv, sys.modules[__name__])


if __name__ == "__main__":
    sys.modules["daily_dj"] = sys.modules[__name__]
    sys.exit(main())
