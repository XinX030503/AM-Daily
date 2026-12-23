"""daily_dj.py 的离线单元 / 集成测试（不访问真实 Apple Music 与大模型）。"""

from __future__ import annotations

import base64
import json
import logging
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import daily_dj as dj

# ---------------------------------------------------------------------------
# 测试工具
# ---------------------------------------------------------------------------


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def make_jwt(alg: str = "ES256", kid: str = "TESTKID") -> str:
    header = b64url(
        json.dumps(
            {"alg": alg, "typ": "JWT", "kid": kid}, separators=(",", ":")
        ).encode()
    )
    payload = b64url(
        json.dumps(
            {"iss": "test", "exp": 4_000_000_000}, separators=(",", ":")
        ).encode()
    )
    signature = b64url(b"fake-signature-bytes-for-tests")
    return f"{header}.{payload}.{signature}"


FAKE_DEV_TOKEN = make_jwt()
LLM_KEY = "llm-key-SECRET-abcdef"


def base_env(**overrides: str) -> dict[str, str]:
    env = {
        "APPLE_STOREFRONT": "jp",
        "TODAY_PLAYLIST_ID": "p.today123",
        "HISTORY_PLAYLIST_ID": "p.history456",
        "LLM_API_KEY": LLM_KEY,
        "LLM_BASE_URL": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "LLM_MODEL": "gemini-4-helium",
    }
    env.update(overrides)
    return env


def make_config(tmp: Path, **overrides: Any) -> dj.Config:
    values: dict[str, Any] = {
        "apple_storefront": "jp",
        "today_playlist_id": "today",
        "history_playlist_id": "history",
        "llm_base_url": dj.DEFAULT_LLM_BASE_URL,
        "llm_api_key": LLM_KEY,
        "llm_model": dj.DEFAULT_LLM_MODEL,
        "daily_track_count": 2,
        "history_retention_days": 7,
        "dedupe_days": 30,
        "llm_temperature": 0.85,
        "app_timezone": "Asia/Tokyo",
        "allow_instrumental": False,
        "dry_run": False,
        "archive_history": True,
        "state_path": tmp / "state.json",
    }
    values.update(overrides)
    return dj.Config(**values)


def catalog_song(
    cid: str,
    title: str,
    artist: str,
    album: str = "Album",
    genres: tuple[str, ...] = ("J-Pop",),
) -> dj.CatalogSong:
    return dj.CatalogSong(
        catalog_id=cid,
        title=title,
        artist=artist,
        album=album,
        genres=genres,
        release_date="2024-01-01",
        url=f"https://music.apple.com/jp/song/{cid}",
    )


def lib_track(
    lib_id: str, cid: str, title: str = "T", artist: str = "A"
) -> dj.LibraryTrack:
    return dj.LibraryTrack(
        library_id=lib_id, catalog_id=cid, title=title, artist=artist
    )


def llm_payload(
    items: list[tuple[str, str, str]],
    theme: str = "冬日暖阳",
    intro: str = "十首适合清晨的歌",
) -> dict[str, Any]:
    return {
        "theme": theme,
        "intro": intro,
        "recommendations": [
            {"title": t, "artist": a, "reason": "测试理由", "category": cat}
            for t, a, cat in items
        ],
    }


class FakeApple:
    """在接口层模拟 AppleMusicClient，记录调用顺序并维护内存歌单。"""

    def __init__(
        self,
        *,
        profile: dj.ListeningProfile | None = None,
        search_results: dict[Any, Any] | None = None,
        today_tracks: list[dj.LibraryTrack] | None = None,
        history_tracks: list[dj.LibraryTrack] | None = None,
    ) -> None:
        self.profile = profile or dj.ListeningProfile()
        self.search_results = search_results or {}
        self.playlists: dict[str, list[dj.LibraryTrack]] = {
            "today": list(today_tracks or []),
            "history": list(history_tracks or []),
        }
        self.events: list[tuple[Any, ...]] = []
        self.search_terms: list[tuple[str, str]] = []
        self.artist_terms: list[str] = []
        self.artist_aliases: dict[str, str] = {}
        self.fail_on: str | None = None
        self.description: str | None = None
        self.storefront = "jp"
        self._new_counter = 0
        # 新增只读接口的假数据
        self.rating_values: dict[str, int] = {}
        self.rating_error: Exception | None = None
        self.library_presence: dict[str, bool] = {}
        self.library_presence_errors: dict[str, Exception] = {}
        self.library_exists: dict[str, bool] = {}
        self.library_exists_error: Exception | None = None
        self.library_exists_queries: list[tuple[str, str]] = []
        self.recently_added: list[dj.RecentLibraryAdd] = []
        self.recently_added_error: Exception | None = None
        self.rating_queries: list[list[str]] = []
        self.presence_queries: list[tuple[str, list[str]]] = []
        self.recently_added_calls = 0
        # P0 恢复测试用的脚本化行为队列（为空时按正常成功处理）
        self.add_behaviors: list[str] = []
        self.remove_behaviors: list[str] = []
        self.get_tracks_behaviors: dict[str, list[Any]] = {}
        # 模拟 Apple 读回滞后：追加成功后接下来 N 次 GET 仍返回追加前的旧快照
        self.stale_reads_after_add: dict[str, int] = {}
        self._stale_read_queues: dict[str, list[list[dj.LibraryTrack]]] = {}
        # 可选钩子：在真正发出 add POST 前调用（用于断言远端已保存写入意图）
        self.before_add_hook: Any = None

    def get_listening_profile(self) -> dj.ListeningProfile:
        self.events.append(("get_profile",))
        return self.profile

    def search_song(self, title: str, artist: str) -> list[dj.CatalogSong]:
        self.search_terms.append((title, artist))
        key = (dj.normalize_match_text(title), dj.normalize_match_text(artist))
        value = self.search_results.get(
            (title, artist),
            self.search_results.get(key, self.search_results.get("*", [])),
        )
        if callable(value):
            return list(value(title, artist))
        return list(value)

    def search_artists(self, artist: str, limit: int = 1) -> list[str]:
        self.artist_terms.append(artist)
        alias = self.artist_aliases.get(dj.normalize_match_text(artist), "")
        return [alias][:limit] if alias else []

    def get_song_ratings(self, catalog_ids: list[str]) -> dict[str, int]:
        ids = list(catalog_ids)
        self.rating_queries.append(ids)
        if self.rating_error is not None:
            raise self.rating_error
        return {
            cid: self.rating_values[cid] for cid in ids if cid in self.rating_values
        }

    def check_library_presence(
        self, catalog_ids: list[str], *, kind: str = "songs"
    ) -> dict[str, bool]:
        ids = list(catalog_ids)
        self.presence_queries.append((kind, ids))
        api_kind = "songs" if kind in {"song", "songs"} else "albums"
        if api_kind in self.library_presence_errors:
            raise self.library_presence_errors[api_kind]
        return {cid: bool(self.library_presence.get(cid, False)) for cid in ids}

    def library_item_exists(self, library_id: str, *, kind: str = "song") -> bool:
        self.library_exists_queries.append((kind, library_id))
        if self.library_exists_error is not None:
            raise self.library_exists_error
        return bool(self.library_exists.get(library_id, False))

    def get_recently_added(self, limit: int = 25) -> list[dj.RecentLibraryAdd]:
        self.recently_added_calls += 1
        if self.recently_added_error is not None:
            raise self.recently_added_error
        return list(self.recently_added[:limit])

    def get_library_playlist_tracks(self, playlist_id: str) -> list[dj.LibraryTrack]:
        stale_queue = self._stale_read_queues.get(playlist_id)
        if stale_queue:
            self.events.append(("get_tracks", playlist_id))
            return list(stale_queue.pop(0))
        queue = self.get_tracks_behaviors.get(playlist_id) or []
        behavior = queue.pop(0) if queue else None
        self.events.append(("get_tracks", playlist_id))
        if isinstance(behavior, Exception):
            raise behavior
        if isinstance(behavior, dict) and "tracks" in behavior:
            return list(behavior["tracks"])
        return list(self.playlists.get(playlist_id, []))

    @staticmethod
    def _pop_behavior(queue: list[Any], playlist_id: str) -> str:
        if not queue:
            return "normal"
        first = queue[0]
        if isinstance(first, tuple) and len(first) == 2:
            if first[0] != playlist_id:
                return "normal"
            queue.pop(0)
            return str(first[1])
        return str(queue.pop(0))

    def add_tracks_to_playlist(
        self, playlist_id: str, catalog_ids: list[str], *, max_attempts: int = 3
    ) -> None:
        ids = list(catalog_ids)
        behavior = self._pop_behavior(self.add_behaviors, playlist_id)
        self.events.append(("add", playlist_id, ids))
        if self.before_add_hook is not None:
            self.before_add_hook(playlist_id, list(ids))
        if self.fail_on == f"add:{playlist_id}" or behavior == "raise_before":
            raise dj.AppleMusicError("模拟追加失败")
        if behavior == "confirmed_not_written":
            raise dj.AppleWriteError(
                "模拟 4xx 明确拒绝（未写入）", may_have_written=False, status_code=400
            )
        snapshot_before = list(self.playlists.get(playlist_id, []))
        to_apply = ids
        if behavior.startswith("partial_after:"):
            to_apply = ids[: int(behavior.split(":", 1)[1])]
        for cid in dict.fromkeys(to_apply):
            self._new_counter += 1
            self.playlists.setdefault(playlist_id, []).append(
                dj.LibraryTrack(
                    library_id=f"i.new{self._new_counter}",
                    catalog_id=str(cid),
                    title=f"catalog-{cid}",
                    artist="catalog-artist",
                )
            )
        lag = int(self.stale_reads_after_add.get(playlist_id, 0))
        if lag > 0:
            self._stale_read_queues.setdefault(playlist_id, []).extend(
                [list(snapshot_before) for _ in range(lag)]
            )
        if behavior == "kill_after":
            raise KeyboardInterrupt("模拟 POST 已生效后 runner 立即中断")
        if behavior in {"raise_after", "timeout_after", "5xx_after"}:
            raise dj.AppleMusicError("模拟追加超时/5xx（服务端可能已写入）")

    def remove_tracks_from_playlist(
        self, playlist_id: str, library_ids: list[str], *, max_attempts: int = 3
    ) -> None:
        ids = list(library_ids)
        behavior = self._pop_behavior(self.remove_behaviors, playlist_id)
        self.events.append(("remove", playlist_id, ids))
        if behavior == "raise_before":
            raise dj.AppleMusicError("模拟移除失败")
        drop = set(ids)
        self.playlists[playlist_id] = [
            track
            for track in self.playlists.get(playlist_id, [])
            if track.library_id not in drop
        ]
        if behavior == "raise_after":
            raise dj.AppleMusicError("模拟移除超时/5xx（服务端可能已移除）")

    def update_playlist_description(self, playlist_id: str, description: str) -> None:
        self.events.append(("patch", playlist_id, description))
        if self.fail_on == "patch":
            raise dj.AppleMusicError("模拟简介更新失败")
        self.description = description

    # 便于断言的事件视图
    def event_names(self) -> list[str]:
        return [event[0] for event in self.events if event[0] != "get_profile"]


