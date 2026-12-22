"""P0 可恢复更新 + P1 反馈/画像/最终选歌比例的离线回归测试。"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from typing import Any
from unittest import mock

from test_daily_dj import (
    FakeApple,
    FakeLLM,
    catalog_song,
    lib_track,
    llm_payload,
    make_config,
)

import daily_dj as dj


def _pipeline_search_map() -> dict[Any, Any]:
    return {
        ("Lemon", "米津玄師"): [catalog_song("201", "Lemon", "米津玄師", "BOOTLEG")],
        ("夜に駆ける", "YOASOBI"): [
            catalog_song("202", "夜に駆ける", "YOASOBI", "THE BOOK")
        ],
        ("怪獣の花唄", "Vaundy"): [catalog_song("203", "怪獣の花唄", "Vaundy")],
        ("新曲A", "新艺人A"): [catalog_song("204", "新曲A", "新艺人A")],
        ("新曲B", "新艺人B"): [catalog_song("205", "新曲B", "新艺人B")],
    }


def _pipeline_payload(
    theme: str = "清晨微光", intro: str = "从熟悉到惊喜的清晨序曲"
) -> dict[str, Any]:
    return llm_payload(
        [
            ("Lemon", "米津玄師", "preference"),
            ("夜に駆ける", "YOASOBI", "adjacent"),
        ],
        theme=theme,
        intro=intro,
    )


class PlanStateHelpersTests(unittest.TestCase):
    def test_old_state_defaults_for_plan_and_feedback_source_fields(self):
        legacy = {
            "version": 1,
            "recommended": {},
            "history": [],
            "last_run": {"date": "2026-12-20"},
            "permanent_blacklist": ["legacy-blocked"],
        }
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "state.json"
            path.write_text(json.dumps(legacy), encoding="utf-8")
            state = dj.load_state(path)
        self.assertIsNone(state["pending_update"])
        self.assertIsNone(state["last_completed_update"])
        self.assertEqual(state["permanent_blacklist_sources"], {})
        # 旧黑名单没有来源记录，后续不会因星标被错误解除
        self.assertEqual(state["permanent_blacklist"], ["legacy-blocked"])

    def test_corrupted_pending_update_blocks_instead_of_overwriting(self):
        raw = {
            "version": 1,
            "recommended": {},
            "history": [],
            "pending_update": {"date": "bad-date", "target_tracks": []},
        }
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "state.json"
            path.write_text(json.dumps(raw), encoding="utf-8")
            with self.assertRaises(dj.DailyDJError):
                dj.load_state(path)


class ResumablePlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name)
        self.state_path = self.tmp_path / "state.json"
        self.today = date(2026, 12, 22)
        dj.save_state(
            self.state_path,
            {
                "version": 1,
                "recommended": {},
                "history": [],
                "last_run": {"date": "2026-12-21"},
            },
        )

    def _apple(self, today_tracks=None, history_tracks=None) -> FakeApple:
        return FakeApple(
            search_results=_pipeline_search_map(),
            today_tracks=today_tracks if today_tracks is not None else [],
            history_tracks=history_tracks if history_tracks is not None else [],
        )

    def test_append_failure_keeps_old_tracks_then_same_day_resume_completes(self):
        old_tracks = [
            lib_track("i.1", "101", "旧歌1", "旧艺人1"),
            lib_track("i.2", "102", "旧歌2", "旧艺人2"),
        ]
        apple = self._apple(today_tracks=old_tracks)
        # 服务端明确拒绝（4xx，确认未写入）3 次：清除未写入意图，同日续跑可以安全重新发起
        apple.add_behaviors = [("today", "confirmed_not_written")] * 3
        cfg = make_config(self.tmp_path, daily_track_count=2)
        with self.assertRaises(dj.PlanApplyError):
            dj.run_pipeline(
                cfg,
                apple,  # type: ignore[arg-type]
                FakeLLM(_pipeline_payload()),  # type: ignore[arg-type]
                today=self.today,
                sleep=lambda _: None,
                printer=lambda _: None,
            )
        # 追加失败：旧歌仍在今日歌单里，绝不能出现空歌单
        self.assertEqual(
            [t.catalog_id for t in apple.playlists["today"]], ["101", "102"]
        )
        no_today_removes = [
            e for e in apple.events if e[0] == "remove" and e[1] == "today"
        ]
        self.assertEqual(no_today_removes, [])
        # 更新计划已在任何 Apple 写操作之前持久化到 state.json
        pending_state = json.loads(self.state_path.read_text(encoding="utf-8"))
        plan = pending_state["pending_update"]
        self.assertIsNotNone(plan)
        self.assertEqual(plan["date"], "2026-12-22")
        self.assertEqual(
            [t["catalog_id"] for t in plan["target_tracks"]], ["201", "202"]
        )
        self.assertEqual(
            [t["catalog_id"] for t in plan["original_tracks"]], ["101", "102"]
        )
        self.assertEqual(plan["theme"], "清晨微光")
        self.assertEqual(plan["intro"], "从熟悉到惊喜的清晨序曲")

        # 同日重跑：继续原计划，不重新调用 LLM；补齐缺失新歌后移除旧歌
        apple.add_behaviors = []
        code = dj.run_pipeline(
            cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(dj.LLMError("同日恢复不应重新选歌")),  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
            printer=lambda _: None,
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            [t.catalog_id for t in apple.playlists["today"]], ["201", "202"]
        )
        final_state = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertIsNone(final_state["pending_update"])
        self.assertEqual(final_state["last_completed_update"]["date"], "2026-12-22")
        # 历史歌单只归档一次旧歌，不包含新歌
        history_catalogs = [t.catalog_id for t in apple.playlists["history"]]
        self.assertEqual(history_catalogs, ["101", "102"])
        history_add_events = [
            e for e in apple.events if e[0] == "add" and e[1] == "history"
        ]
        self.assertEqual(len(history_add_events), 1)

    def test_append_timeout_but_server_applied_is_confirmed_by_readback_without_duplicate(
        self,
    ):
        old_tracks = [lib_track("i.1", "101", "旧歌1", "旧艺人1")]
        apple = self._apple(today_tracks=old_tracks)
        apple.add_behaviors = [
            ("today", "raise_after")
        ]  # 服务端已写入，但客户端收到超时/5xx
        cfg = make_config(self.tmp_path, daily_track_count=2)
        code = dj.run_pipeline(
            cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(_pipeline_payload()),  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
            printer=lambda _: None,
        )
        self.assertEqual(code, 0)
        # 只追加一次：回读发现已齐全，不再补写，也不会重复
        today_adds = [e for e in apple.events if e[0] == "add" and e[1] == "today"]
        self.assertEqual(len(today_adds), 1)
        self.assertEqual(
            [t.catalog_id for t in apple.playlists["today"]], ["201", "202"]
        )
        self.assertIsNone(
            json.loads(self.state_path.read_text(encoding="utf-8"))["pending_update"]
        )

    def test_partial_append_timeout_unknown_batch_is_never_resent_and_blocks_until_confirmed(
        self,
    ):
        apple = self._apple(today_tracks=[lib_track("i.1", "101", "旧歌1", "旧艺人1")])
        apple.add_behaviors = [
            ("today", "partial_after:1")
        ]  # 只写入第一首就超时（结果不确定）
        cfg = make_config(self.tmp_path, daily_track_count=2)
        with self.assertRaises(dj.PlanApplyError):
            dj.run_pipeline(
                cfg,
                apple,  # type: ignore[arg-type]
                FakeLLM(_pipeline_payload()),  # type: ignore[arg-type]
                today=self.today,
                sleep=lambda _: None,
                printer=lambda _: None,
            )
        today_adds = [e for e in apple.events if e[0] == "add" and e[1] == "today"]
        self.assertEqual([e[2] for e in today_adds], [["201", "202"]])
        self.assertIn("101", [t.catalog_id for t in apple.playlists["today"]])
        pending = json.loads(self.state_path.read_text(encoding="utf-8"))[
            "pending_update"
        ]
        self.assertEqual(pending["append_ambiguous"], ["202"])

        # 续跑：前一批次已发出且结果未知；只读确认窗口后仍看不到 202，绝不重发该批次
        apple.add_behaviors = []
        with self.assertRaises(dj.PlanApplyError) as ctx:
            dj.run_pipeline(
                cfg,
                apple,  # type: ignore[arg-type]
                FakeLLM(dj.LLMError("无法确认时不应进入当天选歌")),  # type: ignore[arg-type]
                today=self.today,
                sleep=lambda _: None,
                printer=lambda _: None,
            )
        self.assertIn("暂不重发", str(ctx.exception))
        today_adds = [e for e in apple.events if e[0] == "add" and e[1] == "today"]
        self.assertEqual(len(today_adds), 1)
        self.assertIn("101", [t.catalog_id for t in apple.playlists["today"]])
        pending = json.loads(self.state_path.read_text(encoding="utf-8"))[
            "pending_update"
        ]
        self.assertEqual(pending["append_ambiguous"], ["202"])

        # 之后 202 终于出现在资料库（例如 Apple 延迟生效）：续跑只读确认看到目标曲目后继续完成
        apple.playlists["today"].append(
            lib_track("i.late202", "202", "夜に駆ける", "YOASOBI")
        )
        code = dj.run_pipeline(
            cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(dj.LLMError("确认旧批次后无需重新选歌")),  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
            printer=lambda _: None,
        )
        self.assertEqual(code, 0)
        today_adds = [e for e in apple.events if e[0] == "add" and e[1] == "today"]
        self.assertEqual(len(today_adds), 1)  # 仍然只有最初那一次 POST
        self.assertEqual(
            [t.catalog_id for t in apple.playlists["today"]], ["201", "202"]
        )
        self.assertIsNone(
            json.loads(self.state_path.read_text(encoding="utf-8"))["pending_update"]
        )

    def test_remove_timeout_after_server_applied_is_confirmed_by_readback(self):
        apple = self._apple(today_tracks=[lib_track("i.1", "101", "旧歌1", "旧艺人1")])
        apple.remove_behaviors = [("today", "raise_after")]
        cfg = make_config(self.tmp_path, daily_track_count=2)
        code = dj.run_pipeline(
            cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(_pipeline_payload()),  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
            printer=lambda _: None,
        )
        self.assertEqual(code, 0)
        today_removes = [
            e for e in apple.events if e[0] == "remove" and e[1] == "today"
        ]
        self.assertEqual(len(today_removes), 1)
        self.assertEqual(
            [t.catalog_id for t in apple.playlists["today"]], ["201", "202"]
        )

    def test_apple_updated_but_git_push_failed_recovers_from_remote_pending_plan(self):
        old_tracks = [lib_track("i.1", "101", "旧歌1", "旧艺人1")]
        apple = self._apple(today_tracks=old_tracks)
        cfg = make_config(self.tmp_path, daily_track_count=2)
        # 1) prepare 生成计划并“推送到远端”（保存一份远端 state 副本）
        dj.prepare_update(
            cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(_pipeline_payload()),  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
        )
        remote_plan_state = self.state_path.read_bytes()
        self.assertIsNotNone(json.loads(remote_plan_state)["pending_update"])
        # 2) apply 成功，但模拟最终 state.json 的 Git 推送失败：本地最终状态丢失，远端仍是 pending 计划
        dj.apply_pending_update(cfg, apple, today=self.today, sleep=lambda _: None)  # type: ignore[arg-type]
        final_local = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertIsNone(final_local["pending_update"])
        self.assertEqual(
            [t.catalog_id for t in apple.playlists["today"]], ["201", "202"]
        )
        self.state_path.write_bytes(remote_plan_state)
        # 3) 下一次 runner（同日重跑）从远端恢复：不重新选歌，幂等核对并提交最终 state
        writes_before = len(apple.events)
        code = dj.run_pipeline(
            cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(dj.LLMError("恢复已有计划不应调用 LLM")),  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
            printer=lambda _: None,
        )
        self.assertEqual(code, 0)
        recovered = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertIsNone(recovered["pending_update"])
        self.assertEqual(recovered["last_completed_update"]["date"], "2026-12-22")
        self.assertEqual(recovered["last_run"]["theme"], "清晨微光")
        self.assertEqual(
            [t.catalog_id for t in apple.playlists["today"]], ["201", "202"]
        )
        # 恢复时不应再次追加今日新歌，也不应重复归档
        new_events = apple.events[writes_before:]
        self.assertEqual([e for e in new_events if e[0] == "add"], [])
        self.assertEqual([t.catalog_id for t in apple.playlists["history"]], ["101"])

    def test_resume_archives_saved_old_snapshot_not_already_appended_new_tracks(self):
        apple = self._apple(
            today_tracks=[lib_track("i.1", "101", "旧歌1", "旧艺人1")],
            history_tracks=[],
        )
        cfg = make_config(self.tmp_path, daily_track_count=2)
        dj.prepare_update(
            cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(_pipeline_payload()),  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
        )
        # 模拟上次运行已经追加了新歌、移除了旧歌，但最终 state 未推送、历史歌单尚未归档（换到新 runner）
        apple2 = self._apple(
            today_tracks=[
                lib_track("i.n1", "201", "Lemon", "米津玄師"),
                lib_track("i.n2", "202", "夜に駆ける", "YOASOBI"),
            ],
            history_tracks=[],
        )
        dj.apply_pending_update(cfg, apple2, today=self.today, sleep=lambda _: None)  # type: ignore[arg-type]
        history_catalogs = [t.catalog_id for t in apple2.playlists["history"]]
        self.assertEqual(history_catalogs, ["101"])
        self.assertNotIn("201", history_catalogs)
        self.assertNotIn("202", history_catalogs)
        self.assertEqual(
            [t.catalog_id for t in apple2.playlists["today"]], ["201", "202"]
        )

    def test_foreign_track_or_incomplete_read_stops_deletion_and_keeps_pending(self):
        # 情况 A：今日歌单出现计划外曲目 -> 追加后核对失败，绝不删除旧歌
        apple = self._apple(today_tracks=[lib_track("i.1", "101", "旧歌1", "旧艺人1")])
        cfg = make_config(self.tmp_path, daily_track_count=2)
        dj.prepare_update(
            cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(_pipeline_payload()),  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
        )
        apple.playlists["today"].append(
            lib_track("i.foreign", "999", "手动加的", "某艺人")
        )
        with self.assertRaises(dj.PlanApplyError):
            dj.apply_pending_update(cfg, apple, today=self.today, sleep=lambda _: None)  # type: ignore[arg-type]
        self.assertIn("101", [t.catalog_id for t in apple.playlists["today"]])
        self.assertEqual(
            [e for e in apple.events if e[0] == "remove" and e[1] == "today"], []
        )
        self.assertIsNotNone(
            json.loads(self.state_path.read_text(encoding="utf-8"))["pending_update"]
        )

        # 情况 B：追加后回读歌单失败/不完整 -> 停止删除并保留计划
        self.setUp()
        cfg2 = make_config(self.tmp_path, daily_track_count=2)
        apple2 = self._apple(today_tracks=[lib_track("i.1", "101", "旧歌1", "旧艺人1")])
        dj.prepare_update(
            cfg2,
            apple2,  # type: ignore[arg-type]
            FakeLLM(_pipeline_payload()),  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
        )
        # 读取顺序：apply 首次读取成功 -> 追加 -> 追加后回读抛“分页不完整”
        apple2.get_tracks_behaviors["today"] = [
            {"tracks": list(apple2.playlists["today"])},
            dj.AppleMusicError("分页不完整"),
        ]
        apple2.events.clear()
        with self.assertRaises(dj.PlanApplyError):
            dj.apply_pending_update(
                cfg2, apple2, today=self.today, sleep=lambda _: None
            )  # type: ignore[arg-type]
        self.assertIn("101", [t.catalog_id for t in apple2.playlists["today"]])
        self.assertEqual(
            [e for e in apple2.events if e[0] == "remove" and e[1] == "today"], []
        )
        self.assertIsNotNone(
            json.loads(self.state_path.read_text(encoding="utf-8"))["pending_update"]
        )

    def test_remove_failure_before_applied_keeps_old_and_pending_then_resume(self):
        old_tracks = [lib_track("i.1", "101", "旧歌1", "旧艺人1")]
        apple = self._apple(today_tracks=old_tracks)
        cfg = make_config(self.tmp_path, daily_track_count=2)
        apple.remove_behaviors = [("today", "raise_before")] * 3
        with self.assertRaises(dj.PlanApplyError):
            dj.run_pipeline(
                cfg,
                apple,  # type: ignore[arg-type]
                FakeLLM(_pipeline_payload()),  # type: ignore[arg-type]
                today=self.today,
                sleep=lambda _: None,
                printer=lambda _: None,
            )
        # 追加成功但移除失败：旧歌与已追加的新歌都在，pending 保留且尚未 PATCH
        today_catalogs = [t.catalog_id for t in apple.playlists["today"]]
        self.assertIn("101", today_catalogs)
        self.assertIn("201", today_catalogs)
        self.assertIn("202", today_catalogs)
        self.assertIsNotNone(
            json.loads(self.state_path.read_text(encoding="utf-8"))["pending_update"]
        )
        self.assertIsNone(apple.description)
        # 同日重跑：不重新选歌，只补做剩余移除与 PATCH
        apple.remove_behaviors = []
        adds_before = len(
            [e for e in apple.events if e[0] == "add" and e[1] == "today"]
        )
        code = dj.run_pipeline(
            cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(dj.LLMError("恢复已有计划不应调用 LLM")),  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
            printer=lambda _: None,
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            [t.catalog_id for t in apple.playlists["today"]], ["201", "202"]
        )
        adds_after = len([e for e in apple.events if e[0] == "add" and e[1] == "today"])
        self.assertEqual(adds_after, adds_before)
        self.assertIsNone(
            json.loads(self.state_path.read_text(encoding="utf-8"))["pending_update"]
        )

    def test_archive_append_timeout_after_server_applied_does_not_duplicate_history(
        self,
    ):
        apple = self._apple(today_tracks=[lib_track("i.1", "101", "旧歌1", "旧艺人1")])
        apple.add_behaviors = [("history", "raise_after")]
        cfg = make_config(self.tmp_path, daily_track_count=2)
        code = dj.run_pipeline(
            cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(_pipeline_payload()),  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
            printer=lambda _: None,
        )
        self.assertEqual(code, 0)
        history_adds = [e for e in apple.events if e[0] == "add" and e[1] == "history"]
        self.assertEqual([e[2] for e in history_adds], [["101"]])
        self.assertEqual([t.catalog_id for t in apple.playlists["history"]], ["101"])
        self.assertEqual(
            [t.catalog_id for t in apple.playlists["today"]], ["201", "202"]
        )

    def test_local_run_persists_intent_to_state_before_each_post(self):
        apple = self._apple(today_tracks=[lib_track("i.1", "101", "旧歌1", "旧艺人1")])
        seen: list[tuple[str, list[str], list[str]]] = []

        def before_add(playlist_id: str, ids: list[str]) -> None:
            on_disk = json.loads(self.state_path.read_text(encoding="utf-8"))
            plan = on_disk["pending_update"]
            seen.append(
                (
                    playlist_id,
                    list(plan.get("archive_ambiguous") or []),
                    list(plan.get("append_ambiguous") or []),
                )
            )

        apple.before_add_hook = before_add
        cfg = make_config(self.tmp_path, daily_track_count=2)
        code = dj.run_pipeline(
            cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(_pipeline_payload()),  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
            printer=lambda _: None,
        )
        self.assertEqual(code, 0)
        # 每次 POST 发出时，本地 state.json 已原子落盘该批可能写入的 ID
        self.assertEqual(seen[0], ("history", ["101"], []))
        self.assertEqual(seen[1], ("today", [], ["201", "202"]))

    def test_today_append_success_with_stale_first_readback_does_not_repost(self):
        apple = self._apple(today_tracks=[lib_track("i.1", "101", "旧歌1", "旧艺人1")])
        # POST 成功后第一次 GET 仍返回追加前的旧列表，下一次 GET 才看到新曲目
        apple.stale_reads_after_add = {"today": 1}
        sleeps: list[float] = []
        cfg = make_config(self.tmp_path, daily_track_count=2)
        code = dj.run_pipeline(
            cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(_pipeline_payload()),  # type: ignore[arg-type]
            today=self.today,
            sleep=sleeps.append,
            printer=lambda _: None,
        )
        self.assertEqual(code, 0)
        today_adds = [e for e in apple.events if e[0] == "add" and e[1] == "today"]
        self.assertEqual([e[2] for e in today_adds], [["201", "202"]])
        self.assertEqual(
            [t.catalog_id for t in apple.playlists["today"]], ["201", "202"]
        )
        self.assertEqual([t.catalog_id for t in apple.playlists["history"]], ["101"])
        self.assertIn(dj.APPEND_CONFIRM_DELAYS[0], sleeps)
        self.assertIsNone(
            json.loads(self.state_path.read_text(encoding="utf-8"))["pending_update"]
        )

    def test_today_append_timeout_with_stale_first_readback_does_not_repost(self):
        apple = self._apple(today_tracks=[lib_track("i.1", "101", "旧歌1", "旧艺人1")])
        apple.add_behaviors = [("today", "raise_after")]
        apple.stale_reads_after_add = {"today": 1}
        sleeps: list[float] = []
        cfg = make_config(self.tmp_path, daily_track_count=2)
        code = dj.run_pipeline(
            cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(_pipeline_payload()),  # type: ignore[arg-type]
            today=self.today,
            sleep=sleeps.append,
            printer=lambda _: None,
        )
        self.assertEqual(code, 0)
        today_adds = [e for e in apple.events if e[0] == "add" and e[1] == "today"]
        self.assertEqual([e[2] for e in today_adds], [["201", "202"]])
        self.assertEqual(
            [t.catalog_id for t in apple.playlists["today"]], ["201", "202"]
        )
        self.assertIn(dj.APPEND_CONFIRM_DELAYS[0], sleeps)

    def test_today_append_ambiguous_confirmation_keeps_old_tracks_and_pending_without_repost(
        self,
    ):
        apple = self._apple(today_tracks=[lib_track("i.1", "101", "旧歌1", "旧艺人1")])
        # POST 成功，但整个确认窗口内的 GET 都返回旧快照：结果始终不明确
        apple.stale_reads_after_add = {"today": 100}
        sleeps: list[float] = []
        cfg = make_config(self.tmp_path, daily_track_count=2)
        with self.assertRaises(dj.PlanApplyError):
            dj.run_pipeline(
                cfg,
                apple,  # type: ignore[arg-type]
                FakeLLM(_pipeline_payload()),  # type: ignore[arg-type]
                today=self.today,
                sleep=sleeps.append,
                printer=lambda _: None,
            )
        # 只在最开始发了一次 POST；确认窗口内没有重发，也没有移除旧歌或 PATCH
        today_adds = [e for e in apple.events if e[0] == "add" and e[1] == "today"]
        self.assertEqual([e[2] for e in today_adds], [["201", "202"]])
        self.assertIn("101", [t.catalog_id for t in apple.playlists["today"]])
        self.assertIsNone(apple.description)
        self.assertEqual(
            [e for e in apple.events if e[0] == "remove" and e[1] == "today"], []
        )
        # 完整执行了 4 次退避等待（1/2/4/8 秒）
        for delay in dj.APPEND_CONFIRM_DELAYS:
            self.assertIn(delay, sleeps)
        persisted = json.loads(self.state_path.read_text(encoding="utf-8"))
        pending = persisted["pending_update"]
        self.assertIsNotNone(pending)
        self.assertEqual(pending["append_ambiguous"], ["201", "202"])
        self.assertIsNone(persisted["last_completed_update"])

        # 稍后续跑（模拟读回恢复）：先只读确认，发现两首其实都在，不再 POST，继续完成
        apple._stale_read_queues.clear()
        code = dj.run_pipeline(
            cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(dj.LLMError("恢复已有计划不应调用 LLM")),  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
            printer=lambda _: None,
        )
        self.assertEqual(code, 0)
        today_adds = [e for e in apple.events if e[0] == "add" and e[1] == "today"]
        self.assertEqual(len(today_adds), 1)  # 仍然只有最初那一次 POST
        self.assertEqual(
            [t.catalog_id for t in apple.playlists["today"]], ["201", "202"]
        )
        self.assertIsNone(
            json.loads(self.state_path.read_text(encoding="utf-8"))["pending_update"]
        )

    def test_history_archive_stale_first_readback_does_not_duplicate(self):
        apple = self._apple(today_tracks=[lib_track("i.1", "101", "旧歌1", "旧艺人1")])
        apple.stale_reads_after_add = {"history": 1}
        sleeps: list[float] = []
        cfg = make_config(self.tmp_path, daily_track_count=2)
        code = dj.run_pipeline(
            cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(_pipeline_payload()),  # type: ignore[arg-type]
            today=self.today,
            sleep=sleeps.append,
            printer=lambda _: None,
        )
        self.assertEqual(code, 0)
        history_adds = [e for e in apple.events if e[0] == "add" and e[1] == "history"]
        self.assertEqual([e[2] for e in history_adds], [["101"]])
        self.assertEqual([t.catalog_id for t in apple.playlists["history"]], ["101"])
        self.assertIn(dj.APPEND_CONFIRM_DELAYS[0], sleeps)

    def test_history_archive_ambiguous_confirmation_keeps_plan_and_old_today(self):
        apple = self._apple(today_tracks=[lib_track("i.1", "101", "旧歌1", "旧艺人1")])
        apple.stale_reads_after_add = {"history": 100}
        sleeps: list[float] = []
        cfg = make_config(self.tmp_path, daily_track_count=2)
        with self.assertRaises(dj.PlanApplyError):
            dj.run_pipeline(
                cfg,
                apple,  # type: ignore[arg-type]
                FakeLLM(_pipeline_payload()),  # type: ignore[arg-type]
                today=self.today,
                sleep=sleeps.append,
                printer=lambda _: None,
            )
        history_adds = [e for e in apple.events if e[0] == "add" and e[1] == "history"]
        self.assertEqual([e[2] for e in history_adds], [["101"]])
        # 归档结果不确定时停止后续写入：今日歌单原样、无删改、无 PATCH
        self.assertEqual([t.catalog_id for t in apple.playlists["today"]], ["101"])
        self.assertEqual([e for e in apple.events if e[0] in {"remove", "patch"}], [])
        pending = json.loads(self.state_path.read_text(encoding="utf-8"))[
            "pending_update"
        ]
        self.assertIsNotNone(pending)
        self.assertEqual(pending["archive_ambiguous"], ["101"])

    def test_confirmed_not_written_append_is_safely_retried(self):
        apple = self._apple(today_tracks=[lib_track("i.1", "101", "旧歌1", "旧艺人1")])
        # 第一次 POST 收到明确 4xx（AppleWriteError.may_have_written=False），确认未写入后才补发
        apple.add_behaviors = [("today", "confirmed_not_written")]
        cfg = make_config(self.tmp_path, daily_track_count=2)
        code = dj.run_pipeline(
            cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(_pipeline_payload()),  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
            printer=lambda _: None,
        )
        self.assertEqual(code, 0)
        today_adds = [e for e in apple.events if e[0] == "add" and e[1] == "today"]
        self.assertEqual([e[2] for e in today_adds], [["201", "202"], ["201", "202"]])
        self.assertEqual(
            [t.catalog_id for t in apple.playlists["today"]], ["201", "202"]
        )

    def test_same_day_rerun_skips_completed_by_default_and_force_rebuilds(self):
        apple = self._apple(today_tracks=[lib_track("i.1", "101", "旧歌1", "旧艺人1")])
        cfg = make_config(self.tmp_path, daily_track_count=2)
        dj.run_pipeline(
            cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(_pipeline_payload()),  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
            printer=lambda _: None,
        )
        completed_bytes = self.state_path.read_bytes()
        events_before = len(apple.events)
        summary_file = self.tmp_path / "summary.json"
        with mock.patch.dict(os.environ, {"DAILY_DJ_SUMMARY_FILE": str(summary_file)}):
            code = dj.run_pipeline(
                cfg,
                apple,  # type: ignore[arg-type]
                FakeLLM(dj.LLMError("同日已完成默认不应重新选歌")),  # type: ignore[arg-type]
                today=self.today,
                sleep=lambda _: None,
                printer=lambda _: None,
            )
        self.assertEqual(code, 0)
        self.assertEqual(apple.events[events_before:], [])
        self.assertEqual(self.state_path.read_bytes(), completed_bytes)
        self.assertEqual(
            json.loads(summary_file.read_text(encoding="utf-8"))["action"],
            "completed_skip",
        )

        # --force 手动刷新：重新生成「今日推荐」，保持历史歌单不变
        forced_cfg = make_config(
            self.tmp_path, daily_track_count=2, force=True, archive_history=False
        )
        forced_payload = llm_payload(
            [("怪獣の花唄", "Vaundy", "preference"), ("新曲A", "新艺人A", "adjacent")],
            theme="强制重跑",
            intro="重新生成的一期",
        )
        code = dj.run_pipeline(
            forced_cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(forced_payload),  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
            printer=lambda _: None,
        )
        self.assertEqual(code, 0)
        final_state = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertEqual(final_state["last_run"]["theme"], "强制重跑")
        self.assertEqual(
            [t.catalog_id for t in apple.playlists["history"]], ["101"]
        )
        self.assertEqual(
            [t.catalog_id for t in apple.playlists["today"]], ["203", "204"]
        )

    def test_cross_day_pending_plan_completed_safely_before_new_day_plan(self):
        old_tracks = [lib_track("i.1", "101", "旧歌1", "旧艺人1")]
        apple = self._apple(today_tracks=old_tracks)
        cfg = make_config(self.tmp_path, daily_track_count=2)
        # 第 1 天 prepare 成功但 append 被明确拒绝 3 次 -> 留下 12-22 的未完成计划（无未知批次）
        apple.add_behaviors = [("today", "confirmed_not_written")] * 3
        dj.prepare_update(
            cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(_pipeline_payload(theme="昨日计划", intro="昨日未完成")),  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
        )
        with self.assertRaises(dj.PlanApplyError):
            dj.apply_pending_update(cfg, apple, today=self.today, sleep=lambda _: None)  # type: ignore[arg-type]
        self.assertEqual(
            json.loads(self.state_path.read_text(encoding="utf-8"))["pending_update"][
                "date"
            ],
            "2026-12-22",
        )

        # 第 2 天换新 runner：先安全续跑 12-22 旧计划，再为 12-23 生成并执行新计划
        apple.add_behaviors = []
        apple2 = FakeApple(
            search_results=_pipeline_search_map(),
            today_tracks=list(apple.playlists["today"]),
            history_tracks=list(apple.playlists["history"]),
        )
        new_day_payload = llm_payload(
            [
                ("怪獣の花唄", "Vaundy", "preference"),
                ("新曲A", "新艺人A", "adjacent"),
            ],
            theme="新的一天",
            intro="跨日恢复后的新计划",
        )
        llm2 = FakeLLM(new_day_payload)  # 只应为今天调用一次 LLM
        code = dj.run_pipeline(
            cfg,
            apple2,  # type: ignore[arg-type]
            llm2,  # type: ignore[arg-type]
            today=date(2026, 12, 23),
            sleep=lambda _: None,
            printer=lambda _: None,
        )
        self.assertEqual(code, 0)
        final_state = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertIsNone(final_state["pending_update"])
        self.assertEqual(final_state["last_run"]["date"], "2026-12-23")
        self.assertEqual(final_state["last_run"]["theme"], "新的一天")
        self.assertEqual(final_state["last_completed_update"]["date"], "2026-12-23")
        self.assertEqual(
            [t.catalog_id for t in apple2.playlists["today"]], ["203", "204"]
        )
        self.assertEqual(
            apple2.description, "[2026-12-23] 新的一天 — 跨日恢复后的新计划"
        )
        # 历史歌单：12-22 旧计划归档 101；12-23 新计划归档昨日目标 201/202
        self.assertEqual(
            [t.catalog_id for t in apple2.playlists["history"]], ["101", "201", "202"]
        )
        self.assertEqual(len(llm2.calls), 1)
        # 12-22 旧计划写入的推荐日期保持原计划日期
        self.assertEqual(
            final_state["recommended"]["201"]["recommended_date"], "2026-12-22"
        )
        self.assertEqual(
            final_state["recommended"]["203"]["recommended_date"], "2026-12-23"
        )

    def test_dry_run_never_writes_state_plan_summary_or_playlists_even_with_pending(
        self,
    ):
        old_tracks = [lib_track("i.1", "101", "旧歌1", "旧艺人1")]
        apple = self._apple(today_tracks=old_tracks)
        cfg = make_config(self.tmp_path, daily_track_count=2)
        dj.prepare_update(
            cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(_pipeline_payload()),  # type: ignore[arg-type]
            today=self.today,
            sleep=lambda _: None,
        )
        before_state = self.state_path.read_bytes()
        summary_file = self.tmp_path / "dry_summary.json"
        dry_cfg = make_config(self.tmp_path, daily_track_count=2, dry_run=True)
        printed: list[str] = []
        with mock.patch.dict(os.environ, {"DAILY_DJ_SUMMARY_FILE": str(summary_file)}):
            code = dj.run_pipeline(
                dry_cfg,
                apple,  # type: ignore[arg-type]
                FakeLLM(_pipeline_payload()),  # type: ignore[arg-type]
                today=self.today,
                sleep=lambda _: None,
                printer=printed.append,
            )
        self.assertEqual(code, 0)
        self.assertEqual(self.state_path.read_bytes(), before_state)
        self.assertFalse(summary_file.exists())
        self.assertEqual([t.catalog_id for t in apple.playlists["today"]], ["101"])
        self.assertEqual(
            [e for e in apple.events if e[0] in {"add", "remove", "patch"}], []
        )
        self.assertIn("DRY RUN 只读，不会恢复、修改或清理该记录", "\n".join(printed))

    def test_summary_render_contains_only_counts_and_statuses(self):
        summary = {
            "action": "applied",
            "date": "2026-12-22",
            "valid_tracks": 20,
            "target_tracks": 20,
            "category_counts": {"preference": 12, "adjacent": 6, "wild": 2},
            "degraded": ["评分查询降级"],
            "apple_verified": True,
            "stale_recovered": True,
            "plan_id": "plan-1",
        }
        markdown = dj.render_run_summary(
            summary,
            prepare_outcome="success",
            apply_outcome="success",
            git_plan_status="confirmed",
            git_final_status="confirmed",
        )
        self.assertIn("20 / 20", markdown)
        self.assertIn("贴合偏好 12（60.0%）", markdown)
        self.assertIn("关联破圈 6（30.0%）", markdown)
        self.assertIn("大胆破圈 2（10.0%）", markdown)
        self.assertIn("评分查询降级", markdown)
        self.assertIn("已确认（回读与更新计划一致）", markdown)
        self.assertIn("已推送确认", markdown)
        # 私密性：只有计数与状态，不含个人曲目/主题
        self.assertNotIn("Lemon", markdown)
        self.assertNotIn("清晨微光", markdown)

        failed = dj.render_run_summary(
            {
                "action": "apply_failed",
                "date": "2026-12-22",
                "valid_tracks": 20,
                "target_tracks": 20,
                "category_counts": {},
                "degraded": [],
                "apple_verified": False,
            },
            prepare_outcome="success",
            apply_outcome="failure",
            git_plan_status="confirmed",
            git_final_status="failed",
        )
        self.assertIn("未确认", failed)
        self.assertIn("失败", failed)

        with tempfile.TemporaryDirectory() as td:
            summary_path = Path(td) / "summary.json"
            step_path = Path(td) / "step.md"
            summary_path.write_text(json.dumps(summary), encoding="utf-8")
            code = dj.write_github_step_summary(
                {
                    "DAILY_DJ_SUMMARY_FILE": str(summary_path),
                    "GITHUB_STEP_SUMMARY": str(step_path),
                    "PREPARE_OUTCOME": "success",
                    "APPLY_OUTCOME": "success",
                    "GIT_PLAN_STATUS": "confirmed",
                    "GIT_FINAL_STATUS": "confirmed",
                }
            )
            self.assertEqual(code, 0)
            self.assertIn(
                "AM-Daily 运行摘要", step_path.read_text(encoding="utf-8")
            )


if __name__ == "__main__":
    unittest.main()
