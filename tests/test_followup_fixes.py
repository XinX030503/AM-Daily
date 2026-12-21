"""本轮定向修复的回归测试：读回滞后、Re-run 远端同步、恢复/准备分阶段、入库三态解析。"""

from __future__ import annotations

import json
import os
import subprocess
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


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} failed ({proc.returncode}): {proc.stdout} {proc.stderr}"
        )
    return proc.stdout.strip()


def make_plan(
    *,
    plan_date: str = "2026-12-22",
    plan_id: str = "plan-old-001",
    theme: str = "旧计划主题",
    intro: str = "跨日未完成的旧计划",
) -> dict[str, Any]:
    return {
        "plan_id": plan_id,
        "date": plan_date,
        "theme": theme,
        "intro": intro,
        "description": f"[{plan_date}] {theme} — {intro}",
        "target_tracks": [
            {
                "catalog_id": "201",
                "title": "Lemon",
                "artist": "米津玄師",
                "album": "BOOTLEG",
                "reason": "",
                "category": "preference",
                "url": "",
                "requested_title": "Lemon",
                "requested_artist": "米津玄師",
            },
            {
                "catalog_id": "202",
                "title": "夜に駆ける",
                "artist": "YOASOBI",
                "album": "THE BOOK",
                "reason": "",
                "category": "adjacent",
                "url": "",
                "requested_title": "夜に駆ける",
                "requested_artist": "YOASOBI",
            },
        ],
        "original_tracks": [
            {
                "library_id": "i.1",
                "catalog_id": "101",
                "title": "旧歌1",
                "artist": "旧艺人1",
                "album": "",
            }
        ],
        "quota_counts": {"preference": 1, "adjacent": 1, "wild": 0},
        "category_counts": {"preference": 1, "adjacent": 1, "wild": 0},
        "degraded": [],
        "created_at": "2026-12-22T00:00:00+00:00",
        "updated_at": "2026-12-22T00:00:00+00:00",
    }


def state_with_pending(plan: dict[str, Any]) -> dict[str, Any]:
    state = dj.empty_state()
    state["last_run"] = {"date": "2026-12-21"}
    state["pending_update"] = plan
    return state