class FakeLLM:
    def __init__(
        self, payload: Any = None, *, payloads: list[Any] | None = None
    ) -> None:
        self.payload = payload
        self.payloads = list(payloads) if payloads is not None else None
        self.calls: list[tuple[str, str]] = []

    def chat_json(self, system_prompt: str, user_prompt: str, validator):
        self.calls.append((system_prompt, user_prompt))
        if self.payloads is not None:
            if not self.payloads:
                raise AssertionError(
                    "FakeLLM.payloads 已耗尽，出现了预期之外的 LLM 调用"
                )
            payload = self.payloads.pop(0)
        else:
            payload = self.payload
        if isinstance(payload, Exception):
            raise payload
        return validator(json.loads(json.dumps(payload)))


# ---------------------------------------------------------------------------
# 配置与脱敏
# ---------------------------------------------------------------------------


class ConfigTests(unittest.TestCase):
    def test_defaults(self):
        cfg = dj.load_config(base_env())
        self.assertEqual(cfg.apple_storefront, "jp")
        self.assertEqual(cfg.llm_base_url, dj.DEFAULT_LLM_BASE_URL.rstrip("/"))
        self.assertEqual(cfg.llm_model, "gemini-4-helium")
        self.assertEqual(cfg.llm_temperature, 0.85)
        self.assertEqual(cfg.daily_track_count, 20)
        self.assertEqual(cfg.history_retention_days, 7)
        self.assertEqual(cfg.dedupe_days, 30)
        self.assertEqual(cfg.app_timezone, "Asia/Tokyo")
        self.assertFalse(cfg.allow_instrumental)

    def test_defaults_apply_when_optional_values_are_empty(self):
        env = base_env(
            APPLE_STOREFRONT="",
            LLM_BASE_URL="",
            LLM_MODEL="   ",
            DAILY_TRACK_COUNT="",
            DEDUPE_DAYS="",
        )
        cfg = dj.load_config(env)
        self.assertEqual(cfg.apple_storefront, "jp")
        self.assertEqual(cfg.llm_base_url, dj.DEFAULT_LLM_BASE_URL.rstrip("/"))
        self.assertEqual(cfg.llm_model, "gemini-4-helium")
        self.assertEqual(cfg.daily_track_count, 20)
        self.assertEqual(cfg.dedupe_days, 30)

    def test_missing_required(self):
        with self.assertRaises(dj.ConfigError) as ctx:
            dj.load_config({})
        self.assertIn("LLM_API_KEY", str(ctx.exception))

    def test_playlist_ids_required_only_for_real_run(self):
        env = base_env(TODAY_PLAYLIST_ID="", HISTORY_PLAYLIST_ID="")
        cfg = dj.load_config(env, dry_run=True)
        self.assertEqual(cfg.today_playlist_id, "")
        self.assertEqual(cfg.history_playlist_id, "")
        with self.assertRaises(dj.ConfigError) as ctx:
            dj.load_config(env, dry_run=False)
        self.assertIn("TODAY_PLAYLIST_ID", str(ctx.exception))
        self.assertIn("HISTORY_PLAYLIST_ID", str(ctx.exception))

    def test_temperature_variants(self):
        env = base_env()
        self.assertEqual(dj.load_config(env).llm_temperature, 0.85)
        self.assertIsNone(dj.load_config(base_env(LLM_TEMPERATURE="")).llm_temperature)
        self.assertIsNone(
            dj.load_config(base_env(LLM_TEMPERATURE="none")).llm_temperature
        )
        self.assertIsNone(
            dj.load_config(base_env(LLM_TEMPERATURE="NONE")).llm_temperature
        )
        self.assertEqual(
            dj.load_config(base_env(LLM_TEMPERATURE="0.3")).llm_temperature, 0.3
        )
        with self.assertRaises(dj.ConfigError):
            dj.load_config(base_env(LLM_TEMPERATURE="abc"))
        with self.assertRaises(dj.ConfigError):
            dj.load_config(base_env(LLM_TEMPERATURE="2.5"))
        with self.assertRaises(dj.ConfigError):
            dj.load_config(base_env(LLM_TEMPERATURE="-0.1"))

    def test_numeric_and_storefront_validation(self):
        with self.assertRaises(dj.ConfigError):
            dj.load_config(base_env(DAILY_TRACK_COUNT="0"))
        with self.assertRaises(dj.ConfigError):
            dj.load_config(base_env(HISTORY_RETENTION_DAYS="x"))
        with self.assertRaises(dj.ConfigError):
            dj.load_config(base_env(APPLE_STOREFRONT="japan"))
        with self.assertRaises(dj.ConfigError):
            dj.load_config(base_env(LLM_BASE_URL="not-a-url"))

    def test_redaction_filter_removes_registered_secrets(self):
        dj.register_secret("super-secret-value")
        record = logging.LogRecord(
            "daily_dj",
            logging.INFO,
            __file__,
            1,
            "token=%s auth=Bearer abc.def.ghi",
            ("super-secret-value",),
            None,
        )
        dj.RedactingFilter().filter(record)
        message = record.getMessage()
        self.assertNotIn("super-secret-value", message)
        self.assertNotIn("abc.def.ghi", message)
        self.assertIn("***", message)

    def test_redact_jwt(self):
        self.assertEqual(dj.redact(f"x {FAKE_DEV_TOKEN} y").count(FAKE_DEV_TOKEN), 0)


