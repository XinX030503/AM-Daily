"""P1 回归测试：滑删可纠正、反馈变化计数、最终选歌 60/30/10。"""

from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path
from typing import Any

from test_daily_dj import (
    FakeApple,
    FakeLLM,
    catalog_song,
    lib_track,
    llm_payload,
    make_config,
)

import daily_dj as dj


class SwipeCorrectionTests(unittest.TestCase):
    def _base_state(self) -> dict[str, Any]:
        state = dj.empty_state()
        state["last_today_tracks"] = [
            {
                "catalog_id": str(i),
                "title": f"Song {i}",
                "artist": f"Artist {i}",
                "date": "2026-12-21",
            }
            for i in range(1, 6)
        ]
        return state

    def test_swipe_only_blacklist_is_lifted_by_later_favorite_but_explicit_stays(self):
        state = self._base_state()
        today = date(2026, 12, 22)
        current = [
            lib_track("i.3", "3"),
            lib_track("i.4", "4"),
            lib_track("i.5", "5"),
        ]  # 1/2 被滑删（40%）
        apple = FakeApple()
        first = dj.scan_feedback(
            apple,
            state,
            today=today,
            current_today_tracks=current,  # type: ignore[arg-type]
        )
        self.assertEqual({e.catalog_id for e in first.dislikes}, {"1", "2"})
        self.assertEqual(state["permanent_blacklist"], ["1", "2"])
        self.assertEqual(
            state["permanent_blacklist_sources"],
            {"1": "removed_only", "2": "removed_only"},
        )

        # 1 后来被星标（即使仍被滑删）-> like 并解除弱滑删屏蔽
        apple2 = FakeApple()
        apple2.rating_values = {"1": 1}
        second = dj.scan_feedback(
            apple2,
            state,
            today=today,
            current_today_tracks=current,  # type: ignore[arg-type]
        )
        self.assertEqual(second.lifted_permanent, ["1"])
        self.assertEqual(state["permanent_blacklist"], ["2"])
        self.assertEqual(state["permanent_blacklist_sources"], {"2": "removed_only"})
        entry_1 = next(e for e in state["feedback_log"] if e["catalog_id"] == "1")
        self.assertEqual(entry_1["signal"], "like")
        self.assertEqual(entry_1["reasons"], ["favorited", "removed_from_today"])
        self.assertNotIn(
            "1", {e.catalog_id for e in dj.get_permanent_blacklist_entries(state)}
        )
        self.assertIn(
            "2", {e.catalog_id for e in dj.get_permanent_blacklist_entries(state)}
        )

        # 2 被显式“减少推荐”（同时入库）-> 升级为 explicit 永久屏蔽
        apple3 = FakeApple()
        apple3.rating_values = {"1": 1, "2": -1}
        apple3.library_presence = {"2": True}
        dj.scan_feedback(apple3, state, today=today, current_today_tracks=current)  # type: ignore[arg-type]
        self.assertEqual(state["permanent_blacklist"], ["2"])
        self.assertEqual(state["permanent_blacklist_sources"], {"2": "explicit"})
        entry_2 = next(e for e in state["feedback_log"] if e["catalog_id"] == "2")
        self.assertEqual(entry_2["signal"], "dislike")
        self.assertEqual(
            entry_2["reasons"], ["disliked", "added_to_library", "removed_from_today"]
        )

        # 显式减少推荐后即使再点星标，也不解除永久屏蔽
        apple4 = FakeApple()
        apple4.rating_values = {"1": 1, "2": 1}
        fourth = dj.scan_feedback(
            apple4,
            state,
            today=today,
            current_today_tracks=current,  # type: ignore[arg-type]
        )
        self.assertEqual(fourth.lifted_permanent, [])
        self.assertEqual(state["permanent_blacklist"], ["2"])
        self.assertEqual(state["permanent_blacklist_sources"], {"2": "explicit"})
        entry_2 = next(e for e in state["feedback_log"] if e["catalog_id"] == "2")
        self.assertEqual(entry_2["signal"], "like")

    def test_legacy_blacklist_without_source_is_never_auto_lifted(self):
        state = self._base_state()
        state["permanent_blacklist"] = ["1", "2"]
        # 没有 permanent_blacklist_sources：旧黑名单来源未知，保留原有屏蔽
        apple = FakeApple()
        apple.rating_values = {"1": 1, "2": -1}
        result = dj.scan_feedback(
            apple,
            state,
            today=date(2026, 12, 22),
            current_today_tracks=[
                lib_track("i.3", "3"),
                lib_track("i.4", "4"),
                lib_track("i.5", "5"),
            ],  # type: ignore[arg-type]
        )
        self.assertEqual(result.lifted_permanent, [])
        self.assertEqual(state["permanent_blacklist"], ["1", "2"])
        # 1 来源仍未知（不在 sources 中），2 获得显式 disliked 来源
        self.assertEqual(state["permanent_blacklist_sources"], {"2": "explicit"})

    def test_incomplete_presence_result_is_unknown_and_does_not_blacklist_swipe(self):
        class PartialPresenceApple(FakeApple):
            def check_library_presence(self, catalog_ids, *, kind="songs"):
                # 结果不完整：只返回了 1，缺少 2
                return {"1": False}

        state = self._base_state()
        apple = PartialPresenceApple()
        result = dj.scan_feedback(
            apple,
            state,
            today=date(2026, 12, 22),
            current_today_tracks=[
                lib_track("i.3", "3"),
                lib_track("i.4", "4"),
                lib_track("i.5", "5"),
            ],  # type: ignore[arg-type]
        )
        classified = {e.catalog_id: e for e in result.updated_entries}
        self.assertIn("1", classified)
        self.assertEqual(classified["1"].signal, "dislike")
        self.assertNotIn("2", classified)  # 入库结果缺失，未知不能当作未入库
        self.assertEqual(state["permanent_blacklist"], ["1"])
        self.assertIn("入库状态查询不完整", result.degraded)

    def test_lifted_song_can_be_selected_again(self):
        state = self._base_state()
        current = [lib_track("i.3", "3"), lib_track("i.4", "4"), lib_track("i.5", "5")]
        dj.scan_feedback(
            FakeApple(), state, today=date(2026, 12, 22), current_today_tracks=current
        )  # type: ignore[arg-type]
        apple = FakeApple()
        apple.rating_values = {"1": 1}
        dj.scan_feedback(
            apple, state, today=date(2026, 12, 22), current_today_tracks=current
        )  # type: ignore[arg-type]
        permanent = dj.ExclusionIndex.from_entries(
            dj.get_permanent_blacklist_entries(state)
        )
        # 2 仍在弱滑删黑名单中应被过滤；1 已解除屏蔽可重新入选
        apple2 = FakeApple(
            search_results={
                ("Song 1", "Artist 1"): [catalog_song("1", "Song 1", "Artist 1")],
                ("Song 2", "Artist 2"): [catalog_song("2", "Song 2", "Artist 2")],
            }
        )
        picks = dj.select_valid_tracks(
            [
                dj.RecommendationCandidate("Song 2", "Artist 2", category="preference"),
                dj.RecommendationCandidate("Song 1", "Artist 1", category="preference"),
            ],
            apple=apple2,  # type: ignore[arg-type]
            daily_track_count=1,
            blacklist=dj.ExclusionIndex(),
            recent=dj.ExclusionIndex(),
            permanent=permanent,
            sleep=lambda _: None,
        )
        self.assertEqual([p.catalog_id for p in picks], ["1"])