class RerunRemoteSyncTests(unittest.TestCase):
    def test_rerun_syncs_latest_remote_state_and_resumes_original_plan_without_llm(
        self,
    ):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            remote = root / "remote.git"
            work = root / "author"
            runner = root / "runner"
            _git(root, "init", "--bare", str(remote))
            _git(remote, "symbolic-ref", "HEAD", "refs/heads/main")
            _git(root, "init", "-b", "main", str(work))
            _git(work, "config", "user.name", "Test Author")
            _git(work, "config", "user.email", "author@example.com")

            # 初始提交 A：旧版 state（无 pending_update）
            base_state = dj.empty_state()
            base_state["last_run"] = {"date": "2026-12-21"}
            dj.save_state(work / "state.json", base_state)
            _git(work, "add", "state.json")
            _git(work, "commit", "-m", "initial state")
            _git(work, "remote", "add", "origin", str(remote))
            _git(work, "push", "-u", "origin", "main")
            trigger_sha = _git(work, "rev-parse", "HEAD")

            # 模拟 GitHub Checkout：runner 停在原触发提交 A，并处于 detached HEAD
            _git(root, "clone", "-b", "main", str(remote), str(runner))
            _git(runner, "config", "user.name", "Test Runner")
            _git(runner, "config", "user.email", "runner@example.com")
            _git(runner, "checkout", "--detach", trigger_sha)
            local_before = (runner / "state.json").read_bytes()

            # 远端后续提交 B：第一次运行已推送待恢复计划（首次触发提交之后的提交）
            remote_state = dj.empty_state()
            remote_state["last_run"] = {"date": "2026-12-21"}
            remote_state["pending_update"] = make_plan(plan_id="remote-plan-abc")
            dj.save_state(work / "state.json", remote_state)
            _git(work, "add", "state.json")
            _git(work, "commit", "-m", "chore: persist daily update plan")
            _git(work, "push", "origin", "main")
            remote_sha = _git(work, "rev-parse", "HEAD")
            self.assertNotEqual(trigger_sha, remote_sha)

            # 真实同步步骤：从 origin/main 读取最新 state.json，而不是继续用触发提交的旧快照
            info = dj.sync_state_from_remote(
                repo_dir=runner, branch="main", remote="origin"
            )
            self.assertEqual(info["branch"], "main")
            self.assertEqual(info["commit"], remote_sha)
            self.assertEqual(info["pending_plan_id"], "remote-plan-abc")
            self.assertFalse(info["schedule_ready"])
            self.assertEqual(info["pending_date"], "2026-12-22")
            synced_bytes = (runner / "state.json").read_bytes()
            self.assertNotEqual(synced_bytes, local_before)
            synced_state = json.loads(synced_bytes.decode("utf-8"))
            self.assertEqual(
                synced_state["pending_update"]["plan_id"], "remote-plan-abc"
            )
            # 同步步骤通过快进把 runner（原触发提交的 detached HEAD）对齐到远端最新提交，
            # 后续恢复/计划/最终提交都基于同一来源，不会再与远端 pending 状态冲突
            self.assertEqual(_git(runner, "rev-parse", "HEAD"), remote_sha)
            self.assertEqual(
                _git(runner, "status", "--porcelain", "--untracked-files=no"), ""
            )

            # 模拟上一次运行：Apple 写入已经成功（今日歌单已是计划目标），但最终 state 推送失败
            apple = FakeApple(
                search_results={
                    ("Lemon", "米津玄師"): [catalog_song("201", "Lemon", "米津玄師")],
                    ("夜に駆ける", "YOASOBI"): [
                        catalog_song("202", "夜に駆ける", "YOASOBI")
                    ],
                },
                today_tracks=[
                    lib_track("i.n1", "201", "Lemon", "米津玄師"),
                    lib_track("i.n2", "202", "夜に駆ける", "YOASOBI"),
                ],
                history_tracks=[lib_track("i.h1", "101", "旧歌1", "旧艺人1")],
            )
            llm = FakeLLM(dj.LLMError("存在待恢复计划时不应重新调用 LLM"))
            cfg = make_config(
                root, daily_track_count=2, state_path=runner / "state.json"
            )
            code = dj.run_pipeline(
                cfg,
                apple,  # type: ignore[arg-type]
                llm,  # type: ignore[arg-type]
                today=date(2026, 12, 22),
                sleep=lambda _: None,
                printer=lambda _: None,
            )
            self.assertEqual(code, 0)
            self.assertEqual(llm.calls, [])  # 直接续跑原计划，没有重新选歌
            final_state = json.loads(
                (runner / "state.json").read_text(encoding="utf-8")
            )
            self.assertIsNone(final_state["pending_update"])
            self.assertEqual(
                final_state["last_completed_update"]["plan_id"], "remote-plan-abc"
            )
            self.assertEqual(final_state["last_run"]["date"], "2026-12-22")
            self.assertEqual(
                apple.description, "[2026-12-22] 旧计划主题 — 跨日未完成的旧计划"
            )
            self.assertEqual(
                [t.catalog_id for t in apple.playlists["today"]], ["201", "202"]
            )

            # A local verified completion should not arm cron until the final
            # state reaches the default remote branch.
            observer = root / "scheduled"
            _git(root, "clone", "-b", "main", str(remote), str(observer))
            self.assertTrue(dj.has_verified_update(final_state))
            self.assertFalse(
                dj.sync_state_from_remote(repo_dir=observer, branch="main")[
                    "schedule_ready"
                ]
            )
            _git(runner, "add", "state.json")
            _git(runner, "commit", "-m", "Finish the first verified rotation")
            _git(runner, "push", "origin", "HEAD:refs/heads/main")
            self.assertTrue(
                dj.sync_state_from_remote(repo_dir=observer, branch="main")[
                    "schedule_ready"
                ]
            )

    def test_sync_refuses_non_fast_forward_diverged_branch(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            remote = root / "remote.git"
            work = root / "author"
            runner = root / "runner"
            _git(root, "init", "--bare", str(remote))
            _git(remote, "symbolic-ref", "HEAD", "refs/heads/main")
            _git(root, "init", "-b", "main", str(work))
            _git(work, "config", "user.name", "Test Author")
            _git(work, "config", "user.email", "author@example.com")
            base_state = dj.empty_state()
            base_state["last_run"] = {"date": "2026-12-21"}
            dj.save_state(work / "state.json", base_state)
            _git(work, "add", "state.json")
            _git(work, "commit", "-m", "A")
            _git(work, "remote", "add", "origin", str(remote))
            _git(work, "push", "-u", "origin", "main")
            trigger_sha = _git(work, "rev-parse", "HEAD")
            _git(root, "clone", "-b", "main", str(remote), str(runner))
            _git(runner, "config", "user.name", "Test Runner")
            _git(runner, "config", "user.email", "runner@example.com")
            _git(runner, "checkout", "--detach", trigger_sha)

            # 在远端创建与本触发提交无祖先关系的分叉分支
            _git(work, "checkout", "--orphan", "diverged")
            _git(work, "rm", "-rf", ".")
            other_state = dj.empty_state()
            other_state["last_run"] = {"date": "2026-12-25"}
            dj.save_state(work / "state.json", other_state)
            _git(work, "add", "state.json")
            _git(work, "commit", "-m", "diverged state")
            _git(work, "push", "origin", "diverged")
            diverged_sha = _git(work, "rev-parse", "HEAD")

            before = (runner / "state.json").read_bytes()
            with self.assertRaises(dj.DailyDJError) as ctx:
                dj.sync_state_from_remote(
                    repo_dir=runner, branch="diverged", remote="origin"
                )
            self.assertIn("快进", str(ctx.exception))
            # 非快进同步失败：不改 state、不移动 HEAD、不覆盖远端
            self.assertEqual((runner / "state.json").read_bytes(), before)
            self.assertEqual(_git(runner, "rev-parse", "HEAD"), trigger_sha)
            self.assertEqual(
                _git(remote, "rev-parse", "refs/heads/diverged"), diverged_sha
            )

    def test_sync_failure_aborts_and_leaves_local_state_untouched(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            remote = root / "remote.git"
            work = root / "work"
            _git(root, "init", "--bare", str(remote))
            _git(remote, "symbolic-ref", "HEAD", "refs/heads/main")
            _git(root, "init", "-b", "main", str(work))
            _git(work, "config", "user.name", "Test Author")
            _git(work, "config", "user.email", "author@example.com")
            dj.save_state(work / "state.json", dj.empty_state())
            _git(work, "add", "state.json")
            _git(work, "commit", "-m", "initial")
            _git(work, "remote", "add", "origin", str(remote))
            _git(work, "push", "-u", "origin", "main")
            before = (work / "state.json").read_bytes()
            with self.assertRaises(dj.DailyDJError):
                dj.sync_state_from_remote(
                    repo_dir=work, branch="branch-does-not-exist", remote="origin"
                )
            self.assertEqual((work / "state.json").read_bytes(), before)


def _workflow_search_map() -> dict[Any, Any]:
    return {
        ("Lemon", "米津玄師"): [catalog_song("201", "Lemon", "米津玄師")],
        ("夜に駆ける", "YOASOBI"): [catalog_song("202", "夜に駆ける", "YOASOBI")],
    }


def _workflow_payload() -> dict[str, Any]:
    return llm_payload(
        [("Lemon", "米津玄師", "preference"), ("夜に駆ける", "YOASOBI", "adjacent")],
        theme="远端意图测试",
        intro="POST 前先持久化不确定写入记录",
    )


def _remote_state(remote: Path, branch: str = "main") -> dict[str, Any]:
    raw = subprocess.run(
        ["git", "-C", str(remote), "show", f"refs/heads/{branch}:state.json"],
        capture_output=True,
        check=True,
    ).stdout
    return json.loads(raw.decode("utf-8"))


class PrePostRemoteIntentTests(unittest.TestCase):
    """POST 前远端持久化、回读报错/滞后与 runner 立即中断的跨 runner 回归。"""

    def _init_remote_and_runner(self, root: Path):
        remote = root / "remote.git"
        work = root / "author_work"
        runner = root / "runner1"
        _git(root, "init", "--bare", str(remote))
        _git(remote, "symbolic-ref", "HEAD", "refs/heads/main")
        _git(root, "init", "-b", "main", str(work))
        _git(work, "config", "user.name", "Test Author")
        _git(work, "config", "user.email", "author@example.com")
        base_state = dj.empty_state()
        base_state["last_run"] = {"date": "2026-12-21"}
        dj.save_state(work / "state.json", base_state)
        _git(work, "add", "state.json")
        _git(work, "commit", "-m", "initial state")
        _git(work, "remote", "add", "origin", str(remote))
        _git(work, "push", "-u", "origin", "main")
        _git(root, "clone", "-b", "main", str(remote), str(runner))
        _git(runner, "config", "user.name", "Test Runner")
        _git(runner, "config", "user.email", "runner@example.com")
        return remote, work, runner

    def _prepare_and_push_plan(
        self, root: Path, runner: Path, apple: FakeApple, cfg: dj.Config
    ) -> None:
        dj.prepare_update(
            cfg,
            apple,  # type: ignore[arg-type]
            FakeLLM(_workflow_payload()),  # type: ignore[arg-type]
            today=date(2026, 12, 22),
            sleep=lambda _: None,
        )
        # 对应 Actions 的 Commit and push plan record
        dj.persist_state_to_remote(runner / "state.json", branch="main")

    def test_today_post_applied_then_readback_error_then_new_runner_stale_read_no_duplicate(
        self,
    ):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            remote, _work, runner1 = self._init_remote_and_runner(root)
            old_track = lib_track("i.1", "101", "旧歌1", "旧艺人1")
            apple1 = FakeApple(
                search_results=_workflow_search_map(),
                today_tracks=[old_track],
                history_tracks=[],
            )
            cfg1 = make_config(
                root, daily_track_count=2, state_path=runner1 / "state.json"
            )
            self._prepare_and_push_plan(root, runner1, apple1, cfg1)

            # 断言每次 POST 发出前，远端分支已经包含对应的不确定写入意图（原 plan_id + 本批 catalog_id）
            hook_calls: list[tuple[str, list[str], list[str], list[str], str]] = []

            def assert_remote_has_intent(playlist_id: str, ids: list[str]) -> None:
                remote_state = _remote_state(remote)
                plan = remote_state["pending_update"]
                hook_calls.append(
                    (
                        playlist_id,
                        ids,
                        list(plan.get("append_ambiguous") or []),
                        list(plan.get("archive_ambiguous") or []),
                        str(plan.get("plan_id") or ""),
                    )
                )

            apple1.before_add_hook = assert_remote_has_intent
            # apply 读取顺序：今日第 1 次 GET（追加前）正常，POST 后第 2 次 GET（首次回读）报错
            apple1.get_tracks_behaviors["today"] = [
                None,
                dj.AppleMusicError("模拟首次回读接口报错"),
            ]
            with (
                mock.patch.dict(os.environ, {"STATE_BRANCH": "main"}),
                self.assertRaises(dj.PlanApplyError) as ctx1,
            ):
                dj.apply_pending_update(
                    cfg1,
                    apple1,  # type: ignore[arg-type]
                    today=date(2026, 12, 22),
                    sleep=lambda _: None,
                    remote_persist=True,
                )
            self.assertIn("绝不重发", str(ctx1.exception))
            # 两次 POST（历史归档 + 今日追加）前，远端均已保存对应意图
            self.assertEqual([c[0] for c in hook_calls], ["history", "today"])
            self.assertEqual(hook_calls[0][2:4], ([], ["101"]))
            self.assertEqual(hook_calls[1][2:4], (["201", "202"], []))
            self.assertTrue(all(c[4] for c in hook_calls))
            # Runner1：今日 POST 已生效但回读报错；没有重发、没有删除旧歌
            self.assertEqual(
                [e[2] for e in apple1.events if e[0] == "add" and e[1] == "today"],
                [["201", "202"]],
            )
            self.assertIn("101", [t.catalog_id for t in apple1.playlists["today"]])
            self.assertEqual(
                [e for e in apple1.events if e[0] == "remove" and e[1] == "today"], []
            )
            # 远端已保存今日追加意图
            remote_plan = _remote_state(remote)["pending_update"]
            self.assertEqual(remote_plan["append_ambiguous"], ["201", "202"])
            self.assertEqual(remote_plan["archive_ambiguous"], [])

            # 新 runner：从远端恢复；首次 GET 今日歌单仍是旧列表，后续 GET 才看到新歌
            runner2 = root / "runner2"
            _git(root, "clone", "-b", "main", str(remote), str(runner2))
            info = dj.sync_state_from_remote(repo_dir=runner2, branch="main")
            self.assertEqual(info["pending_plan_id"], remote_plan["plan_id"])
            apple2 = FakeApple(
                search_results=_workflow_search_map(),
                today_tracks=list(
                    apple1.playlists["today"]
                ),  # 服务端：旧歌 + 已追加新歌
                history_tracks=list(apple1.playlists["history"]),
            )
            apple2.get_tracks_behaviors["today"] = [{"tracks": [old_track]}]
            sleeps2: list[float] = []
            cfg2 = make_config(
                root, daily_track_count=2, state_path=runner2 / "state.json"
            )
            with mock.patch.dict(os.environ, {"STATE_BRANCH": "main"}):
                code = dj.recover_pending_update(
                    cfg2,
                    apple2,  # type: ignore[arg-type]
                    today=date(2026, 12, 22),
                    sleep=sleeps2.append,
                    remote_persist=True,
                )
            self.assertEqual(code, 0)
            # 新 runner 没有再次 POST 今日或历史歌单
            self.assertEqual(
                [e for e in apple2.events if e[0] == "add" and e[1] == "today"], []
            )
            self.assertEqual(
                [e for e in apple2.events if e[0] == "add" and e[1] == "history"], []
            )
            self.assertIn(dj.APPEND_CONFIRM_DELAYS[0], sleeps2)
            # 确认新歌齐全后才移除旧歌，且无重复曲目
            today_catalogs = [t.catalog_id for t in apple2.playlists["today"]]
            self.assertEqual(today_catalogs, ["201", "202"])
            self.assertEqual(today_catalogs.count("201"), 1)
            self.assertEqual(today_catalogs.count("202"), 1)
            self.assertEqual(
                [t.catalog_id for t in apple2.playlists["history"]], ["101"]
            )
            final = json.loads((runner2 / "state.json").read_text(encoding="utf-8"))
            self.assertIsNone(final["pending_update"])
            self.assertEqual(
                final["last_completed_update"]["plan_id"], remote_plan["plan_id"]
            )

    def test_history_archive_post_applied_then_readback_error_then_new_runner_stale_read_no_duplicate(
        self,
    ):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            remote, _work, runner1 = self._init_remote_and_runner(root)
            old_track = lib_track("i.1", "101", "旧歌1", "旧艺人1")
            apple1 = FakeApple(
                search_results=_workflow_search_map(),
                today_tracks=[old_track],
                history_tracks=[],
            )
            cfg1 = make_config(
                root, daily_track_count=2, state_path=runner1 / "state.json"
            )
            self._prepare_and_push_plan(root, runner1, apple1, cfg1)

            hook_calls: list[tuple[str, list[str], list[str]]] = []

            def assert_remote_has_archive_intent(
                playlist_id: str, ids: list[str]
            ) -> None:
                plan = _remote_state(remote)["pending_update"]
                hook_calls.append(
                    (
                        playlist_id,
                        list(plan.get("archive_ambiguous") or []),
                        list(plan.get("append_ambiguous") or []),
                    )
                )

            apple1.before_add_hook = assert_remote_has_archive_intent
            # 历史歌单：第 1 次 GET（已有历史）正常；POST 后首次回读报错
            apple1.get_tracks_behaviors["history"] = [
                None,
                dj.AppleMusicError("模拟历史歌单首次回读报错"),
            ]
            with (
                mock.patch.dict(os.environ, {"STATE_BRANCH": "main"}),
                self.assertRaises(dj.PlanApplyError) as ctx1,
            ):
                dj.apply_pending_update(
                    cfg1,
                    apple1,  # type: ignore[arg-type]
                    today=date(2026, 12, 22),
                    sleep=lambda _: None,
                    remote_persist=True,
                )
            self.assertIn("近7天日推", str(ctx1.exception))
            self.assertIn("绝不重发", str(ctx1.exception))
            # 发历史归档 POST 前，远端已保存 archive_ambiguous=["101"] 与原 plan_id
            self.assertEqual(hook_calls, [("history", ["101"], [])])
            # Runner1：历史 POST 已生效但回读报错；今日歌单完全未动、未发今日 POST、未删旧歌
            self.assertEqual(
                [e[2] for e in apple1.events if e[0] == "add" and e[1] == "history"],
                [["101"]],
            )
            self.assertEqual(
                [e for e in apple1.events if e[0] == "add" and e[1] == "today"], []
            )
            self.assertEqual([t.catalog_id for t in apple1.playlists["today"]], ["101"])
            self.assertEqual(
                [e for e in apple1.events if e[0] == "remove" and e[1] == "today"], []
            )
            remote_plan = _remote_state(remote)["pending_update"]
            self.assertEqual(remote_plan["archive_ambiguous"], ["101"])
            self.assertEqual(remote_plan["append_ambiguous"], [])

            # 新 runner：首次读取历史歌单仍是旧列表（空），后续读取才看到已归档的 101
            runner2 = root / "runner2"
            _git(root, "clone", "-b", "main", str(remote), str(runner2))
            dj.sync_state_from_remote(repo_dir=runner2, branch="main")
            apple2 = FakeApple(
                search_results=_workflow_search_map(),
                today_tracks=list(apple1.playlists["today"]),  # 仍是 [101]
                history_tracks=list(apple1.playlists["history"]),  # 服务端已有 [101]
            )
            apple2.get_tracks_behaviors["history"] = [{"tracks": []}]
            cfg2 = make_config(
                root, daily_track_count=2, state_path=runner2 / "state.json"
            )
            with mock.patch.dict(os.environ, {"STATE_BRANCH": "main"}):
                code = dj.recover_pending_update(
                    cfg2,
                    apple2,  # type: ignore[arg-type]
                    today=date(2026, 12, 22),
                    sleep=lambda _: None,
                    remote_persist=True,
                )
            self.assertEqual(code, 0)
            # 历史归档没有第二次 POST；今日追加只发一次 POST，随后才移除旧歌并完成
            self.assertEqual(
                [e for e in apple2.events if e[0] == "add" and e[1] == "history"], []
            )
            self.assertEqual(
                [e[2] for e in apple2.events if e[0] == "add" and e[1] == "today"],
                [["201", "202"]],
            )
            history_catalogs = [t.catalog_id for t in apple2.playlists["history"]]
            self.assertEqual(history_catalogs, ["101"])
            self.assertEqual(history_catalogs.count("101"), 1)
            today_catalogs = [t.catalog_id for t in apple2.playlists["today"]]
            self.assertEqual(today_catalogs, ["201", "202"])
            self.assertEqual(
                [t.catalog_id for t in apple2.registry_today]
                if hasattr(apple2, "registry_today")
                else today_catalogs,
                ["201", "202"],
            )
            final = json.loads((runner2 / "state.json").read_text(encoding="utf-8"))
            self.assertIsNone(final["pending_update"])

    def test_runner_killed_immediately_after_post_new_runner_uses_remote_intent_without_repost(
        self,
    ):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            remote, _work, runner1 = self._init_remote_and_runner(root)
            old_track = lib_track("i.1", "101", "旧歌1", "旧艺人1")
            apple1 = FakeApple(
                search_results=_workflow_search_map(),
                today_tracks=[old_track],
                history_tracks=[],
            )
            cfg1 = make_config(
                root, daily_track_count=2, state_path=runner1 / "state.json"
            )
            self._prepare_and_push_plan(root, runner1, apple1, cfg1)
            # 历史归档正常；今日 POST 已生效后 runner 立即中断（BaseException，不执行任何失败处理/最终保存）
            apple1.add_behaviors = [("history", "normal"), ("today", "kill_after")]
            with (
                mock.patch.dict(os.environ, {"STATE_BRANCH": "main"}),
                self.assertRaises(KeyboardInterrupt),
            ):
                dj.apply_pending_update(
                    cfg1,
                    apple1,  # type: ignore[arg-type]
                    today=date(2026, 12, 22),
                    sleep=lambda _: None,
                    remote_persist=True,
                )
            self.assertEqual(
                [e[2] for e in apple1.events if e[0] == "add" and e[1] == "today"],
                [["201", "202"]],
            )
            # 远端在 POST 前已保存今日追加意图，即使 runner 来不及做任何后续处理
            remote_state = _remote_state(remote)
            self.assertIsNone(remote_state.get("last_completed_update"))
            self.assertEqual(
                remote_state["pending_update"]["append_ambiguous"], ["201", "202"]
            )
            self.assertIn("101", [t.catalog_id for t in apple1.playlists["today"]])

            # 另一个 runner 从远端意图状态启动
            runner2 = root / "runner2"
            _git(root, "clone", "-b", "main", str(remote), str(runner2))
            dj.sync_state_from_remote(repo_dir=runner2, branch="main")
            apple2 = FakeApple(
                search_results=_workflow_search_map(),
                today_tracks=list(apple1.playlists["today"]),
                history_tracks=list(apple1.playlists["history"]),
            )
            cfg2 = make_config(
                root, daily_track_count=2, state_path=runner2 / "state.json"
            )
            with mock.patch.dict(os.environ, {"STATE_BRANCH": "main"}):
                code = dj.recover_pending_update(
                    cfg2,
                    apple2,  # type: ignore[arg-type]
                    today=date(2026, 12, 22),
                    sleep=lambda _: None,
                    remote_persist=True,
                )
            self.assertEqual(code, 0)
            # 新 runner 不会重发未知批次
            self.assertEqual(
                [e for e in apple2.events if e[0] == "add" and e[1] == "today"], []
            )
            today_catalogs = [t.catalog_id for t in apple2.playlists["today"]]
            self.assertEqual(today_catalogs, ["201", "202"])
            self.assertEqual(today_catalogs.count("201"), 1)
            self.assertEqual(today_catalogs.count("202"), 1)
            self.assertIsNone(
                json.loads((runner2 / "state.json").read_text(encoding="utf-8"))[
                    "pending_update"
                ]
            )


class WorkflowFailurePersistenceTests(unittest.TestCase):
    def test_recover_failure_marker_is_committable_but_summary_never_shows_success(
        self,
    ):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            remote = root / "remote.git"
            work = root / "author"
            runner = root / "runner"
            _git(root, "init", "--bare", str(remote))
            _git(remote, "symbolic-ref", "HEAD", "refs/heads/main")
            _git(root, "init", "-b", "main", str(work))
            _git(work, "config", "user.name", "Test Author")
            _git(work, "config", "user.email", "author@example.com")
            state = state_with_pending(
                make_plan(plan_date="2026-12-22", plan_id="recover-fail-plan")
            )
            dj.save_state(work / "state.json", state)
            _git(work, "add", "state.json")
            _git(work, "commit", "-m", "pending plan")
            _git(work, "remote", "add", "origin", str(remote))
            _git(work, "push", "-u", "origin", "main")
            _git(root, "clone", "-b", "main", str(remote), str(runner))
            _git(runner, "config", "user.name", "Test Runner")
            _git(runner, "config", "user.email", "runner@example.com")

            apple = FakeApple(
                search_results=_workflow_search_map(),
                today_tracks=[lib_track("i.1", "101", "旧歌1", "旧艺人1")],
                history_tracks=[],
            )
            # 今日追加 POST 结果不确定：不实际写入但也不属于“明确拒绝”，保持未确认状态
            apple.add_behaviors = [("today", "partial_after:0")]
            cfg = make_config(
                root, daily_track_count=2, state_path=runner / "state.json"
            )
            summary_file = root / "summary.json"
            with (
                mock.patch.dict(
                    os.environ,
                    {
                        "STATE_BRANCH": "main",
                        "DAILY_DJ_SUMMARY_FILE": str(summary_file),
                    },
                ),
                self.assertRaises(dj.PlanApplyError),
            ):
                dj.recover_pending_update(
                    cfg,
                    apple,  # type: ignore[arg-type]
                    today=date(2026, 12, 22),
                    sleep=lambda _: None,
                    remote_persist=True,
                )
            # 恢复失败但产生了新标记：本地 state.json 已保存 append_ambiguous
            local_plan = json.loads(
                (runner / "state.json").read_text(encoding="utf-8")
            )["pending_update"]
            self.assertEqual(local_plan["append_ambiguous"], ["201", "202"])
            # 对应工作流即使 Recover 失败也会执行的 Commit and push recovery state：
            # 该提交/推送应能成功持久化标记
            dj.persist_state_to_remote(runner / "state.json", branch="main")
            remote_plan = _remote_state(remote)["pending_update"]
            self.assertEqual(remote_plan["append_ambiguous"], ["201", "202"])
            self.assertEqual(remote_plan["plan_id"], "recover-fail-plan")

            # 摘要：恢复失败 + 标记已推送 -> 仍显示执行中断/Apple 未确认，绝不显示成功
            summary = json.loads(summary_file.read_text(encoding="utf-8"))
            markdown = dj.render_run_summary(
                summary,
                prepare_outcome="skipped",
                apply_outcome="skipped",
                git_recovery_status="confirmed",
                git_plan_status="",
                git_final_status="",
            )
            self.assertIn("执行中断，恢复计划保留待续跑", markdown)
            self.assertIn("未确认（执行中断，恢复计划已保留）", markdown)
            self.assertNotIn("已执行并完成回读核对", markdown)
            self.assertIn("恢复记录：已推送确认", markdown)


class RecoveryStageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name)
        self.state_path = self.tmp_path / "state.json"
        self.old_plan = make_plan(plan_date="2026-12-22", plan_id="old-plan-777")
        dj.save_state(self.state_path, state_with_pending(self.old_plan))

    def test_prepare_with_cross_day_pending_performs_zero_apple_writes(self):
        before = self.state_path.read_bytes()
        apple = FakeApple(today_tracks=[lib_track("i.1", "101", "旧歌1", "旧艺人1")])
        llm = FakeLLM(
            llm_payload(
                [
                    ("怪獣の花唄", "Vaundy", "preference"),
                    ("新曲A", "新艺人A", "adjacent"),
                ],
                theme="今天的新计划",
                intro="不应在 prepare 阶段生成",
            )
        )
        summary_file = self.tmp_path / "summary.json"
        cfg = make_config(self.tmp_path, daily_track_count=2)
        with mock.patch.dict(
            "os.environ", {"DAILY_DJ_SUMMARY_FILE": str(summary_file)}
        ):
            code = dj.prepare_update(
                cfg,
                apple,  # type: ignore[arg-type]
                llm,  # type: ignore[arg-type]
                today=date(2026, 12, 23),
                sleep=lambda _: None,
            )
        self.assertEqual(code, 0)
        # 直接 --prepare 遇到跨日 pending：零 Apple 写入（甚至不读画像/曲库）、不调用 LLM、不改 state
        self.assertEqual(apple.events, [])
        self.assertEqual(llm.calls, [])
        self.assertEqual(self.state_path.read_bytes(), before)
        persisted = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertEqual(persisted["pending_update"]["plan_id"], "old-plan-777")
        self.assertEqual(
            json.loads(summary_file.read_text(encoding="utf-8"))["action"],
            "recovery_required",
        )

    def test_run_pipeline_recovers_old_plan_then_today_llm_failure_keeps_recovered_state(
        self,
    ):
        apple = FakeApple(
            search_results={},
            today_tracks=[lib_track("i.1", "101", "旧歌1", "旧艺人1")],
            history_tracks=[],
        )
        llm = FakeLLM(dj.LLMError("今天选歌时 LLM 失败"))
        cfg = make_config(self.tmp_path, daily_track_count=2)
        with self.assertRaises(dj.LLMError):
            dj.run_pipeline(
                cfg,
                apple,  # type: ignore[arg-type]
                llm,  # type: ignore[arg-type]
                today=date(2026, 12, 23),
                sleep=lambda _: None,
                printer=lambda _: None,
            )
        # 旧计划已通过恢复阶段执行并立即落盘；随后当天 LLM 失败不会把它变回 pending
        persisted = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertIsNone(persisted["pending_update"])
        self.assertEqual(
            persisted["last_completed_update"],
            {
                "date": "2026-12-22",
                "completed_at": "2026-12-23",
                "track_count": 2,
                "category_counts": {"preference": 1, "adjacent": 1, "wild": 0},
                "plan_id": "old-plan-777",
            },
        )
        self.assertEqual(persisted["last_run"]["date"], "2026-12-22")
        self.assertEqual(persisted["last_run"]["theme"], "旧计划主题")
        self.assertEqual(
            persisted["last_today_tracks"],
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
        self.assertEqual(
            [t.catalog_id for t in apple.playlists["today"]], ["201", "202"]
        )
        self.assertEqual([t.catalog_id for t in apple.playlists["history"]], ["101"])
        self.assertEqual(
            apple.description, "[2026-12-22] 旧计划主题 — 跨日未完成的旧计划"
        )
        # 仅调用了一次 LLM（今天选歌阶段失败），恢复阶段本身不需要 LLM
        self.assertEqual(len(llm.calls), 1)

    def test_recovery_failure_stops_day_before_any_llm_call(self):
        apple = FakeApple(today_tracks=[lib_track("i.1", "101", "旧歌1", "旧艺人1")])
        # 今日追加请求异常（结果不确定，确认窗口后仍缺失）-> 恢复失败，应阻止进入今天 Prepare
        apple.add_behaviors = [("today", "raise_before")]
        llm = FakeLLM(
            llm_payload(
                [
                    ("怪獣の花唄", "Vaundy", "preference"),
                    ("新曲A", "新艺人A", "adjacent"),
                ],
                theme="不应该走到这里",
                intro="不应该走到这里",
            )
        )
        cfg = make_config(self.tmp_path, daily_track_count=2)
        with self.assertRaises(dj.PlanApplyError):
            dj.run_pipeline(
                cfg,
                apple,  # type: ignore[arg-type]
                llm,  # type: ignore[arg-type]
                today=date(2026, 12, 23),
                sleep=lambda _: None,
                printer=lambda _: None,
            )
        self.assertEqual(llm.calls, [])
        persisted = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertEqual(persisted["pending_update"]["plan_id"], "old-plan-777")
        self.assertEqual(
            persisted["pending_update"]["append_ambiguous"], ["201", "202"]
        )
        self.assertIn("101", [t.catalog_id for t in apple.playlists["today"]])


if __name__ == "__main__":
    unittest.main()