# ---------------------------------------------------------------------------
# Prompt / 响应解析 / 校验
# ---------------------------------------------------------------------------


class PromptAndParsingTests(unittest.TestCase):
    def test_category_allocation(self):
        self.assertEqual(
            dj.allocate_categories(30), {"preference": 18, "adjacent": 9, "wild": 3}
        )
        self.assertEqual(
            dj.allocate_categories(20), {"preference": 12, "adjacent": 6, "wild": 2}
        )
        self.assertEqual(
            dj.allocate_categories(25), {"preference": 15, "adjacent": 8, "wild": 2}
        )
        for total in range(1, 80):
            self.assertEqual(sum(dj.allocate_categories(total).values()), total)

    def test_prompts_cover_required_rules(self):
        system_prompt = dj.build_system_prompt(storefront="jp")
        self.assertIn("JSON", system_prompt)
        for required in (
            "60%",
            "30%",
            "10%",
            "米津玄師",
            "宇多田ヒカル",
            "严禁",
            "同一",
            "15 个字",
            "60 个字",
        ):
            self.assertIn(required, system_prompt)

        profile = dj.ListeningProfile(
            recent=[
                dj.ProfileItem(
                    "track", "夜に駆ける", "YOASOBI", genres=("J-Pop",), catalog_id="1"
                )
            ],
            heavy=[dj.ProfileItem("albums", "某专辑", "某艺人")],
        )
        blacklist = [
            dj.BlacklistEntry("123", "Lemon", "米津玄師", "2026-12-01"),
        ]
        prompt = dj.build_user_prompt(
            today=date(2026, 12, 22),
            storefront="jp",
            daily_track_count=20,
            profile=profile,
            blacklist=blacklist,
            dedupe_days=30,
        )
        self.assertIn("JSON", prompt)
        self.assertIn("30 首候选", prompt)
        self.assertIn("18 首（约 60%）", prompt)
        self.assertIn("9 首（约 30%）", prompt)
        self.assertIn("3 首（约 10%）", prompt)
        self.assertIn("夜に駆ける", prompt)
        self.assertIn("Lemon — 米津玄師", prompt)
        self.assertIn("官方原语言写法", prompt)

    def test_parse_llm_json_variants(self):
        self.assertEqual(dj.parse_llm_json('{"a": 1}'), {"a": 1})
        self.assertEqual(
            dj.parse_llm_json(
                '<think>先想想 {bad json}</think>\n```json\n{"a": 2}\n```'
            ),
            {"a": 2},
        )
        self.assertEqual(
            dj.parse_llm_json('<THINK>reasoning</THINK>```\n{"theme": "x"}\n```'),
            {"theme": "x"},
        )
        self.assertEqual(
            dj.parse_llm_json(
                '好的，结果如下：\n{"theme": "x", "intro": "y"} 希望喜欢'
            ),
            {"theme": "x", "intro": "y"},
        )
        self.assertEqual(
            dj.parse_llm_json(
                '```json\n{"draft": 1}\n```\n修正后：\n```json\n{"final": 2}\n```'
            ),
            {"final": 2},
        )
        self.assertEqual(
            dj.parse_llm_json(
                '示例：\n```json\n{"draft": 1}\n```\n最终答案：\n{"final": 3}'
            ),
            {"final": 3},
        )
        self.assertEqual(
            dj.parse_llm_json('推理结束</think>\n{"ok": true}'),
            {"ok": True},
        )

    def test_parse_llm_json_rejects_bad_payloads(self):
        for bad in ("", "   ", "not json", "[1, 2, 3]", "<think>only thinking</think>"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                dj.parse_llm_json(bad)

    def test_validate_payload_clips_copy_and_candidates(self):
        payload = {
            "theme": "这是一个明显超过十五个字限制的中文主题名称啊",
            "intro": "这" * 80,
            "recommendations": [
                {
                    "title": " Lemon ",
                    "artist": " 米津玄師 ",
                    "reason": "理由",
                    "category": "preference",
                },
                {"title": "夜に駆ける", "artist": "YOASOBI", "category": "unknown"},
                {"title": "Extra", "artist": "Extra Artist", "category": "wild"},
            ],
        }
        theme, intro, candidates = dj.validate_recommendations_payload(
            payload, max_candidates=2
        )
        self.assertLessEqual(len(theme), 15)
        self.assertTrue(theme.endswith("…"))
        self.assertLessEqual(len(intro), 60)
        self.assertTrue(intro.endswith("…"))
        self.assertEqual(len(candidates), 2)
        self.assertEqual(candidates[0].title, "Lemon")
        self.assertEqual(candidates[0].artist, "米津玄師")
        self.assertEqual(candidates[1].category, "")

    def test_validate_payload_field_errors_are_clear(self):
        cases = [
            ([], "顶层"),
            ({"theme": "", "intro": "x", "recommendations": []}, "theme"),
            ({"theme": "x", "intro": "y", "recommendations": {}}, "recommendations"),
            ({"theme": "x", "intro": "y", "recommendations": []}, "不能为空"),
            ({"theme": "x", "intro": "y", "recommendations": ["oops"]}, "没有同时包含有效歌名和艺人"),
            (
                {"theme": "x", "intro": "y", "recommendations": [{"title": "t"}]},
                "title / artist",
            ),
        ]
        for payload, fragment in cases:
            with self.subTest(fragment=fragment):
                with self.assertRaises(ValueError) as ctx:
                    dj.validate_recommendations_payload(payload, max_candidates=5)
                self.assertIn(fragment, str(ctx.exception))


# ---------------------------------------------------------------------------
# LLMClient（httpx.MockTransport）
# ---------------------------------------------------------------------------


class LLMClientTests(unittest.TestCase):
    def _completion(self, content: Any) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": content}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    def test_url_payload_headers_and_temperature(self):
        captured: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return self._completion('{"ok": true}')

        sleeps: list[float] = []
        with dj.LLMClient(
            base_url="https://example.com/v1beta/openai/",
            api_key=LLM_KEY,
            model="test-model",
            temperature=0.85,
            transport=httpx.MockTransport(handler),
            sleep=sleeps.append,
        ) as client:
            result = client.chat_json("sys JSON", "user JSON", lambda payload: payload)
        self.assertEqual(result, {"ok": True})
        self.assertEqual(len(captured), 1)
        request = captured[0]
        self.assertEqual(
            str(request.url), "https://example.com/v1beta/openai/chat/completions"
        )
        self.assertEqual(request.headers["authorization"], f"Bearer {LLM_KEY}")
        body = json.loads(request.content)
        self.assertEqual(body["model"], "test-model")
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertEqual(body["temperature"], 0.85)
        self.assertEqual(sleeps, [])

    def test_temperature_omitted_when_none(self):
        captured: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return self._completion('{"ok": true}')

        with dj.LLMClient(
            base_url="https://api.deepseek.com/v1",
            api_key=LLM_KEY,
            model="deepseek-reasoner",
            temperature=None,
            transport=httpx.MockTransport(handler),
        ) as client:
            client.chat_json("sys JSON", "user JSON", lambda payload: payload)
        self.assertNotIn("temperature", json.loads(captured[0].content))
        self.assertEqual(
            str(captured[0].url), "https://api.deepseek.com/v1/chat/completions"
        )

    def test_retries_429_and_500_then_succeeds(self):
        statuses = [429, 500, 503]

        def handler(request: httpx.Request) -> httpx.Response:
            if not statuses:
                return self._completion('{"ok": true}')
            status = statuses.pop(0)
            if status == 429:
                return httpx.Response(429, json={"error": {"message": "rate limited"}})
            return httpx.Response(status, text="upstream down")

        sleeps: list[float] = []
        with dj.LLMClient(
            base_url="https://example.com/v1",
            api_key=LLM_KEY,
            model="m",
            transport=httpx.MockTransport(handler),
            sleep=sleeps.append,
        ) as client:
            result = client.chat_json("sys", "user", lambda payload: payload)
        self.assertEqual(result, {"ok": True})
        self.assertEqual(len(sleeps), 3)
        # 指数退避 2s / 4s / 8s（带 0~0.3s 抖动）
        self.assertTrue(2.0 <= sleeps[0] <= 2.31)
        self.assertTrue(4.0 <= sleeps[1] <= 4.31)
        self.assertTrue(8.0 <= sleeps[2] <= 8.31)

    def test_gives_up_after_three_retries_and_never_leaks_key(self):
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            return httpx.Response(429, json={"error": {"message": f"limit {LLM_KEY}"}})

        sleeps: list[float] = []
        with (
            dj.LLMClient(
                base_url="https://example.com/v1",
                api_key=LLM_KEY,
                model="m",
                transport=httpx.MockTransport(handler),
                sleep=sleeps.append,
            ) as client,
            self.assertRaises(dj.LLMError) as ctx,
        ):
            client.chat_json("sys", "user", lambda payload: payload)
        self.assertEqual(calls["n"], 4)  # 首次 + 3 次重试
        self.assertEqual(len(sleeps), 3)
        self.assertIn("429", str(ctx.exception))
        self.assertNotIn(LLM_KEY, str(ctx.exception))

    def test_retry_after_header_is_honored_and_capped(self):
        responses = [
            httpx.Response(429, headers={"Retry-After": "7"}, text="slow down"),
            self._completion('{"ok": true}'),
        ]

        def handler(request: httpx.Request) -> httpx.Response:
            return responses.pop(0)

        sleeps: list[float] = []
        with dj.LLMClient(
            base_url="https://example.com/v1",
            api_key=LLM_KEY,
            model="m",
            transport=httpx.MockTransport(handler),
            sleep=sleeps.append,
        ) as client:
            client.chat_json("sys", "user", lambda payload: payload)
        self.assertEqual(sleeps, [7.0])

    def test_non_retryable_auth_error(self):
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            return httpx.Response(401, json={"error": {"message": "invalid api key"}})

        sleeps: list[float] = []
        with (
            dj.LLMClient(
                base_url="https://example.com/v1",
                api_key=LLM_KEY,
                model="m",
                transport=httpx.MockTransport(handler),
                sleep=sleeps.append,
            ) as client,
            self.assertRaises(dj.LLMError) as ctx,
        ):
            client.chat_json("sys", "user", lambda payload: payload)
        self.assertEqual(calls["n"], 1)
        self.assertEqual(sleeps, [])
        self.assertIn("LLM_API_KEY", str(ctx.exception))
        self.assertNotIn(LLM_KEY, str(ctx.exception))

    def test_network_error_then_success(self):
        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            if calls["n"] == 1:
                raise httpx.ConnectError("connection reset", request=request)
            return self._completion('{"ok": true}')

        sleeps: list[float] = []
        with dj.LLMClient(
            base_url="https://example.com/v1",
            api_key=LLM_KEY,
            model="m",
            transport=httpx.MockTransport(handler),
            sleep=sleeps.append,
        ) as client:
            result = client.chat_json("sys", "user", lambda payload: payload)
        self.assertEqual(result, {"ok": True})
        self.assertEqual(calls["n"], 2)
        self.assertEqual(len(sleeps), 1)

    def test_validation_or_json_failure_retries_then_succeeds(self):
        replies = [
            self._completion("<think>oops</think>```json\n{bad}\n```"),
            self._completion('{"theme": "t"}'),
            self._completion('```json\n{"theme": "ok"}\n```'),
        ]

        def handler(request: httpx.Request) -> httpx.Response:
            return replies.pop(0)

        def validator(payload: dict[str, Any]) -> str:
            if payload.get("theme") != "ok":
                raise ValueError("theme 不符合要求")
            return payload["theme"]

        sleeps: list[float] = []
        with dj.LLMClient(
            base_url="https://example.com/v1",
            api_key=LLM_KEY,
            model="m",
            transport=httpx.MockTransport(handler),
            sleep=sleeps.append,
        ) as client:
            result = client.chat_json("sys", "user", validator)
        self.assertEqual(result, "ok")
        self.assertEqual(len(sleeps), 2)

    def test_content_list_parts_are_supported(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return self._completion(
                [{"type": "text", "text": '{"a": '}, {"type": "text", "text": "1}"}]
            )

        with dj.LLMClient(
            base_url="https://example.com/v1",
            api_key=LLM_KEY,
            model="m",
            transport=httpx.MockTransport(handler),
        ) as client:
            self.assertEqual(client.chat_json("sys", "user", lambda p: p), {"a": 1})

    def test_temperature_rejection_hint(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                400, json={"error": {"message": "Unsupported parameter: temperature"}}
            )

        with (
            dj.LLMClient(
                base_url="https://example.com/v1",
                api_key=LLM_KEY,
                model="reasoning-model",
                transport=httpx.MockTransport(handler),
            ) as client,
            self.assertRaises(dj.LLMError) as ctx,
        ):
            client.chat_json("sys", "user", lambda p: p)
        self.assertIn("LLM_TEMPERATURE", str(ctx.exception))
        self.assertIn("none", str(ctx.exception))


# ---------------------------------------------------------------------------
# 日区过滤 / 曲目匹配
# ---------------------------------------------------------------------------


class CatalogMatchingTests(unittest.TestCase):
    def test_excluded_version_keywords(self):
        excluded = [
            ("Lemon (カラオケ)", ""),
            ("Lemon - Karaoke Version", ""),
            ("Lemon", "Off Vocal"),
            ("Lemon (Instrumental)", ""),
            ("Lemon", "オルゴール"),
            ("Lemon (Music Box)", ""),
            ("Lemon (TV Size)", ""),
            ("Lemon (Cover)", ""),
            ("Lemon / 弾いてみた", ""),
            ("Lemon", "KARAOKE"),
            ("Lemon (ＴＶ Ｓｉｚｅ)", ""),
        ]
        for title, album in excluded:
            with self.subTest(title=title, album=album):
                self.assertTrue(dj.is_excluded_version(title, album))

    def test_karaoke_filter_does_not_false_positive(self):
        allowed = [
            ("Undercover", "Undercover"),
            ("Discovery", "Album"),
            ("Lemon", "Lemon"),
            ("夜に駆ける", "THE BOOK"),
        ]
        for title, album in allowed:
            with self.subTest(title=title):
                self.assertFalse(dj.is_excluded_version(title, album))
        self.assertFalse(
            dj.is_excluded_version("Lemon (Instrumental)", "", allow_instrumental=True)
        )

    def test_resolve_prefers_matching_artist_and_original_over_karaoke(self):
        results = [
            catalog_song("k1", "Lemon (カラオケ)", "米津玄師"),
            catalog_song("c1", "Lemon (Cover)", "Some Cover Singer"),
            catalog_song("o1", "Lemon", "米津玄師", "BOOTLEG"),
            catalog_song("o2", "Lemon (Live)", "米津玄師"),
        ]
        chosen, reason = dj.resolve_catalog_song(results, "Lemon", "米津玄師")
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen.catalog_id, "o1")
        self.assertEqual(reason, "")

    def test_resolve_prefers_original_version_over_live(self):
        results = [
            catalog_song("live", "夜に駆ける (Live)", "YOASOBI"),
            catalog_song("orig", "夜に駆ける", "YOASOBI", "THE BOOK"),
        ]
        chosen, _ = dj.resolve_catalog_song(results, "夜に駆ける", "YOASOBI")
        self.assertEqual(chosen.catalog_id, "orig")

    def test_resolve_rejects_simplified_chinese_or_wrong_title(self):
        # 模型把「米津玄師」写成简体「米津玄师」时必须拒绝，而不是将错就错
        chosen, reason = dj.resolve_catalog_song(
            [catalog_song("o1", "Lemon", "米津玄師")], "Lemon", "米津玄师"
        )
        self.assertIsNone(chosen)
        self.assertIn("没有", reason)

        # 歌名被替换成另一首相似但不存在的歌时拒绝
        chosen, _ = dj.resolve_catalog_song(
            [catalog_song("o1", "Lemonade", "米津玄師")], "Lemon", "米津玄師"
        )
        self.assertIsNone(chosen)

    def test_resolve_only_non_original_results(self):
        chosen, reason = dj.resolve_catalog_song(
            [catalog_song("k1", "Lemon (Karaoke)", "米津玄師")], "Lemon", "米津玄師"
        )
        self.assertIsNone(chosen)
        self.assertIn("非原版", reason)

    def test_resolve_accepts_collaboration_artist_containment(self):
        chosen, _ = dj.resolve_catalog_song(
            [catalog_song("o1", "Lemon", "米津玄師 & 菅田将暉")], "Lemon", "米津玄師"
        )
        self.assertEqual(chosen.catalog_id, "o1")

    def test_has_eligible_title_match(self):
        songs = [
            catalog_song("k1", "Black Hole Sun (Karaoke)", "サウンドガーデン"),
            catalog_song("o1", "Black Hole Sun", "サウンドガーデン"),
        ]
        self.assertTrue(dj.has_eligible_title_match(songs, "Black Hole Sun"))
        self.assertFalse(dj.has_eligible_title_match(songs, "Different Song"))
        self.assertFalse(
            dj.has_eligible_title_match(
                [catalog_song("k1", "Black Hole Sun (Karaoke)", "サウンドガーデン")],
                "Black Hole Sun",
            )
        )

    def test_artist_keys_primary_artist(self):
        self.assertIn(
            dj.normalize_match_text("米津玄師"), dj.artist_keys("米津玄師 & 菅田将暉")
        )
        self.assertIn(
            dj.normalize_match_text("Aimer"), dj.artist_keys("Aimer feat. Someone")
        )
        self.assertEqual(dj.artist_keys("Official髭男dism"), {"official髭男dism"})


# ---------------------------------------------------------------------------
# AppleMusicClient（httpx.MockTransport）
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# state.json
# ---------------------------------------------------------------------------


class StateTests(unittest.TestCase):
    def test_blacklist_window_and_ledger_pruning(self):
        today = date(2026, 12, 22)
        state = {
            "version": 1,
            "recommended": {
                "active29": {
                    "catalog_id": "active29",
                    "title": "A",
                    "artist": "X",
                    "recommended_date": "2026-11-23",
                },
                "expired30": {
                    "catalog_id": "expired30",
                    "title": "B",
                    "artist": "Y",
                    "recommended_date": "2026-11-22",
                },
                "today": {
                    "catalog_id": "today",
                    "title": "C",
                    "artist": "Z",
                    "recommended_date": "2026-12-22",
                },
                "bad": {
                    "catalog_id": "bad",
                    "title": "D",
                    "artist": "W",
                    "recommended_date": "oops",
                },
            },
            "history": [],
        }
        active = dj.get_active_recommendations(state, today, 30)
        self.assertEqual({entry.catalog_id for entry in active}, {"active29", "today"})
        removed = dj.prune_recommended_ledger(state, today, 30)
        self.assertEqual(removed, 2)
        self.assertEqual(set(state["recommended"].keys()), {"active29", "today"})

    def test_history_retention_window(self):
        today = date(2026, 12, 22)
        state = {
            "history": [
                {"catalog_id": "keep6", "archived_date": "2026-12-16"},
                {"catalog_id": "drop7", "archived_date": "2026-12-15"},
                {"catalog_id": "drop-old", "archived_date": "2026-12-01"},
                {"catalog_id": "bad-date", "archived_date": "invalid"},
            ]
        }
        expired = dj.prune_history_state(state, today, 7)
        self.assertEqual([e["catalog_id"] for e in state["history"]], ["keep6"])
        self.assertEqual(
            {e["catalog_id"] for e in expired}, {"drop7", "drop-old", "bad-date"}
        )

    def test_save_and_load_state_atomic_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "state.json"
            state = dj.empty_state()
            state["recommended"]["123"] = {
                "catalog_id": "123",
                "title": "夜に駆ける",
                "artist": "YOASOBI",
                "recommended_date": "2026-12-22",
            }
            state["history"].append(
                {"catalog_id": "123", "archived_date": "2026-12-23"}
            )
            dj.save_state(path, state)
            loaded = dj.load_state(path)
            self.assertEqual(loaded, state)
            self.assertEqual(list(Path(td).glob(".state-*.tmp")), [])
            raw = path.read_text(encoding="utf-8")
            self.assertIn("夜に駆ける", raw)  # ensure_ascii=False

    def test_load_state_missing_corrupted_and_invalid(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "state.json"
            self.assertEqual(dj.load_state(path), dj.empty_state())
            path.write_text("{broken", encoding="utf-8")
            with self.assertRaises(dj.DailyDJError):
                dj.load_state(path)
            path.write_text('{"recommended": []}', encoding="utf-8")
            with self.assertRaises(dj.DailyDJError):
                dj.load_state(path)


# ---------------------------------------------------------------------------
# 曲库校验选择
# ---------------------------------------------------------------------------


class SelectValidTracksTests(unittest.TestCase):
    def test_filters_and_rate_limit(self):
        candidate_items = [
            dj.RecommendationCandidate(
                "最近播放的歌", "最近艺人", category="preference"
            ),
            dj.RecommendationCandidate("Lemon", "米津玄師", category="preference"),
            dj.RecommendationCandidate("另一首", "米津玄師", category="preference"),
            dj.RecommendationCandidate(
                "Already Recommended", "Some Artist", category="adjacent"
            ),
            dj.RecommendationCandidate("夜に駆ける", "YOASOBI", category="adjacent"),
            dj.RecommendationCandidate(
                "Lemon", "米津玄師", category="preference"
            ),  # 完全重复候选
            dj.RecommendationCandidate("不存在的新歌", "某人", category="wild"),
            dj.RecommendationCandidate(
                "アイドル", "YOASOBI", category="wild"
            ),  # 同一艺人
            dj.RecommendationCandidate("怪獣の花唄", "Vaundy", category="wild"),
            dj.RecommendationCandidate("群青", "YOASOBI", category="wild"),
        ]
        profile = dj.ListeningProfile(
            recent=[
                dj.ProfileItem("track", "最近播放的歌", "最近艺人", catalog_id="r1")
            ]
        )
        blacklist = dj.ExclusionIndex.from_entries(
            [
                dj.BlacklistEntry(
                    "b1", "Already Recommended", "Some Artist", "2026-12-01"
                )
            ]
        )
        recent = dj.ExclusionIndex.from_profile_items(profile.recent)
        apple = FakeApple(
            profile=profile,
            search_results={
                ("Lemon", "米津玄師"): [
                    catalog_song("101", "Lemon", "米津玄師", "BOOTLEG")
                ],
                ("夜に駆ける", "YOASOBI"): [
                    catalog_song("102", "夜に駆ける", "YOASOBI")
                ],
                ("不存在的新歌", "某人"): [catalog_song("999", "别的歌", "别的艺人")],
                ("怪獣の花唄", "Vaundy"): [
                    catalog_song("103", "怪獣の花唄", "Vaundy"),
                    catalog_song("103b", "怪獣の花唄 (Karaoke)", "Vaundy"),
                ],
            },
        )
        sleeps: list[float] = []
        picks = dj.select_valid_tracks(
            candidate_items,
            apple=apple,  # type: ignore[arg-type]
            daily_track_count=3,
            blacklist=blacklist,
            recent=recent,
            sleep=sleeps.append,
        )
        self.assertEqual([p.catalog_id for p in picks], ["101", "102", "103"])
        self.assertEqual(
            [p.title for p in picks], ["Lemon", "夜に駆ける", "怪獣の花唄"]
        )
        # 实际搜索：Lemon、夜に駆ける、不存在的新歌、怪獣の花唄 = 4 次 -> 3 次 0.25s 间隔
        self.assertEqual(len(apple.search_terms), 4)
        self.assertEqual(sleeps, [0.25, 0.25, 0.25])
        # 同一艺人只保留第一首通过校验的曲目
        self.assertEqual(sum(1 for p in picks if p.artist == "米津玄師"), 1)

    def test_catalog_blacklist_and_recent_hit_after_search(self):
        candidates = [
            dj.RecommendationCandidate("Song A", "Artist A"),
            dj.RecommendationCandidate("Song B", "Artist B"),
            dj.RecommendationCandidate("Song C", "Artist C"),
            dj.RecommendationCandidate("Song D", "Artist D"),
        ]
        apple = FakeApple(
            search_results={
                ("Song A", "Artist A"): [catalog_song("cat-a", "Song A", "Artist A")],
                ("Song B", "Artist B"): [catalog_song("cat-b", "Song B", "Artist B")],
                ("Song C", "Artist C"): [catalog_song("cat-c", "Song C", "Artist C")],
                ("Song D", "Artist D"): [catalog_song("cat-d", "Song D", "Artist D")],
            }
        )
        # LLM 用了别名，候选层没命中；曲库返回的官方名 / catalog_id 命中黑名单与最近播放
        blacklist = dj.ExclusionIndex.from_entries(
            [dj.BlacklistEntry("cat-a", "Song A", "Artist A", "2026-12-01")]
        )
        recent = dj.ExclusionIndex.from_entries(
            [dj.BlacklistEntry("cat-b", "Song B", "Artist B", "2026-12-20")]
        )
        picks = dj.select_valid_tracks(
            candidates,
            apple=apple,  # type: ignore[arg-type]
            daily_track_count=2,
            blacklist=blacklist,
            recent=recent,
            sleep=lambda _: None,
        )
        self.assertEqual([p.catalog_id for p in picks], ["cat-c", "cat-d"])

    def test_canonical_official_names_override_model_text(self):
        # 模型只写了主要艺人，最终入库与写歌单必须采用 Apple Music 曲库返回的官方完整写法
        candidates = [dj.RecommendationCandidate("Lemon", "米津玄師")]
        apple = FakeApple(
            search_results={
                ("Lemon", "米津玄師"): [
                    catalog_song("101", "Lemon", "米津玄師 & 菅田将暉")
                ]
            }
        )
        picks = dj.select_valid_tracks(
            candidates,
            apple=apple,  # type: ignore[arg-type]
            daily_track_count=1,
            blacklist=dj.ExclusionIndex(),
            recent=dj.ExclusionIndex(),
            sleep=lambda _: None,
        )
        self.assertEqual(picks[0].artist, "米津玄師 & 菅田将暉")
        self.assertEqual(picks[0].requested_artist, "米津玄師")

    def test_artist_alias_fallback_for_jp_catalog_names(self):
        candidates = [
            dj.RecommendationCandidate("Black Hole Sun", "Soundgarden"),
            dj.RecommendationCandidate("Retrograde", "James Blake"),
            dj.RecommendationCandidate("Red Room", "Hiatus Kaiyote"),
            dj.RecommendationCandidate("Totally Wrong", "Soundgarden"),
        ]
        apple = FakeApple(
            search_results={
                ("Black Hole Sun", "Soundgarden"): [
                    catalog_song(
                        "sg1", "Black Hole Sun", "サウンドガーデン", "Superunknown"
                    )
                ],
                ("Retrograde", "James Blake"): [
                    catalog_song(
                        "jb1", "Retrograde", "ジェイムス・ブレイク", "Overgrown"
                    )
                ],
                ("Red Room", "Hiatus Kaiyote"): [
                    catalog_song(
                        "hk-remix",
                        "Red Room (Nick Hakim Remix)",
                        "ハイエイタス・カイヨーテ",
                        "Mood Variant (The Remixes)",
                    ),
                    catalog_song(
                        "hk1", "Red Room", "ハイエイタス・カイヨーテ", "Mood Valiant"
                    ),
                ],
                ("Totally Wrong", "Soundgarden"): [
                    catalog_song("x1", "Another Song", "サウンドガーデン")
                ],
            }
        )
        apple.artist_aliases = {
            "soundgarden": "サウンドガーデン",
            "jamesblake": "ジェイムス・ブレイク",
            "hiatuskaiyote": "ハイエイタス・カイヨーテ",
        }
        sleeps: list[float] = []
        picks = dj.select_valid_tracks(
            candidates,
            apple=apple,  # type: ignore[arg-type]
            daily_track_count=3,
            blacklist=dj.ExclusionIndex(),
            recent=dj.ExclusionIndex(),
            sleep=sleeps.append,
        )
        self.assertEqual([p.catalog_id for p in picks], ["sg1", "jb1", "hk1"])
        self.assertEqual(picks[0].artist, "サウンドガーデン")
        self.assertEqual(picks[0].requested_artist, "Soundgarden")
        # 艺人搜索仅对“歌名匹配但艺人名不匹配”的候选触发；Totally Wrong 无歌名匹配，不查艺人
        self.assertEqual(
            apple.artist_terms, ["Soundgarden", "James Blake", "Hiatus Kaiyote"]
        )
        # 共 6 次 catalog 请求（3 次歌曲 + 3 次艺人别名）→ 5 次 0.25s 间隔
        self.assertEqual(sleeps, [0.25] * 5)

    def test_insufficient_valid_tracks_raises(self):
        candidates = [dj.RecommendationCandidate("Ghost", "Nobody")]
        apple = FakeApple(search_results={("*", "*"): []})
        with self.assertRaises(dj.DailyDJError) as ctx:
            dj.select_valid_tracks(
                candidates,
                apple=apple,  # type: ignore[arg-type]
                daily_track_count=2,
                blacklist=dj.ExclusionIndex(),
                recent=dj.ExclusionIndex(),
                sleep=lambda _: None,
            )
        self.assertIn("少于目标", str(ctx.exception))

        candidates_ok = [
            dj.RecommendationCandidate("Song A", "Artist A"),
            dj.RecommendationCandidate("Ghost", "Nobody"),
        ]
        apple2 = FakeApple(
            search_results={
                ("Song A", "Artist A"): [catalog_song("cat-a", "Song A", "Artist A")]
            }
        )
        with self.assertRaises(dj.DailyDJError) as ctx:
            dj.select_valid_tracks(
                candidates_ok,
                apple=apple2,  # type: ignore[arg-type]
                daily_track_count=2,
                blacklist=dj.ExclusionIndex(),
                recent=dj.ExclusionIndex(),
                sleep=lambda _: None,
            )
        self.assertIn("仅得到 1 首", str(ctx.exception))


# ---------------------------------------------------------------------------
# 端到端流水线（假 Apple + 假 LLM）
# ---------------------------------------------------------------------------


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name)
        self.today = date(2026, 12, 22)

    def _search_map(self):
        return {
            ("Lemon", "米津玄師"): [
                catalog_song("201", "Lemon", "米津玄師", "BOOTLEG")
            ],
            ("夜に駆ける", "YOASOBI"): [
                catalog_song("202", "夜に駆ける", "YOASOBI", "THE BOOK")
            ],
            ("怪獣の花唄", "Vaundy"): [catalog_song("203", "怪獣の花唄", "Vaundy")],
        }

    def test_dry_run_prints_result_and_changes_nothing(self):
        state_path = self.tmp_path / "state.json"
        initial_state = {
            "version": 1,
            "recommended": {
                "old": {
                    "catalog_id": "old",
                    "title": "旧歌",
                    "artist": "旧人",
                    "recommended_date": "2026-12-01",
                }
            },
            "history": [],
            "last_run": None,
        }
        dj.save_state(state_path, initial_state)
        before = state_path.read_bytes()
        today_tracks = [lib_track("i.1", "101", "昨日之歌", "昨日艺人")]
        apple = FakeApple(
            search_results=self._search_map(),
            today_tracks=today_tracks,
            history_tracks=[lib_track("i.9", "901", "历史", "艺人")],
        )
        llm = FakeLLM(
            llm_payload(
                [
                    ("Lemon", "米津玄師", "preference"),
                    ("夜に駆ける", "YOASOBI", "adjacent"),
                    ("怪獣の花唄", "Vaundy", "wild"),
                ],
                theme="清晨微光",
                intro="从熟悉到惊喜的清晨序曲",
            )
        )
        cfg = make_config(self.tmp_path, dry_run=True)
        printed: list[str] = []
        code = dj.run_pipeline(
            cfg,
            apple,  # type: ignore[arg-type]
            llm,  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
            printer=printed.append,
        )
        self.assertEqual(code, 0)
        output = "\n".join(printed)
        self.assertIn("DRY RUN", output)
        self.assertIn("清晨微光", output)
        self.assertIn("Lemon — 米津玄師", output)
        self.assertIn("夜に駆ける — YOASOBI", output)
        self.assertIn("[2026-12-22] 清晨微光 — 从熟悉到惊喜的清晨序曲", output)
        # 反馈扫描只读取今日歌单，未修改任何歌单，未写 state.json
        self.assertEqual(apple.event_names(), ["get_tracks"])
        self.assertEqual(apple.playlists["today"], today_tracks)
        self.assertEqual(state_path.read_bytes(), before)
        # 黑名单旧歌出现在 prompt 里
        self.assertIn("旧歌 — 旧人", llm.calls[0][1])
        # 20+10 规则受 daily_track_count 控制：这里目标 2 -> 请求 12 首
        self.assertIn("12 首候选", llm.calls[0][1])
        self.assertIn("JSON", llm.calls[0][0])
        self.assertIn("JSON", llm.calls[0][1])

    def test_full_roll_archive_cleanup_clear_add_patch_state(self):
        state_path = self.tmp_path / "state.json"
        seeded_state = {
            "version": 1,
            "recommended": {
                # 31 天前：应从黑名单清理
                "900": {
                    "catalog_id": "900",
                    "title": "很老的歌",
                    "artist": "老艺人",
                    "recommended_date": "2026-11-21",
                },
                # 10 天前：仍在 30 天黑名单内，保留
                "800": {
                    "catalog_id": "800",
                    "title": "十天前",
                    "artist": "某艺人",
                    "recommended_date": "2026-12-12",
                },
                # 昨日今日歌单中的曲目
                "101": {
                    "catalog_id": "101",
                    "title": "昨日一",
                    "artist": "A",
                    "recommended_date": "2026-12-21",
                },
                "102": {
                    "catalog_id": "102",
                    "title": "昨日二",
                    "artist": "B",
                    "recommended_date": "2026-12-21",
                },
            },
            "history": [
                # 8 天前归档：超期，应删除 state 记录与历史歌单曲目
                {
                    "catalog_id": "900",
                    "title": "很老的歌",
                    "artist": "老艺人",
                    "archived_date": "2026-12-14",
                },
                # 6 天前归档：保留
                {
                    "catalog_id": "901",
                    "title": "历史保留",
                    "artist": "C",
                    "archived_date": "2026-12-16",
                },
            ],
            "last_run": {"date": "2026-12-21"},
        }
        dj.save_state(state_path, seeded_state)
        yesterday = [
            lib_track("i.101", "101", "昨日一", "A"),
            lib_track("i.102", "102", "昨日二", "B"),
            lib_track("i.102dup", "102", "昨日二", "B"),  # 重复昨日曲，不重复归档
        ]
        history_existing = [
            lib_track("i.900", "900", "很老的歌", "老艺人"),
            lib_track("i.901", "901", "历史保留", "C"),
        ]
        apple = FakeApple(
            search_results=self._search_map(),
            today_tracks=yesterday,
            history_tracks=history_existing,
        )
        llm = FakeLLM(
            llm_payload(
                [
                    ("Lemon", "米津玄師", "preference"),
                    ("夜に駆ける", "YOASOBI", "adjacent"),
                    ("怪獣の花唄", "Vaundy", "wild"),
                ],
                theme="清晨微光",
                intro="从熟悉到惊喜的清晨序曲",
            )
        )
        cfg = make_config(self.tmp_path, dry_run=False)
        code = dj.run_pipeline(
            cfg,
            apple,  # type: ignore[arg-type]
            llm,  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
            printer=lambda _: None,
        )
        self.assertEqual(code, 0)

        names = apple.event_names()
        self.assertEqual(
            names,
            [
                "get_tracks",  # 反馈扫描：只读今日歌单当前曲目
                "get_tracks",  # prepare：读取今日歌单作为更新计划的原始快照
                "get_tracks",  # apply：读取历史歌单用于归档去重
                "add",  # 归档计划中保存的旧歌快照到历史歌单
                "get_tracks",  # 归档追加后回读确认
                "get_tracks",  # 重新读取历史歌单获取 library-song ID
                "remove",  # 删除历史歌单超期曲目
                "get_tracks",  # 追加前读取今日歌单
                "add",  # 先写入今日新歌
                "get_tracks",  # 追加后回读确认
                "remove",  # 确认齐全后才移除今日歌单旧曲目
                "get_tracks",  # 移除后回读确认
                "patch",  # 更新歌单简介
            ],
        )
        archive_add = next(
            e for e in apple.events if e[0] == "add" and e[1] == "history"
        )
        self.assertEqual(archive_add[2], ["101", "102"])
        history_delete = next(
            e for e in apple.events if e[0] == "remove" and e[1] == "history"
        )
        self.assertEqual(history_delete[2], ["i.900"])
        today_delete = next(
            e for e in apple.events if e[0] == "remove" and e[1] == "today"
        )
        self.assertEqual(today_delete[2], ["i.101", "i.102", "i.102dup"])
        today_add = next(e for e in apple.events if e[0] == "add" and e[1] == "today")
        self.assertEqual(today_add[2], ["201", "202"])
        patch = next(e for e in apple.events if e[0] == "patch")
        self.assertEqual(patch[1], "today")
        self.assertEqual(patch[2], "[2026-12-22] 清晨微光 — 从熟悉到惊喜的清晨序曲")
        self.assertEqual(apple.description, patch[2])

        # 顺序约束：先归档/清理历史，再追加今日新歌并回读，确认后才移除旧歌，最后 PATCH
        idx_archive = names.index("add")
        idx_history_remove = names.index("remove")
        idx_today_add = names.index("add", idx_archive + 1)
        idx_today_remove = names.index("remove", idx_history_remove + 1)
        idx_patch = names.index("patch")
        self.assertLess(idx_archive, idx_history_remove)
        self.assertLess(idx_history_remove, idx_today_add)
        self.assertLess(idx_today_add, idx_today_remove)
        self.assertLess(idx_today_remove, idx_patch)

        final_state = json.loads(state_path.read_text(encoding="utf-8"))
        # 历史记录：旧 900 被清掉，901 保留，101/102 归档日期为今天
        history_by_id = {entry["catalog_id"]: entry for entry in final_state["history"]}
        self.assertNotIn("900", history_by_id)
        self.assertEqual(set(history_by_id), {"901", "101", "102"})
        self.assertEqual(history_by_id["101"]["archived_date"], "2026-12-22")
        self.assertEqual(history_by_id["102"]["archived_date"], "2026-12-22")
        self.assertEqual(history_by_id["101"]["recommended_date"], "2026-12-21")
        # 黑名单：900 过期清理，800 保留，101/102 保留，201/202 新增
        self.assertEqual(
            set(final_state["recommended"]), {"800", "101", "102", "201", "202"}
        )
        self.assertEqual(
            final_state["recommended"]["201"]["recommended_date"], "2026-12-22"
        )
        self.assertEqual(final_state["last_run"]["date"], "2026-12-22")
        self.assertEqual(final_state["last_run"]["track_count"], 2)
        self.assertEqual(
            final_state["last_run"]["playlist_description"],
            "[2026-12-22] 清晨微光 — 从熟悉到惊喜的清晨序曲",
        )

    def test_insufficient_valid_tracks_aborts_before_any_playlist_change(self):
        state_path = self.tmp_path / "state.json"
        seeded = {
            "version": 1,
            "recommended": {},
            "history": [],
            "last_run": {"date": "2026-12-21"},
        }
        dj.save_state(state_path, seeded)
        before = state_path.read_bytes()
        yesterday = [lib_track("i.1", "101")]
        apple = FakeApple(
            search_results=self._search_map(),
            today_tracks=yesterday,
            history_tracks=[lib_track("i.9", "901")],
        )
        # 目标 3 首，仅 2 首候选，且其中 1 首曲库查不到
        llm = FakeLLM(
            llm_payload(
                [
                    ("Lemon", "米津玄師", "preference"),
                    ("完全不存在", "无人", "adjacent"),
                ]
            )
        )
        cfg = make_config(self.tmp_path, daily_track_count=3)
        with self.assertRaises(dj.DailyDJError) as ctx:
            dj.run_pipeline(
                cfg,
                apple,  # type: ignore[arg-type]
                llm,  # type: ignore[arg-type]
                today=self.today,
                sleep=lambda _: None,
                printer=lambda _: None,
            )
        self.assertIn("未修改任何歌单", str(ctx.exception))
        self.assertEqual(apple.event_names(), ["get_tracks"])
        self.assertEqual(apple.playlists["today"], yesterday)
        self.assertEqual(state_path.read_bytes(), before)

    def test_failed_catalog_validation_aborts_before_mutation(self):
        # 候选数量够（>=目标），但曲库校验后不足
        apple = FakeApple(
            search_results=self._search_map(), today_tracks=[lib_track("i.1", "101")]
        )
        llm = FakeLLM(
            llm_payload(
                [
                    ("Lemon", "米津玄師", "preference"),
                    ("完全不存在", "无人", "adjacent"),
                    ("查无此歌", "某人", "wild"),
                ]
            )
        )
        cfg = make_config(self.tmp_path, daily_track_count=2)
        with self.assertRaises(dj.DailyDJError) as ctx:
            dj.run_pipeline(
                cfg,
                apple,  # type: ignore[arg-type]
                llm,  # type: ignore[arg-type]
                today=self.today,
                sleep=lambda _: None,
                printer=lambda _: None,
            )
        self.assertIn("仅得到 1 首", str(ctx.exception))
        self.assertEqual(apple.event_names(), ["get_tracks"])
        self.assertEqual(apple.playlists["today"], [lib_track("i.1", "101")])
        self.assertFalse((self.tmp_path / "state.json").exists())

    def test_patch_failure_keeps_pending_plan_and_resume_succeeds(self):
        state_path = self.tmp_path / "state.json"
        dj.save_state(
            state_path,
            {
                "version": 1,
                "recommended": {},
                "history": [],
                "last_run": {"date": "2026-12-21"},
            },
        )
        apple = FakeApple(
            search_results=self._search_map(),
            today_tracks=[lib_track("i.1", "101")],
            history_tracks=[],
        )
        apple.fail_on = "patch"
        payload = llm_payload(
            [
                ("Lemon", "米津玄師", "preference"),
                ("夜に駆ける", "YOASOBI", "adjacent"),
            ]
        )
        llm = FakeLLM(payload)
        cfg = make_config(self.tmp_path, daily_track_count=2)
        with self.assertRaises(dj.PlanApplyError):
            dj.run_pipeline(
                cfg,
                apple,  # type: ignore[arg-type]
                llm,  # type: ignore[arg-type]
                today=self.today,
                sleep=lambda _: None,
                printer=lambda _: None,
            )
        # 计划已在 Apple 写入前落盘，且 Apple 写入/回读已完成、简介失败时仍保持 pending
        pending_state = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertIsNotNone(pending_state["pending_update"])
        self.assertEqual(
            [t.catalog_id for t in apple.playlists["today"]], ["201", "202"]
        )
        # 修复故障后同日默认续跑原计划（不再调用 LLM）
        apple.fail_on = None
        code = dj.run_pipeline(
            cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(dj.LLMError("不应重新选歌")),  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
            printer=lambda _: None,
        )
        self.assertEqual(code, 0)
        final_state = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertIsNone(final_state["pending_update"])
        self.assertEqual(final_state["last_completed_update"]["date"], "2026-12-22")
        self.assertEqual(apple.description, "[2026-12-22] 冬日暖阳 — 十首适合清晨的歌")

    def test_second_run_next_day_archives_previous_and_honors_blacklist(self):
        state_path = self.tmp_path / "state.json"
        cfg = make_config(self.tmp_path, daily_track_count=2)
        search_map = self._search_map()
        # 第 1 天
        apple1 = FakeApple(
            search_results=search_map, today_tracks=[], history_tracks=[]
        )
        llm1 = FakeLLM(
            llm_payload(
                [
                    ("Lemon", "米津玄師", "preference"),
                    ("夜に駆ける", "YOASOBI", "adjacent"),
                ],
                theme="第一天",
                intro="第一天的简介",
            )
        )
        dj.run_pipeline(
            cfg,
            apple1,
            llm1,
            today=date(2026, 12, 22),
            sleep=lambda _: None,
            printer=lambda _: None,  # type: ignore[arg-type]
        )
        self.assertEqual(
            [t.catalog_id for t in apple1.playlists["today"]], ["201", "202"]
        )
        self.assertEqual(apple1.playlists["history"], [])
        self.assertEqual(apple1.description, "[2026-12-22] 第一天 — 第一天的简介")

        # 第 2 天：沿用第 1 天的歌单内容，模型若再推旧歌会被过滤，必须推新歌
        apple2 = FakeApple(
            search_results={
                **search_map,
                ("怪獣の花唄", "Vaundy"): [catalog_song("203", "怪獣の花唄", "Vaundy")],
                ("新歌", "新艺人"): [catalog_song("204", "新歌", "新艺人")],
            },
            today_tracks=apple1.playlists["today"],
            history_tracks=[],
        )
        # 故意把昨日两首放进候选，验证黑名单/同艺人/曲库去重和补位
        llm2 = FakeLLM(
            llm_payload(
                [
                    ("Lemon", "米津玄師", "preference"),
                    ("夜に駆ける", "YOASOBI", "preference"),
                    ("怪獣の花唄", "Vaundy", "adjacent"),
                    ("新歌", "新艺人", "wild"),
                ],
                theme="第二天",
                intro="第二天的简介",
            )
        )
        dj.run_pipeline(
            cfg,
            apple2,
            llm2,
            today=date(2026, 12, 23),
            sleep=lambda _: None,
            printer=lambda _: None,  # type: ignore[arg-type]
        )
        # 第 2 天 prompt 中必须包含第 1 天的黑名单
        self.assertIn("Lemon — 米津玄師", llm2.calls[0][1])
        self.assertIn("夜に駆ける — YOASOBI", llm2.calls[0][1])
        # 昨日曲目 201/202 被归档到历史歌单，今日换成 203/204
        self.assertEqual(
            [t.catalog_id for t in apple2.playlists["history"]], ["201", "202"]
        )
        self.assertEqual(
            [t.catalog_id for t in apple2.playlists["today"]], ["203", "204"]
        )
        final_state = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(
            {e["catalog_id"] for e in final_state["history"]}, {"201", "202"}
        )
        self.assertTrue(
            all(e["archived_date"] == "2026-12-23" for e in final_state["history"])
        )
        self.assertEqual(set(final_state["recommended"]), {"201", "202", "203", "204"})

    def test_archive_dedupe_against_existing_history_and_missing_state(self):
        state = dj.empty_state()
        apple = FakeApple(history_tracks=[lib_track("i.h101", "101")])
        stats = dj.archive_yesterday_tracks(
            apple,  # type: ignore[arg-type]
            state,
            yesterday_tracks=[
                lib_track("i.t101", "101"),
                lib_track("i.t102", "102"),
                lib_track("i.t102b", "102"),
            ],
            existing_history_tracks=apple.playlists["history"],
            history_playlist_id="history",
            today=self.today,
        )
        self.assertEqual(stats, {"archived": 1, "skipped": 2, "missing_catalog": 0})
        self.assertEqual([e[2] for e in apple.events if e[0] == "add"], [["102"]])
        # 101 已在历史歌单但 state 缺失：补记一条归档日期为今天的记录
        self.assertEqual({e["catalog_id"] for e in state["history"]}, {"101", "102"})
        self.assertTrue(
            all(e["archived_date"] == "2026-12-22" for e in state["history"])
        )


# ---------------------------------------------------------------------------
# 仓库配置文件静态检查
# ---------------------------------------------------------------------------