class FeedbackChangeTrackingTests(unittest.TestCase):
    def _state_with_recommendation(self) -> dict[str, Any]:
        state = dj.empty_state()
        state["recommended"] = {
            "1": {
                "catalog_id": "1",
                "title": "Song 1",
                "artist": "Artist 1",
                "recommended_date": "2026-12-21",
            }
        }
        return state

    def test_repeated_same_feedback_does_not_refresh_date_or_count(self):
        state = self._state_with_recommendation()
        state["feedback_log"] = [
            {
                "catalog_id": "1",
                "title": "Song 1",
                "artist": "Artist 1",
                "signal": "like",
                "reasons": ["favorited"],
                "updated_at": "2026-12-10",
                "change_seq": 1,
            }
        ]
        apple = FakeApple()
        apple.rating_values = {"1": 1}
        for day in (date(2026, 12, 22), date(2026, 12, 25)):
            dj.scan_feedback(apple, state, today=day, current_today_tracks=None)  # type: ignore[arg-type]
            self.assertEqual(len(state["feedback_log"]), 1)
            entry = state["feedback_log"][0]
            self.assertEqual(entry["updated_at"], "2026-12-10")
            self.assertEqual(entry["change_seq"], 1)
            self.assertEqual(dj._feedback_total_changes(state["feedback_log"]), 1)
            self.assertFalse(dj.should_update_taste_profile(state))

    def test_signal_reversal_counts_as_new_change(self):
        state = self._state_with_recommendation()
        state["feedback_log"] = [
            {
                "catalog_id": "1",
                "title": "Song 1",
                "artist": "Artist 1",
                "signal": "like",
                "reasons": ["favorited"],
                "updated_at": "2026-12-10",
                "change_seq": 1,
            }
        ]
        apple = FakeApple()
        apple.rating_values = {"1": -1}
        dj.scan_feedback(
            apple, state, today=date(2026, 12, 22), current_today_tracks=None
        )  # type: ignore[arg-type]
        entry = state["feedback_log"][0]
        self.assertEqual(entry["signal"], "dislike")
        self.assertEqual(entry["updated_at"], "2026-12-22")
        self.assertEqual(entry["change_seq"], 2)
        self.assertEqual(state["permanent_blacklist"], ["1"])
        self.assertEqual(state["permanent_blacklist_sources"], {"1": "explicit"})

        # 反向 again -> 又算一次变化；显式来源不会因变回 like 而解除黑名单
        apple.rating_values = {"1": 1}
        dj.scan_feedback(
            apple, state, today=date(2026, 12, 23), current_today_tracks=None
        )  # type: ignore[arg-type]
        entry = state["feedback_log"][0]
        self.assertEqual(entry["signal"], "like")
        self.assertEqual(entry["updated_at"], "2026-12-23")
        self.assertEqual(entry["change_seq"], 3)
        self.assertEqual(state["permanent_blacklist"], ["1"])

    def test_flips_trigger_profile_after_15_pending_changes_and_failure_keeps_pending(
        self,
    ):
        state = dj.empty_state()
        state["feedback_log"] = [
            {
                "catalog_id": str(i),
                "title": f"Song {i}",
                "artist": f"Artist {i}",
                "signal": "like" if i % 2 else "dislike",
                "reasons": ["favorited" if i % 2 else "disliked"],
                "updated_at": "2026-12-10",
                "change_seq": i,
            }
            for i in range(1, 6)
        ]
        state["taste_profile"] = {
            "summary": "旧版画像",
            "updated_at": "2026-12-10",
            "processed_feedback_count": 5,
        }
        # 14 次同一首歌信号翻转 -> 累计变化 19，待处理 14 < 15，不触发
        for i in range(14):
            signal = "dislike" if i % 2 == 0 else "like"
            entry = dj.FeedbackEntry(
                catalog_id="1",
                title="Song 1",
                artist="Artist 1",
                signal=signal,
                reasons=("disliked",) if signal == "dislike" else ("favorited",),
                updated_at=f"2026-12-{11 + i // 2:02d}",
            )
            dj._upsert_feedback_entries(state, [entry])
        self.assertEqual(dj._feedback_total_changes(state["feedback_log"]), 19)
        self.assertFalse(dj.should_update_taste_profile(state))

        # 第 15 次翻转 -> 累计变化 20，待处理 15，触发画像压缩
        final_signal = "dislike"  # 第 15 次翻转后 cid=1 变为 dislike
        dj._upsert_feedback_entries(
            state,
            [
                dj.FeedbackEntry(
                    catalog_id="1",
                    title="Song 1",
                    artist="Artist 1",
                    signal=final_signal,
                    reasons=("disliked",),
                    updated_at="2026-12-22",
                )
            ],
        )
        self.assertEqual(dj._feedback_total_changes(state["feedback_log"]), 20)
        self.assertTrue(dj.should_update_taste_profile(state))

        # 画像调用失败：旧画像与 processed=5 保留，待处理变化留到下次
        failed = dj.maybe_update_taste_profile(
            FakeLLM(dj.LLMError("画像 503")),  # type: ignore[arg-type]
            state,
            today=date(2026, 12, 22),
            recent_library_items=[],
        )
        self.assertTrue(failed.triggered)
        self.assertFalse(failed.updated)
        self.assertEqual(state["taste_profile"]["summary"], "旧版画像")
        self.assertEqual(state["taste_profile"]["processed_feedback_count"], 5)
        self.assertTrue(dj.should_update_taste_profile(state))

        # 下次成功：处理全部待处理变化，processed 推进到 20
        llm = FakeLLM({"summary": "新版画像：更新后的品味总结。"})
        ok = dj.maybe_update_taste_profile(
            llm,
            state,
            today=date(2026, 12, 23),
            recent_library_items=[],
        )
        self.assertTrue(ok.updated)
        self.assertEqual(state["taste_profile"]["processed_feedback_count"], 20)
        self.assertEqual(state["taste_profile"]["updated_at"], "2026-12-23")
        self.assertIn("Song 1 — Artist 1", llm.calls[0][1])
        self.assertIn("旧版画像", llm.calls[0][1])
        self.assertFalse(dj.should_update_taste_profile(state))

    def test_first_trigger_can_be_reached_by_flips_of_one_song(self):
        state = dj.empty_state()
        for i in range(5):
            signal = "like" if i % 2 == 0 else "dislike"
            dj._upsert_feedback_entries(
                state,
                [
                    dj.FeedbackEntry(
                        catalog_id="same-song",
                        title="Same Song",
                        artist="Same Artist",
                        signal=signal,
                        reasons=("favorited",) if signal == "like" else ("disliked",),
                        updated_at=f"2026-12-{20 + i:02d}",
                    )
                ],
            )
        # 同一首歌 5 次实际变化：feedback_log 只有 1 条，但累计变化为 5，首次即可触发
        self.assertEqual(len(state["feedback_log"]), 1)
        self.assertEqual(dj._feedback_total_changes(state["feedback_log"]), 5)
        self.assertTrue(dj.should_update_taste_profile(state))
        batch = dj._select_feedback_batch(state["feedback_log"], 0)
        self.assertEqual(len(batch), 1)
        self.assertEqual(batch[0].signal, "like")


