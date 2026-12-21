"""流水线级增量测试：dry-run 反馈/画像展示、正式运行兼容旧字段与过滤。"""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from test_daily_dj import (
    FakeApple,
    FakeLLM,
    catalog_song,
    lib_track,
    llm_payload,
    make_config,
)

import daily_dj as dj


class PipelineUpgradeTests(unittest.TestCase):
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

    def test_dry_run_runs_feedback_library_and_profile_update_without_writing_state(
        self,
    ):
        state_path = self.tmp_path / "state.json"
        seeded = {
            "version": 1,
            "recommended": {
                "101": {
                    "catalog_id": "101",
                    "title": "被滑删收藏",
                    "artist": "A1",
                    "recommended_date": "2026-12-21",
                },
                "102": {
                    "catalog_id": "102",
                    "title": "留着",
                    "artist": "A2",
                    "recommended_date": "2026-12-21",
                },
            },
            "history": [],
            "last_today_tracks": [
                {
                    "catalog_id": "101",
                    "title": "被滑删收藏",
                    "artist": "A1",
                    "date": "2026-12-21",
                },
                {
                    "catalog_id": "102",
                    "title": "留着",
                    "artist": "A2",
                    "date": "2026-12-21",
                },
            ],
            # 已有 4 条历史反馈（未压缩）；本次扫描 +1 后达到 5 条，触发首次画像压缩
            "feedback_log": [
                {
                    "catalog_id": f"old{i}",
                    "title": f"旧反馈{i}",
                    "artist": "旧人",
                    "signal": "like" if i % 2 else "dislike",
                    "reasons": ["favorited" if i % 2 else "disliked"],
                    "updated_at": "2026-12-10",
                }
                for i in range(1, 5)
            ],
            "taste_profile": {
                "summary": "",
                "updated_at": "",
                "processed_feedback_count": 0,
            },
        }
        dj.save_state(state_path, seeded)
        before = state_path.read_bytes()
        today_tracks = [lib_track("i.102", "102", "留着", "A2")]
        apple = FakeApple(
            search_results=self._search_map(),
            today_tracks=today_tracks,
            history_tracks=[],
        )
        apple.rating_values = {"101": 1}  # 被滑删但点了星标 -> like，覆盖滑删
        apple.recently_added = [
            dj.RecentLibraryAdd("album-1", "New Album", "New Artist", kind="album"),
        ]
        apple.library_presence = {"album-1": True}
        profile_summary = "偏爱都市律动与真实器乐，排斥过度甜腻的唱腔。"
        rec_payload = llm_payload(
            [
                ("Lemon", "米津玄師", "preference"),
                ("夜に駆ける", "YOASOBI", "adjacent"),
            ],
            theme="冬夜测试",
            intro="用于验证反馈闭环的试跑",
        )
        llm = FakeLLM(payloads=[{"summary": profile_summary}, rec_payload])
        cfg = make_config(self.tmp_path, dry_run=True, daily_track_count=2)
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
        self.assertIn("[反馈扫描]", output)
        self.assertIn("正反馈 like（1 首）", output)
        self.assertIn("被滑删收藏 — A1（星标收藏、从今日歌单滑删）", output)
        self.assertIn("[资料库近期新增]", output)
        self.assertIn("[专辑] New Album — New Artist", output)
        self.assertIn("[动态品味画像]", output)
        self.assertIn("已触发并更新", output)
        self.assertIn(profile_summary, output)
        self.assertIn("[今日拟推荐歌单]", output)
        self.assertIn("冬夜测试", output)
        # 两次 LLM 调用：先画像压缩，再选歌
        self.assertEqual(len(llm.calls), 2)
        self.assertIn("音乐心理侧写师", llm.calls[0][0])
        self.assertIn("200 字", llm.calls[0][0])
        select_prompt = llm.calls[1][1]
        for section in (
            "【长期音乐品味画像】",
            "【近期强正反馈（星标/入库）】",
            "【资料库近期新欢】",
            "【明确雷区（减少推荐/滑删）】",
            "【最近播放（必须全部排除）】",
        ):
            self.assertIn(section, select_prompt)
        self.assertIn(profile_summary, select_prompt)
        self.assertIn("被滑删收藏 — A1（星标收藏、从今日歌单滑删）", select_prompt)
        self.assertIn("[专辑] New Album — New Artist", select_prompt)
        # dry-run 只读：不写 state.json、不改歌单
        self.assertEqual(apple.event_names(), ["get_tracks"])
        self.assertEqual(apple.playlists["today"], today_tracks)
        self.assertEqual(state_path.read_bytes(), before)

    def test_dry_run_prints_guard_and_omits_empty_prompt_sections(self):
        state_path = self.tmp_path / "state.json"
        seeded = {
            "version": 1,
            "recommended": {},
            "history": [],
            "last_today_tracks": [
                {
                    "catalog_id": str(i),
                    "title": chr(64 + i),
                    "artist": f"Artist {i}",
                    "date": "2026-12-21",
                }
                for i in range(1, 7)
            ],
            "feedback_log": [],
            "taste_profile": {
                "summary": "",
                "updated_at": "",
                "processed_feedback_count": 0,
            },
        }
        dj.save_state(state_path, seeded)
        before = state_path.read_bytes()
        # 只剩 1 首 -> 5/6=83% 消失，触发防误判保护
        apple = FakeApple(
            search_results=self._search_map(),
            today_tracks=[lib_track("i.6", "6")],
        )
        llm = FakeLLM(
            llm_payload(
                [
                    ("Lemon", "米津玄師", "preference"),
                    ("夜に駆ける", "YOASOBI", "adjacent"),
                ],
                theme="无反馈日",
                intro="干净 Prompt 验证",
            )
        )
        cfg = make_config(self.tmp_path, dry_run=True, daily_track_count=2)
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
        self.assertIn("防误判保护触发", output)
        self.assertIn("负反馈 dislike：无", output)
        self.assertIn("未触发压缩", output)
        self.assertEqual(len(llm.calls), 1)
        prompt = llm.calls[0][1]
        for section in (
            "【长期音乐品味画像】",
            "【近期强正反馈（星标/入库）】",
            "【资料库近期新欢】",
            "【明确雷区（减少推荐/滑删）】",
        ):
            self.assertNotIn(section, prompt)
        self.assertEqual(apple.event_names(), ["get_tracks"])
        self.assertEqual(state_path.read_bytes(), before)

    def test_formal_run_preserves_legacy_fields_and_filters_permanent_and_library(self):
        state_path = self.tmp_path / "state.json"
        seeded = {
            "version": 1,
            "recommended": {
                "101": {
                    "catalog_id": "101",
                    "title": "昨日一",
                    "artist": "A",
                    "recommended_date": "2026-12-21",
                },
            },
            "history": [],
            "history_pool": [
                {"catalog_id": "legacy-pool", "archived_date": "2026-12-01"}
            ],
            "recent_recommended": ["legacy-recent"],
            "last_today_tracks": [
                {
                    "catalog_id": "101",
                    "title": "昨日一",
                    "artist": "A",
                    "date": "2026-12-21",
                }
            ],
            "permanent_blacklist": ["perm-id"],
            "feedback_log": [
                {
                    "catalog_id": "perm-id",
                    "title": "永久雷曲",
                    "artist": "雷艺人",
                    "signal": "dislike",
                    "reasons": ["removed_from_today"],
                    "updated_at": "2026-12-20",
                }
            ],
            "recent_library_adds": [],
            "taste_profile": {
                "summary": "偏爱护城摇滚",
                "updated_at": "2026-12-20",
                "processed_feedback_count": 1,
            },
        }
        dj.save_state(state_path, seeded)
        apple = FakeApple(
            search_results={
                **self._search_map(),
                ("永久雷曲", "雷艺人"): [catalog_song("perm-id", "永久雷曲", "雷艺人")],
                ("刚入库的歌", "某艺人"): [
                    catalog_song("lib-just-added", "刚入库的歌", "某艺人")
                ],
            },
            today_tracks=[lib_track("i.101", "101", "昨日一", "A")],
            history_tracks=[],
        )
        # 由 refresh_library_adds 观察并复查看起来仍在库的刚入库歌曲
        apple.recently_added = [
            dj.RecentLibraryAdd("lib-just-added", "刚入库的歌", "某艺人", kind="song")
        ]
        apple.library_presence = {
            "perm-id": False,
            "lib-just-added": True,
            "101": False,
        }
        llm = FakeLLM(
            llm_payload(
                [
                    ("永久雷曲", "雷艺人", "preference"),
                    ("刚入库的歌", "某艺人", "preference"),
                    ("Lemon", "米津玄師", "preference"),
                    ("夜に駆ける", "YOASOBI", "adjacent"),
                ],
                theme="正式升级",
                intro="验证黑名单与资料库过滤",
            )
        )
        cfg = make_config(self.tmp_path, daily_track_count=2)
        code = dj.run_pipeline(
            cfg,
            apple,  # type: ignore[arg-type]
            llm,  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
            printer=lambda _: None,
        )
        self.assertEqual(code, 0)
        # 两首过滤后仍从候选中补齐 201/202
        self.assertEqual(
            [t.catalog_id for t in apple.playlists["today"][-2:]], ["201", "202"]
        )
        # 永久黑名单按指纹预过滤（不搜索），刚入库曲目按 catalog_id 跳过
        self.assertEqual(
            apple.search_terms,
            [
                ("刚入库的歌", "某艺人"),
                ("Lemon", "米津玄師"),
                ("夜に駆ける", "YOASOBI"),
            ],
        )
        final_state = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(final_state["history_pool"], seeded["history_pool"])
        self.assertEqual(
            final_state["recent_recommended"], seeded["recent_recommended"]
        )
        self.assertEqual(final_state["permanent_blacklist"], ["perm-id"])
        self.assertEqual(
            final_state["last_today_tracks"],
            [
                {
                    "catalog_id": "201",
                    "title": "Lemon",
                    "artist": "米津玄師",
                    "date": "2026-12-22",
                },
                {
                    "catalog_id": "202",
                    "title": "夜に駆ける",
                    "artist": "YOASOBI",
                    "date": "2026-12-22",
                },
            ],
        )
        # 已入库曲目被记录进最近新增缓存，但没有被拉黑
        self.assertIn(
            "lib-just-added",
            {x["catalog_id"] for x in final_state["recent_library_adds"]},
        )
        self.assertEqual(final_state["taste_profile"]["summary"], "偏爱护城摇滚")
        self.assertEqual(final_state["taste_profile"]["processed_feedback_count"], 1)
        # 101 昨日曲目被归档，101 本身仍在最近 7 天推荐里且仍在库？不在库则无反馈
        self.assertEqual(final_state["last_run"]["track_count"], 2)

    def test_all_new_reads_and_profile_failure_do_not_block_daily_update(self):
        """所有新增接口 + 画像压缩都抛异常时，每日选歌/写歌单仍应成功。"""
        state_path = self.tmp_path / "state.json"
        seeded = {
            "version": 1,
            "recommended": {},
            "history": [],
            "last_today_tracks": [
                {"catalog_id": "1", "title": "A", "artist": "X", "date": "2026-12-21"}
            ],
            "feedback_log": [
                {
                    "catalog_id": f"old{i}",
                    "title": f"旧{i}",
                    "artist": "旧人",
                    "signal": "dislike" if i % 2 == 0 else "like",
                    "reasons": ["disliked" if i % 2 == 0 else "favorited"],
                    "updated_at": "2026-12-10",
                }
                for i in range(1, 6)
            ],
            "taste_profile": {
                "summary": "旧画像仍可用",
                "updated_at": "2026-12-01",
                "processed_feedback_count": 0,
            },
        }
        dj.save_state(state_path, seeded)
        apple = FakeApple(
            search_results=self._search_map(),
            today_tracks=[lib_track("i.1", "1", "A", "X")],
            history_tracks=[],
        )
        apple.rating_error = dj.AppleMusicError("ratings 500")
        apple.library_presence_errors["songs"] = dj.AppleMusicError("relate 500")
        apple.recently_added_error = dj.AppleMusicError("recently-added 500")
        llm = FakeLLM(
            payloads=[
                dj.LLMError("画像总结 503"),  # 首次画像压缩失败
                llm_payload(
                    [
                        ("Lemon", "米津玄師", "preference"),
                        ("夜に駆ける", "YOASOBI", "adjacent"),
                    ],
                    theme="降级仍可用",
                    intro="新增接口全挂也能更新",
                ),
            ]
        )
        cfg = make_config(self.tmp_path, daily_track_count=2)
        code = dj.run_pipeline(
            cfg,
            apple,  # type: ignore[arg-type]
            llm,  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
            printer=lambda _: None,
        )
        self.assertEqual(code, 0)
        self.assertEqual(len(llm.calls), 2)
        # 旧画像仍注入选歌 Prompt
        self.assertIn("【长期音乐品味画像】", llm.calls[1][1])
        self.assertIn("旧画像仍可用", llm.calls[1][1])
        final_state = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(final_state["last_run"]["theme"], "降级仍可用")
        self.assertEqual(
            final_state["taste_profile"],
            {
                "summary": "旧画像仍可用",
                "updated_at": "2026-12-01",
                "processed_feedback_count": 0,
            },
        )
        self.assertEqual(final_state["permanent_blacklist"], [])
        # 1 仅滑删但查询接口失败 -> 不误拉黑；旧 feedback_log 仅补上 change_seq，不刷新日期
        self.assertEqual(
            [
                {k: v for k, v in entry.items() if k != "change_seq"}
                for entry in final_state["feedback_log"]
            ],
            seeded["feedback_log"],
        )
        self.assertEqual(
            [entry["change_seq"] for entry in final_state["feedback_log"]],
            [1, 2, 3, 4, 5],
        )


if __name__ == "__main__":
    unittest.main()