def _group(prefix: str, category: str, count: int, start: int = 0):
    candidates: list[dj.RecommendationCandidate] = []
    results: dict[Any, Any] = {}
    for i in range(start, start + count):
        title = f"{prefix} Song {i}"
        artist = f"{prefix} Artist {i}"
        cid = f"{prefix.lower()}-cid-{i}"
        candidates.append(dj.RecommendationCandidate(title, artist, category=category))
        results[(title, artist)] = [catalog_song(cid, title, artist)]
    return candidates, results


class FinalQuotaSelectionTests(unittest.TestCase):
    def test_final_selection_enforces_60_30_10_when_initial_candidates_are_skewed(self):
        target = 20
        pref_c, pref_r = _group("Pref", "preference", 18)
        adj_c, adj_r = _group("Adj", "adjacent", 4)
        wild_c, wild_r = _group("Wild", "wild", 10)
        candidates = pref_c + adj_c + wild_c  # 顺序偏斜：贴合档全部排在前面
        apple = FakeApple(search_results={**pref_r, **adj_r, **wild_r})
        topup_calls: list[tuple[dict[str, int], int]] = []

        def top_up(deficits, selected, requested_total):
            topup_calls.append((dict(deficits), requested_total))
            extra_c, extra_r = _group("TopAdj", "adjacent", 5)
            apple.search_results.update(extra_r)
            return extra_c

        report = dj.select_valid_tracks_report(
            candidates,
            apple=apple,  # type: ignore[arg-type]
            daily_track_count=target,
            blacklist=dj.ExclusionIndex(),
            recent=dj.ExclusionIndex(),
            sleep=lambda _: None,
            top_up=top_up,
        )
        self.assertEqual(
            report.quota_counts, {"preference": 12, "adjacent": 6, "wild": 2}
        )
        self.assertEqual(
            report.actual_counts, {"preference": 12, "adjacent": 6, "wild": 2}
        )
        self.assertEqual(len(report.picks), 20)
        self.assertTrue(report.top_up_used)
        self.assertEqual(
            topup_calls, [({"preference": 0, "adjacent": 2, "wild": 0}, 5)]
        )
        self.assertFalse(report.fallback_used)
        # 最终 20 首的落盘顺序按分类配额排列：12 贴合 + 6 关联 + 2 大胆
        cats = [dj._pick_category(p.category) for p in report.picks]
        self.assertEqual(cats.count("preference"), 12)
        self.assertEqual(cats.count("adjacent"), 6)
        self.assertEqual(cats.count("wild"), 2)
        self.assertEqual(cats[:12], ["preference"] * 12)
        self.assertEqual(cats[12:18], ["adjacent"] * 6)
        self.assertEqual(cats[18:], ["wild"] * 2)

    def test_top_up_once_then_other_category_fills_and_actual_ratio_is_recorded(self):
        pref_c, pref_r = _group("Pref", "preference", 17)
        adj_c, adj_r = _group("Adj", "adjacent", 2)
        wild_c, wild_r = _group("Wild", "wild", 2)
        apple = FakeApple(search_results={**pref_r, **adj_r, **wild_r})
        topup_calls = {"n": 0}

        def top_up(deficits, selected, requested_total):
            topup_calls["n"] += 1
            extra_c, extra_r = _group("TopAdj", "adjacent", 2)
            apple.search_results.update(extra_r)
            return extra_c

        report = dj.select_valid_tracks_report(
            pref_c + adj_c + wild_c,
            apple=apple,  # type: ignore[arg-type]
            daily_track_count=20,
            blacklist=dj.ExclusionIndex(),
            recent=dj.ExclusionIndex(),
            sleep=lambda _: None,
            top_up=top_up,
        )
        # 只补选一次，仍缺 2 个关联档 -> 用其他档（贴合档剩余候选）补齐
        self.assertEqual(topup_calls["n"], 1)
        self.assertTrue(report.top_up_used)
        self.assertEqual(report.top_up_requested, {"adjacent": 7})
        self.assertTrue(report.fallback_used)
        self.assertEqual(report.fallback_added, {"preference": 2})
        self.assertEqual(
            report.actual_counts, {"preference": 14, "adjacent": 4, "wild": 2}
        )
        self.assertEqual(len(report.picks), 20)
        self.assertAlmostEqual(report.actual_ratio["preference"], 0.7, places=2)
        self.assertAlmostEqual(report.actual_ratio["adjacent"], 0.2, places=2)
        self.assertAlmostEqual(report.actual_ratio["wild"], 0.1, places=2)

    def test_top_up_candidates_still_obey_blacklist_library_and_artist_limits(self):
        apple = FakeApple(
            search_results={
                ("P Song", "P Artist"): [catalog_song("p-id", "P Song", "P Artist")],
                ("Bad Catalog", "Adj Artist X"): [],
                ("Blocked Topup", "Blocked Artist"): [
                    catalog_song("blocked-id", "Blocked Topup", "Blocked Artist")
                ],
                ("Lib Topup", "Lib Artist"): [
                    catalog_song("lib-id", "Lib Topup", "Lib Artist")
                ],
                ("W Song", "W Artist"): [catalog_song("w-id", "W Song", "W Artist")],
                ("Real Adj", "Real Adj Artist"): [
                    catalog_song("real-adj-id", "Real Adj", "Real Adj Artist")
                ],
            }
        )
        initial = [
            dj.RecommendationCandidate("P Song", "P Artist", category="preference"),
            dj.RecommendationCandidate(
                "Bad Catalog", "Adj Artist X", category="adjacent"
            ),
            dj.RecommendationCandidate("W Song", "W Artist", category="wild"),
        ]
        topup = [
            # 与已入选 P Artist 同艺人 -> 必须被拒绝
            dj.RecommendationCandidate("Dup Artist", "P Artist", category="adjacent"),
            # 永久黑名单（按指纹预过滤）
            dj.RecommendationCandidate(
                "Blocked Topup", "Blocked Artist", category="adjacent"
            ),
            # 曲库返回 catalog_id 命中资料库刚入库 -> 必须被拒绝
            dj.RecommendationCandidate("Lib Topup", "Lib Artist", category="adjacent"),
            # 唯一合格补选
            dj.RecommendationCandidate(
                "Real Adj", "Real Adj Artist", category="adjacent"
            ),
        ]
        permanent = dj.ExclusionIndex.from_entries(
            [dj.BlacklistEntry("blocked-id", "Blocked Topup", "Blocked Artist", "")]
        )
        calls = {"n": 0}

        def top_up(deficits, selected, requested_total):
            calls["n"] += 1
            return topup

        report = dj.select_valid_tracks_report(
            initial,
            apple=apple,  # type: ignore[arg-type]
            daily_track_count=3,
            blacklist=dj.ExclusionIndex(),
            recent=dj.ExclusionIndex(),
            sleep=lambda _: None,
            permanent=permanent,
            library_added_ids={"lib-id"},
            top_up=top_up,
        )
        self.assertEqual(calls["n"], 1)
        self.assertEqual(
            [(p.catalog_id, p.category) for p in report.picks],
            [("p-id", "preference"), ("real-adj-id", "adjacent"), ("w-id", "wild")],
        )
        self.assertEqual(
            report.actual_counts, {"preference": 1, "adjacent": 1, "wild": 1}
        )
        # 同艺人/永久黑名单在搜索前即被拦截；资料库刚入库经曲库搜索后按 catalog_id 拦截
        self.assertIn(("Lib Topup", "Lib Artist"), apple.search_terms)
        self.assertIn(("Real Adj", "Real Adj Artist"), apple.search_terms)
        self.assertNotIn(("Dup Artist", "P Artist"), apple.search_terms)
        self.assertNotIn(("Blocked Topup", "Blocked Artist"), apple.search_terms)

    def test_other_target_counts_reuse_allocate_categories(self):
        for target in (1, 2, 3, 5, 11):
            quotas = dj.allocate_categories(target)
            pref_c, pref_r = _group(f"P{target}", "preference", quotas["preference"])
            adj_c, adj_r = _group(f"A{target}", "adjacent", quotas["adjacent"])
            wild_c, wild_r = _group(f"W{target}", "wild", quotas["wild"])
            extra_c, extra_r = _group(f"E{target}", "preference", 2)
            apple = FakeApple(search_results={**pref_r, **adj_r, **wild_r, **extra_r})
            report = dj.select_valid_tracks_report(
                pref_c + adj_c + wild_c + extra_c,
                apple=apple,  # type: ignore[arg-type]
                daily_track_count=target,
                blacklist=dj.ExclusionIndex(),
                recent=dj.ExclusionIndex(),
                sleep=lambda _: None,
            )
            self.assertEqual(report.quota_counts, quotas)
            self.assertEqual(report.actual_counts, quotas)
            self.assertEqual(len(report.picks), target)

    def test_total_shortfall_after_single_top_up_keeps_old_playlist(self):
        with tempfile.TemporaryDirectory() as td:
            state_path = Path(td) / "state.json"
            base_state = {
                "version": 1,
                "recommended": {},
                "history": [],
                "last_run": {"date": "2026-12-21"},
                "last_today_tracks": [],
            }
            dj.save_state(state_path, base_state)
            before = state_path.read_bytes()
            old_track = lib_track("i.old", "101", "旧歌", "旧艺人")
            apple = FakeApple(
                search_results={
                    ("Lemon", "米津玄師"): [catalog_song("201", "Lemon", "米津玄師")],
                    ("夜に駆ける", "YOASOBI"): [
                        catalog_song("202", "夜に駆ける", "YOASOBI")
                    ],
                    ("Ghost Wild", "Nobody"): [],
                    ("Ghost Topup", "Nobody 2"): [],
                },
                today_tracks=[old_track],
                history_tracks=[],
            )
            initial_payload = llm_payload(
                [
                    ("Lemon", "米津玄師", "preference"),
                    ("夜に駆ける", "YOASOBI", "adjacent"),
                    ("Ghost Wild", "Nobody", "wild"),
                ],
                theme="不足测试",
                intro="补选后仍不足",
            )
            topup_payload = llm_payload(
                [("Ghost Topup", "Nobody 2", "wild")],
                theme="补选",
                intro="补选候选也无效",
            )
            llm = FakeLLM(payloads=[initial_payload, topup_payload])
            cfg = make_config(Path(td), daily_track_count=3)
            with self.assertRaises(dj.DailyDJError):
                dj.run_pipeline(
                    cfg,
                    apple,  # type: ignore[arg-type]
                    llm,  # type: ignore[arg-type]
                    today=date(2026, 12, 22),
                    sleep=lambda _: None,
                    printer=lambda _: None,
                )
            # 初次选歌 + 仅一次补选
            self.assertEqual(len(llm.calls), 2)
            self.assertEqual([t.catalog_id for t in apple.playlists["today"]], ["101"])
            self.assertEqual(
                [e for e in apple.events if e[0] in {"add", "remove", "patch"}], []
            )
            # 未达到门槛：不生成、不持久化任何更新计划
            self.assertEqual(state_path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
