"""反馈闭环 / 资料库新增感知 / 动态品味画像的增量测试。"""

from __future__ import annotations

import json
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
)

import daily_dj as dj


def fb_entry(
    cid: str,
    signal: str = "like",
    *,
    title: str = "",
    artist: str = "",
    reasons: tuple[str, ...] = (),
    updated_at: str = "2026-12-20",
) -> dj.FeedbackEntry:
    return dj.FeedbackEntry(
        catalog_id=cid,
        title=title or f"Song {cid}",
        artist=artist or f"Artist {cid}",
        signal=signal,
        reasons=reasons or (("favorited",) if signal == "like" else ("disliked",)),
        updated_at=updated_at,
    )


# ---------------------------------------------------------------------------
# state.json 迁移与兼容
# ---------------------------------------------------------------------------


class StateMigrationTests(unittest.TestCase):
    def test_legacy_state_without_new_fields_is_migrated_and_unknown_fields_preserved(
        self,
    ):
        legacy = {
            "version": 1,
            "recommended": {
                "123": {
                    "catalog_id": "123",
                    "title": "旧推荐",
                    "artist": "旧艺人",
                    "recommended_date": "2026-12-20",
                }
            },
            "history": [{"catalog_id": "100", "archived_date": "2026-12-19"}],
            "history_pool": [{"catalog_id": "pool-1", "archived_date": "2026-12-01"}],
            "recent_recommended": ["old-a", "old-b"],
            "last_run": {"date": "2026-12-20"},
            "custom_legacy_field": {"keep": True},
        }
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "state.json"
            path.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
            state = dj.load_state(path)
        self.assertEqual(state["recommended"], legacy["recommended"])
        self.assertEqual(state["history"], legacy["history"])
        self.assertEqual(state["last_run"], {"date": "2026-12-20"})
        # 原有/未知字段原样保留
        self.assertEqual(state["history_pool"], legacy["history_pool"])
        self.assertEqual(state["recent_recommended"], legacy["recent_recommended"])
        self.assertEqual(state["custom_legacy_field"], {"keep": True})
        # 新字段自动补默认值
        self.assertEqual(state["last_today_tracks"], [])
        self.assertEqual(state["feedback_log"], [])
        self.assertEqual(state["permanent_blacklist"], [])
        self.assertEqual(state["recent_library_adds"], [])
        self.assertEqual(
            state["taste_profile"],
            {"summary": "", "updated_at": "", "processed_feedback_count": 0},
        )

    def test_new_fields_are_normalized_and_malformed_ones_degrade_to_defaults(self):
        raw = {
            "version": 1,
            "recommended": {},
            "history": [],
            "last_today_tracks": [
                {"catalog_id": "1", "title": "A", "artist": "a", "date": "2026-12-21"},
                {"catalog_id": "1", "title": "dup", "artist": "a"},
                "bad",
            ],
            "feedback_log": [
                {"catalog_id": "1", "signal": "like", "reasons": ["favorited"]},
                {
                    "catalog_id": "1",
                    "signal": "dislike",
                    "reasons": ["disliked", "disliked"],
                },
                {"catalog_id": "2", "signal": "weird"},
            ],
            "permanent_blacklist": ["1", "1", "", "2"],
            "recent_library_adds": [
                {
                    "catalog_id": "55",
                    "title": "Album",
                    "kind": "library-albums",
                    "last_seen": "2026-12-20",
                },
                {"title": "no catalog id"},
            ],
            "taste_profile": {
                "summary": " 画像 ",
                "updated_at": "2026-12-20",
                "processed_feedback_count": "3",
            },
            "history_pool": ["kept"],
        }
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "state.json"
            path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
            state = dj.load_state(path)
        self.assertEqual(len(state["last_today_tracks"]), 1)
        self.assertEqual(state["last_today_tracks"][0]["date"], "2026-12-21")
        self.assertEqual(len(state["feedback_log"]), 1)
        self.assertEqual(state["feedback_log"][0]["signal"], "dislike")
        self.assertEqual(state["feedback_log"][0]["reasons"], ["disliked"])
        self.assertEqual(state["permanent_blacklist"], ["1", "2"])
        self.assertEqual(len(state["recent_library_adds"]), 1)
        self.assertEqual(state["recent_library_adds"][0]["kind"], "album")
        self.assertEqual(state["taste_profile"]["processed_feedback_count"], 3)
        self.assertEqual(state["taste_profile"]["summary"], "画像")
        self.assertEqual(state["history_pool"], ["kept"])

        raw["last_today_tracks"] = "oops"
        raw["feedback_log"] = {"oops": 1}
        raw["permanent_blacklist"] = "oops"
        raw["recent_library_adds"] = "oops"
        raw["taste_profile"] = "oops"
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "state.json"
            path.write_text(json.dumps(raw), encoding="utf-8")
            state = dj.load_state(path)
        self.assertEqual(state["last_today_tracks"], [])
        self.assertEqual(state["feedback_log"], [])
        self.assertEqual(state["permanent_blacklist"], [])
        self.assertEqual(state["recent_library_adds"], [])
        self.assertEqual(state["taste_profile"], dj.default_taste_profile())

    def test_empty_state_keeps_existing_core_fields(self):
        state = dj.empty_state()
        self.assertEqual(state["recommended"], {})
        self.assertEqual(state["history"], [])
        for key in (
            "last_today_tracks",
            "feedback_log",
            "permanent_blacklist",
            "recent_library_adds",
            "taste_profile",
        ):
            self.assertIn(key, state)


# ---------------------------------------------------------------------------
# 正负反馈检测与优先级
# ---------------------------------------------------------------------------


class FeedbackDetectionTests(unittest.TestCase):
    def test_removal_detection_guard_threshold(self):
        last = [
            {
                "catalog_id": str(i),
                "title": f"T{i}",
                "artist": "A",
                "date": "2026-12-21",
            }
            for i in range(1, 11)
        ]
        # 消失 2/10 = 20% -> 正常候选
        current = [lib_track(f"i.{i}", str(i)) for i in range(3, 11)]
        det = dj.detect_removed_from_today(last, current)
        self.assertFalse(det.reset_guard_triggered)
        self.assertEqual(det.total_last, 10)
        self.assertEqual(det.disappeared_count, 2)
        self.assertEqual({c["catalog_id"] for c in det.candidates}, {"1", "2"})

        # 恰好 80%（8/10）不算“超过 80%”，仍是候选
        current_exact = [lib_track("i.9", "9"), lib_track("i.10", "10")]
        det = dj.detect_removed_from_today(last, current_exact)
        self.assertFalse(det.reset_guard_triggered)
        self.assertEqual(len(det.candidates), 8)

        # 90%（9/10）超过阈值 -> 防误判保护，不产生候选
        det = dj.detect_removed_from_today(last, [lib_track("i.10", "10")])
        self.assertTrue(det.reset_guard_triggered)
        self.assertEqual(det.candidates, [])
        self.assertEqual(det.disappeared_count, 9)

        # 全部清空（100%）也触发保护
        det = dj.detect_removed_from_today(last, [])
        self.assertTrue(det.reset_guard_triggered)
        self.assertEqual(det.candidates, [])

        # 首次运行 / 空快照 / 无法读取当前歌单 -> 全部跳过
        self.assertEqual(dj.detect_removed_from_today([], []).total_last, 0)
        self.assertEqual(dj.detect_removed_from_today(last, None).disappeared_count, 0)
        # 当前曲目缺少 catalog_id 时按“已消失”比较
        det = dj.detect_removed_from_today(last[:3], [lib_track("i.x", "")])
        self.assertTrue(det.reset_guard_triggered)

    def test_removal_guard_prevents_mass_permanent_blacklist(self):
        state = dj.empty_state()
        state["last_today_tracks"] = [
            {
                "catalog_id": str(i),
                "title": f"T{i}",
                "artist": "A",
                "date": "2026-12-21",
            }
            for i in range(1, 6)
        ]
        apple = FakeApple()
        result = dj.scan_feedback(
            apple,  # type: ignore[arg-type]
            state,
            today=date(2026, 12, 22),
            current_today_tracks=[],  # 5/5 消失
        )
        self.assertTrue(result.manual_reset_detected)
        self.assertEqual(result.removed_from_today, [])
        self.assertEqual(state["feedback_log"], [])
        self.assertEqual(state["permanent_blacklist"], [])
        # 仍查询了近 7 天推荐的评分/入库，但没有滑删负反馈
        self.assertEqual(apple.rating_queries, [["1", "2", "3", "4", "5"]])
        self.assertEqual(apple.presence_queries, [("songs", ["1", "2", "3", "4", "5"])])

    def test_feedback_priority_favorited_and_added_override_removal(self):
        state = dj.empty_state()
        today = date(2026, 12, 22)
        state["last_today_tracks"] = [
            {
                "catalog_id": "1",
                "title": "Fav Removed",
                "artist": "A1",
                "date": "2026-12-21",
            },
            {
                "catalog_id": "2",
                "title": "Added Removed",
                "artist": "A2",
                "date": "2026-12-21",
            },
            {
                "catalog_id": "3",
                "title": "Removed Only",
                "artist": "A3",
                "date": "2026-12-21",
            },
            {
                "catalog_id": "4",
                "title": "Still Fav",
                "artist": "A4",
                "date": "2026-12-21",
            },
            {
                "catalog_id": "5",
                "title": "Disliked & Library",
                "artist": "A5",
                "date": "2026-12-21",
            },
            {
                "catalog_id": "6",
                "title": "Still Here",
                "artist": "A6",
                "date": "2026-12-21",
            },
        ]
        state["recommended"] = {
            "7": {
                "catalog_id": "7",
                "title": "Old But Liked",
                "artist": "A7",
                "recommended_date": "2026-12-19",
            },
            "8": {
                "catalog_id": "8",
                "title": "Old Added",
                "artist": "A8",
                "recommended_date": "2026-12-16",
            },
            "9": {
                "catalog_id": "9",
                "title": "Out Of Window",
                "artist": "A9",
                "recommended_date": "2026-12-15",
            },
            "10": {
                "catalog_id": "10",
                "title": "Bad Date",
                "artist": "A10",
                "recommended_date": "oops",
            },
        }
        # 当前歌单只剩 4/5/6 -> 1/2/3 被滑删（3/6=50%，不触发 80% 保护）
        current = [
            lib_track("i.4", "4"),
            lib_track("i.5", "5"),
            lib_track("i.6", "6"),
        ]
        apple = FakeApple()
        apple.rating_values = {"1": 1, "4": 1, "5": -1, "7": -1, "8": 1, "9": 1}
        apple.library_presence = {"2": True, "5": True, "8": True}
        result = dj.scan_feedback(
            apple,  # type: ignore[arg-type]
            state,
            today=today,
            current_today_tracks=current,
        )
        by_id = {e.catalog_id: e for e in result.updated_entries}
        # 查询集合 = 上次快照 1~6 + 近 7 天已推荐（7、8；9 是第 7 天前，10 日期非法）
        self.assertEqual(result.scanned_ids, 8)
        self.assertEqual(set(by_id), {"1", "2", "3", "4", "5", "7", "8"})
        self.assertNotIn("9", by_id)

        # 1: favorited 覆盖 removed_from_today -> like，不拉黑
        self.assertEqual(by_id["1"].signal, "like")
        self.assertEqual(by_id["1"].reasons, ("favorited", "removed_from_today"))
        # 2: added_to_library 覆盖 removed_from_today -> like，不拉黑
        self.assertEqual(by_id["2"].signal, "like")
        self.assertEqual(by_id["2"].reasons, ("added_to_library", "removed_from_today"))
        # 3: 仅 removed_from_today -> dislike，永久拉黑
        self.assertEqual(by_id["3"].signal, "dislike")
        self.assertEqual(by_id["3"].reasons, ("removed_from_today",))
        # 4: 留在歌单但被星标 -> like
        self.assertEqual(by_id["4"].signal, "like")
        # 5: disliked 最高优先级，即使已入库也判 dislike
        self.assertEqual(by_id["5"].signal, "dislike")
        self.assertEqual(by_id["5"].reasons, ("disliked", "added_to_library"))
        # 7: 仅近 7 天推荐，减少推荐 -> dislike
        self.assertEqual(by_id["7"].signal, "dislike")
        self.assertEqual(by_id["7"].reasons, ("disliked",))
        # 8: 仅近 7 天推荐，既被星标又转正入库 -> like
        self.assertEqual(by_id["8"].signal, "like")
        self.assertEqual(by_id["8"].reasons, ("favorited", "added_to_library"))

        self.assertEqual(state["permanent_blacklist"], ["3", "5", "7"])
        self.assertEqual(result.newly_permanent, ["3", "5", "7"])
        log_by_id = {e["catalog_id"]: e for e in state["feedback_log"]}
        self.assertEqual(set(log_by_id), {"1", "2", "3", "4", "5", "7", "8"})
        self.assertEqual(log_by_id["1"]["title"], "Fav Removed")
        self.assertEqual(log_by_id["7"]["title"], "Old But Liked")
        self.assertEqual(log_by_id["1"]["updated_at"], "2026-12-22")
        self.assertEqual(
            log_by_id["2"]["reasons"], ["added_to_library", "removed_from_today"]
        )

        # 再次扫描不会产生重复 feedback_log，也不会重复追加 permanent_blacklist
        apple2 = FakeApple()
        apple2.rating_values = {"1": 1, "4": 1, "5": -1, "7": -1, "8": 1, "3": 1}
        apple2.library_presence = {"2": True, "5": True, "8": True}
        dj.scan_feedback(
            apple2,  # type: ignore[arg-type]
            state,
            today=today,
            current_today_tracks=current,
        )
        log_ids = [e["catalog_id"] for e in state["feedback_log"]]
        self.assertEqual(len(log_ids), len(set(log_ids)))
        # 3 上一次仅因滑删进入弱屏蔽，本次被星标后自动解除；显式减少推荐的 5/7 仍永久屏蔽
        self.assertEqual(state["permanent_blacklist"], ["5", "7"])
        self.assertEqual(
            state["permanent_blacklist_sources"], {"5": "explicit", "7": "explicit"}
        )

    def test_feedback_batches_are_at_most_25(self):
        state = dj.empty_state()
        state["recommended"] = {
            str(i): {
                "catalog_id": str(i),
                "title": f"Song {i}",
                "artist": "A",
                "recommended_date": "2026-12-21",
            }
            for i in range(1, 61)
        }
        apple = FakeApple()
        result = dj.scan_feedback(
            apple,  # type: ignore[arg-type]
            state,
            today=date(2026, 12, 22),
            current_today_tracks=None,
        )
        self.assertEqual(result.scanned_ids, 60)
        self.assertEqual([len(c) for c in apple.rating_queries], [25, 25, 10])
        self.assertEqual([len(c[1]) for c in apple.presence_queries], [25, 25, 10])

    def test_feedback_read_failure_degrades_without_blocking(self):
        state = dj.empty_state()
        state["last_today_tracks"] = [
            {
                "catalog_id": "1",
                "title": "Removed",
                "artist": "A",
                "date": "2026-12-21",
            },
            {
                "catalog_id": "2",
                "title": "Removed Added",
                "artist": "B",
                "date": "2026-12-21",
            },
        ]
        current = [lib_track("i.keep", "999")]
        # 只有 1/2 消失：50% < 80%
        apple = FakeApple()
        apple.rating_error = dj.AppleMusicError("ratings endpoint changed")
        apple.library_presence = {"2": True}
        result = dj.scan_feedback(
            apple,  # type: ignore[arg-type]
            state,
            today=date(2026, 12, 22),
            current_today_tracks=current,
        )
        by_id = {e.catalog_id: e for e in result.updated_entries}
        # 2 有入库正向信号（即使评分接口挂了仍可判 like）；1 仅滑删但查询失败 -> 不误拉黑
        self.assertEqual(set(by_id), {"2"})
        self.assertEqual(by_id["2"].signal, "like")
        self.assertEqual(state["permanent_blacklist"], [])

        # 入库查询挂了但评分给了 disliked -> 仍可判 dislike
        state2 = dj.empty_state()
        state2["last_today_tracks"] = [
            {"catalog_id": "1", "title": "Removed", "artist": "A", "date": "2026-12-21"}
        ]
        apple2 = FakeApple()
        apple2.rating_values = {"1": -1}
        apple2.library_presence_errors["songs"] = dj.AppleMusicError(
            "catalog relate failed"
        )
        result2 = dj.scan_feedback(
            apple2,  # type: ignore[arg-type]
            state2,
            today=date(2026, 12, 22),
            current_today_tracks=current,
        )
        self.assertEqual(result2.updated_entries[0].signal, "dislike")
        self.assertEqual(state2["permanent_blacklist"], ["1"])

    def test_get_recent_feedback_entries_filters_14_day_window(self):
        state = dj.empty_state()
        state["feedback_log"] = [
            {
                "catalog_id": "1",
                "title": "T1",
                "artist": "A",
                "signal": "like",
                "reasons": ["favorited"],
                "updated_at": "2026-12-22",
            },
            {
                "catalog_id": "2",
                "title": "T2",
                "artist": "A",
                "signal": "like",
                "reasons": ["favorited"],
                "updated_at": "2026-12-09",
            },  # 13 天前
            {
                "catalog_id": "3",
                "title": "T3",
                "artist": "A",
                "signal": "like",
                "reasons": ["favorited"],
                "updated_at": "2026-12-08",
            },  # 14 天前，排除
            {
                "catalog_id": "4",
                "title": "T4",
                "artist": "A",
                "signal": "dislike",
                "reasons": ["disliked"],
                "updated_at": "2026-12-20",
            },
            {
                "catalog_id": "5",
                "title": "T5",
                "artist": "A",
                "signal": "like",
                "reasons": ["favorited"],
                "updated_at": "bad",
            },
        ]
        likes = dj.get_recent_feedback_entries(state, date(2026, 12, 22), "like")
        dislikes = dj.get_recent_feedback_entries(state, date(2026, 12, 22), "dislike")
        self.assertEqual({e.catalog_id for e in likes}, {"1", "2"})
        self.assertEqual({e.catalog_id for e in dislikes}, {"4"})


# ---------------------------------------------------------------------------
# 资料库最近新增缓存
# ---------------------------------------------------------------------------


class RecentLibraryTests(unittest.TestCase):
    def test_parse_recently_added_songs_albums_and_ignore_playlists(self):
        items = [
            {
                "id": "p.1",
                "type": "library-playlists",
                "attributes": {"name": "今日推荐"},
            },
            {
                "id": "l.album1",
                "type": "library-albums",
                "attributes": {
                    "name": "Drunk",
                    "artistName": "Thundercat",
                    "genreNames": ["R&B"],
                },
                "relationships": {
                    "catalog": {"data": [{"id": "1198961448", "type": "albums"}]}
                },
            },
            {
                "id": "i.song1",
                "type": "library-songs",
                "attributes": {
                    "name": "Them Changes",
                    "artistName": "Thundercat",
                    "albumName": "The Beyond / Where the Giants Roam",
                    "playParams": {
                        "id": "i.song1",
                        "kind": "song",
                        "catalogId": "1053625234",
                    },
                },
            },
            {
                "id": "i.nocat",
                "type": "library-songs",
                "attributes": {"name": "Local Only", "artistName": "Me"},
            },
            # 重复条目去重
            {
                "id": "i.song1-dup",
                "type": "library-songs",
                "attributes": {
                    "name": "Them Changes",
                    "artistName": "Thundercat",
                    "playParams": {"catalogId": "1053625234"},
                },
            },
        ]
        parsed = dj.parse_recently_added(items)
        self.assertEqual(
            [(p.kind, p.catalog_id) for p in parsed],
            [("album", "1198961448"), ("song", "1053625234"), ("song", "")],
        )
        self.assertEqual(parsed[0].title, "Drunk")
        self.assertEqual(parsed[1].album, "The Beyond / Where the Giants Roam")
        self.assertEqual(parsed[2].library_id, "i.nocat")

    def test_refresh_caches_30_days_rechecks_presence_and_drops_absent(self):
        today = date(2026, 12, 22)
        state = dj.empty_state()
        state["recent_library_adds"] = [
            {
                "catalog_id": "keep-noncurrent",
                "title": "Old But Kept",
                "artist": "B",
                "kind": "song",
                "album": "X",
                "genres": [],
                "first_seen": "2026-12-01",
                "last_seen": "2026-12-10",
            },
            {
                "catalog_id": "expired",
                "title": "Expired",
                "artist": "C",
                "kind": "song",
                "album": "X",
                "genres": [],
                "first_seen": "2026-11-01",
                "last_seen": "2026-11-01",
            },
            {
                "catalog_id": "absent",
                "title": "Just Removed",
                "artist": "D",
                "kind": "song",
                "album": "X",
                "genres": [],
                "first_seen": "2026-12-20",
                "last_seen": "2026-12-20",
            },
        ]
        apple = FakeApple()
        apple.recently_added = [
            dj.RecentLibraryAdd(
                "new-song",
                "New Song",
                "Artist S",
                kind="song",
                album="Alb",
                genres=("J-Pop",),
            ),
            dj.RecentLibraryAdd("new-album", "New Album", "Artist A", kind="album"),
            dj.RecentLibraryAdd(
                "", "No Catalog Song", "Artist N", kind="song", library_id="i.n"
            ),
        ]
        apple.library_presence = {
            "new-song": True,
            "new-album": True,
            "keep-noncurrent": True,
            "expired": True,
            "absent": False,
        }
        refresh = dj.refresh_library_adds(apple, state, today=today)  # type: ignore[arg-type]
        self.assertTrue(refresh.fetch_ok)
        self.assertEqual(refresh.fetched_count, 3)
        cached_ids = {item["catalog_id"] for item in state["recent_library_adds"]}
        self.assertEqual(cached_ids, {"new-song", "new-album", "keep-noncurrent"})
        # absent 只移出近期新欢，不进入永久黑名单
        self.assertEqual([x.catalog_id for x in refresh.removed_absent], ["absent"])
        self.assertEqual(state["permanent_blacklist"], [])
        # keep-noncurrent 即使掉出最近 25 条，只要复查仍在库就保留
        kept = next(
            x
            for x in state["recent_library_adds"]
            if x["catalog_id"] == "keep-noncurrent"
        )
        self.assertEqual(kept["first_seen"], "2026-12-01")
        self.assertEqual(kept["last_seen"], "2026-12-10")
        prompt_cids = [x.catalog_id for x in refresh.prompt_items]
        self.assertIn("new-song", prompt_cids)
        self.assertIn("new-album", prompt_cids)
        self.assertIn("keep-noncurrent", prompt_cids)
        self.assertIn("", prompt_cids)  # 无 catalog_id 的当前新增也进入 Prompt
        self.assertNotIn("absent", prompt_cids)
        self.assertNotIn("expired", prompt_cids)
        # 歌曲与专辑分别用 songs / albums 复查
        self.assertEqual(
            {kind for kind, _ in apple.presence_queries}, {"songs", "albums"}
        )

    def test_refresh_degrades_when_recently_added_or_presence_check_fails(self):
        today = date(2026, 12, 22)
        state = dj.empty_state()
        state["recent_library_adds"] = [
            {
                "catalog_id": "cached",
                "title": "Cached",
                "artist": "A",
                "kind": "song",
                "last_seen": "2026-12-20",
                "first_seen": "2026-12-20",
            }
        ]
        apple = FakeApple()
        apple.recently_added_error = dj.AppleMusicError("recently-added 404")
        apple.library_presence = {"cached": True}  # 复查确认仍在库
        refresh = dj.refresh_library_adds(apple, state, today=today)  # type: ignore[arg-type]
        self.assertFalse(refresh.fetch_ok)
        # 复查仍在库 -> 沿用缓存作为 Prompt 正向参考
        self.assertEqual([x.catalog_id for x in refresh.prompt_items], ["cached"])

        # 复查本身失败：视为未知，保留缓存
        apple2 = FakeApple()
        apple2.recently_added_error = dj.AppleMusicError("down")
        apple2.library_presence_errors["songs"] = dj.AppleMusicError("relate failed")
        state2 = dj.empty_state()
        state2["recent_library_adds"] = [
            {
                "catalog_id": "cached2",
                "title": "Cached2",
                "artist": "A",
                "kind": "song",
                "last_seen": "2026-12-20",
                "first_seen": "2026-12-20",
            }
        ]
        refresh2 = dj.refresh_library_adds(apple2, state2, today=today)  # type: ignore[arg-type]
        self.assertEqual([x.catalog_id for x in refresh2.prompt_items], ["cached2"])
        self.assertEqual(refresh2.removed_absent, [])

    def test_refresh_uses_direct_library_lookup_when_catalog_relate_misses_album(self):
        """实测部分仍在资料库的专辑会被 catalog?relate=library 漏报；直查资料库 200 时应保留。"""
        today = date(2026, 12, 22)
        state = dj.empty_state()
        apple = FakeApple()
        apple.recently_added = [
            dj.RecentLibraryAdd(
                "cat-keep",
                "Still In Library",
                "Artist K",
                kind="album",
                library_id="l.keep",
            ),
            dj.RecentLibraryAdd(
                "cat-gone",
                "Really Removed",
                "Artist G",
                kind="album",
                library_id="l.gone",
            ),
        ]
        # relate=library 对两张专辑都返回 False；直查资料库才区分出真实状态
        apple.library_presence = {"cat-keep": False, "cat-gone": False}
        apple.library_exists = {"l.keep": True, "l.gone": False}
        refresh = dj.refresh_library_adds(apple, state, today=today)  # type: ignore[arg-type]
        self.assertEqual(
            {x["catalog_id"] for x in state["recent_library_adds"]}, {"cat-keep"}
        )
        self.assertEqual([x.catalog_id for x in refresh.removed_absent], ["cat-gone"])
        self.assertEqual(
            apple.library_exists_queries, [("album", "l.keep"), ("album", "l.gone")]
        )
        # 保留的缓存条目带上 library_id，供下次复查
        self.assertEqual(state["recent_library_adds"][0]["library_id"], "l.keep")
        self.assertEqual(state["permanent_blacklist"], [])

        # 直查本身失败 -> 视为未知，保守保留缓存
        state2 = dj.empty_state()
        apple2 = FakeApple()
        apple2.recently_added = [
            dj.RecentLibraryAdd(
                "cat-x", "Maybe There", "Artist X", kind="album", library_id="l.x"
            )
        ]
        apple2.library_presence = {"cat-x": False}
        apple2.library_exists_error = dj.AppleMusicError("library lookup 500")
        refresh2 = dj.refresh_library_adds(apple2, state2, today=today)  # type: ignore[arg-type]
        self.assertEqual([x.catalog_id for x in refresh2.prompt_items], ["cat-x"])
        self.assertEqual(refresh2.removed_absent, [])

    def test_selection_skips_permanent_blacklist_and_recent_library_adds(self):
        candidates = [
            dj.RecommendationCandidate("Permanent By Name", "Bad Artist"),
            dj.RecommendationCandidate("By Id", "Artist B"),
            dj.RecommendationCandidate("In Library", "Artist C"),
            dj.RecommendationCandidate("Good Song", "Artist D"),
        ]
        apple = FakeApple(
            search_results={
                ("Permanent By Name", "Bad Artist"): [
                    catalog_song("p1", "Permanent By Name", "Bad Artist")
                ],
                ("By Id", "Artist B"): [catalog_song("p2", "By Id", "Artist B")],
                ("In Library", "Artist C"): [
                    catalog_song("lib1", "In Library", "Artist C")
                ],
                ("Good Song", "Artist D"): [
                    catalog_song("good1", "Good Song", "Artist D")
                ],
            }
        )
        permanent = dj.ExclusionIndex.from_entries(
            [
                dj.BlacklistEntry("p1", "Permanent By Name", "Bad Artist", ""),
                dj.BlacklistEntry("p2", "", "", ""),
            ]
        )
        picks = dj.select_valid_tracks(
            candidates,
            apple=apple,  # type: ignore[arg-type]
            daily_track_count=1,
            blacklist=dj.ExclusionIndex(),
            recent=dj.ExclusionIndex(),
            permanent=permanent,
            library_added_ids={"lib1", "album-catalog-id"},
            sleep=lambda _: None,
        )
        self.assertEqual([p.catalog_id for p in picks], ["good1"])
        # 指纹预过滤命中不搜索；后两首搜索后按 catalog_id 过滤
        self.assertEqual(
            apple.search_terms,
            [
                ("By Id", "Artist B"),
                ("In Library", "Artist C"),
                ("Good Song", "Artist D"),
            ],
        )


# ---------------------------------------------------------------------------
# 动态品味画像
# ---------------------------------------------------------------------------


class TasteProfileTests(unittest.TestCase):
    def _state_with_feedback(
        self, count: int, processed: int = 0, summary: str = ""
    ) -> dict[str, Any]:
        state = dj.empty_state()
        state["feedback_log"] = [
            {
                "catalog_id": str(i),
                "title": f"Song {i}",
                "artist": f"Artist {i}",
                "signal": "like" if i % 2 else "dislike",
                "reasons": ["favorited"] if i % 2 else ["disliked"],
                "updated_at": "2026-12-21",
            }
            for i in range(1, count + 1)
        ]
        state["taste_profile"] = {
            "summary": summary,
            "updated_at": "2026-12-01" if summary else "",
            "processed_feedback_count": processed,
        }
        return state

    def test_trigger_thresholds(self):
        self.assertFalse(
            dj.should_update_taste_profile(self._state_with_feedback(4, 0))
        )
        self.assertTrue(dj.should_update_taste_profile(self._state_with_feedback(5, 0)))
        self.assertTrue(dj.should_update_taste_profile(self._state_with_feedback(5, 3)))
        self.assertFalse(
            dj.should_update_taste_profile(self._state_with_feedback(5, 5))
        )
        self.assertFalse(
            dj.should_update_taste_profile(self._state_with_feedback(19, 5))
        )
        self.assertTrue(
            dj.should_update_taste_profile(self._state_with_feedback(20, 5))
        )
        self.assertFalse(
            dj.should_update_taste_profile(self._state_with_feedback(20, 20))
        )

    def test_first_compression_calls_llm_and_updates_profile(self):
        state = self._state_with_feedback(5, 0)
        library = [dj.RecentLibraryAdd("a1", "New Album", "Artist A", kind="album")]
        summary = "偏爱护城摇滚与都市律动，重视贝斯线条与真实鼓组；避开甜腻偶像唱腔与过度压缩的电子舞曲。"
        llm = FakeLLM({"summary": summary})
        update = dj.maybe_update_taste_profile(
            llm,
            state,  # type: ignore[arg-type]
            today=date(2026, 12, 22),
            recent_library_items=library,
        )
        self.assertTrue(update.triggered)
        self.assertTrue(update.updated)
        self.assertEqual(update.batch_size, 5)
        self.assertEqual(update.processed_before, 0)
        self.assertEqual(update.processed_after, 5)
        self.assertEqual(len(llm.calls), 1)
        system_prompt, user_prompt = llm.calls[0]
        self.assertIn("JSON", system_prompt)
        self.assertIn("200 字", system_prompt)
        self.assertIn("Song 1 — Artist 1", user_prompt)
        self.assertIn("负反馈", user_prompt)
        self.assertIn("New Album — Artist A", user_prompt)
        self.assertIn("JSON", user_prompt)
        self.assertEqual(
            state["taste_profile"],
            {
                "summary": summary,
                "updated_at": "2026-12-22",
                "processed_feedback_count": 5,
            },
        )

    def test_delta_trigger_batch_and_old_summary_injection(self):
        old_summary = "旧版画像：偏爱日系独立摇滚。"
        state = self._state_with_feedback(20, 5, summary=old_summary)
        llm = FakeLLM({"summary": "新版画像：" + "细腻编曲与松弛律动。" * 30})
        update = dj.maybe_update_taste_profile(
            llm,
            state,  # type: ignore[arg-type]
            today=date(2026, 12, 23),
            recent_library_items=[],
        )
        self.assertTrue(update.updated)
        self.assertEqual(update.batch_size, 15)
        self.assertEqual(update.processed_after, 20)
        self.assertLessEqual(len(state["taste_profile"]["summary"]), 200)
        self.assertTrue(state["taste_profile"]["summary"].endswith("…"))
        user_prompt = llm.calls[0][1]
        self.assertIn(old_summary, user_prompt)
        # 增量批次只包含第 6~20 条，不重复喂 1~5
        self.assertNotIn("Song 1 — Artist 1", user_prompt)
        self.assertIn("Song 6 — Artist 6", user_prompt)
        self.assertIn("Song 20 — Artist 20", user_prompt)

        # 未达到阈值时不调用 LLM
        state2 = self._state_with_feedback(19, 5, summary=old_summary)
        llm2 = FakeLLM({"summary": "不应被调用"})
        update2 = dj.maybe_update_taste_profile(
            llm2,
            state2,  # type: ignore[arg-type]
            today=date(2026, 12, 23),
            recent_library_items=[],
        )
        self.assertFalse(update2.triggered)
        self.assertEqual(llm2.calls, [])
        self.assertEqual(state2["taste_profile"]["processed_feedback_count"], 5)

    def test_profile_compression_failure_keeps_old_profile(self):
        state = self._state_with_feedback(5, 0, summary="旧画像")
        llm = FakeLLM(dj.LLMError("模型 503"))
        update = dj.maybe_update_taste_profile(
            llm,
            state,  # type: ignore[arg-type]
            today=date(2026, 12, 22),
            recent_library_items=[],
        )
        self.assertTrue(update.triggered)
        self.assertFalse(update.updated)
        self.assertIn("503", update.error)
        self.assertEqual(
            state["taste_profile"],
            {
                "summary": "旧画像",
                "updated_at": "2026-12-01",
                "processed_feedback_count": 0,
            },
        )

    def test_validate_taste_profile_payload_accepts_alias_and_rejects_invalid(self):
        self.assertEqual(
            dj.validate_taste_profile_payload({"summary": "  偏好编曲质感  "}),
            "偏好编曲质感",
        )
        self.assertEqual(
            dj.validate_taste_profile_payload({"taste_profile": "别名也可以"}),
            "别名也可以",
        )
        for payload in ([], {}, {"summary": ""}, {"summary": 123}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                dj.validate_taste_profile_payload(payload)

    def test_build_taste_profile_prompts_without_old_summary(self):
        system_prompt, user_prompt = dj.build_taste_profile_prompts(
            old_summary="",
            feedback_batch=[
                fb_entry(
                    "1",
                    "dislike",
                    title="吵闹歌",
                    artist="嘶吼乐队",
                    reasons=("removed_from_today",),
                )
            ],
            recent_library_items=[],
        )
        self.assertIn("JSON", system_prompt)
        self.assertIn("首次建立画像", user_prompt)
        self.assertIn("负反馈", user_prompt)
        self.assertIn("从今日歌单滑删", user_prompt)
        self.assertIn("（暂无）", user_prompt)


# ---------------------------------------------------------------------------
# Prompt 动态板块
# ---------------------------------------------------------------------------


class PromptUpgradeTests(unittest.TestCase):
    def _base_kwargs(self):
        return {
            "today": date(2026, 12, 22),
            "storefront": "jp",
            "daily_track_count": 20,
            "profile": dj.ListeningProfile(),
            "blacklist": [],
            "dedupe_days": 30,
        }

    def test_dynamic_sections_are_omitted_when_empty(self):
        prompt = dj.build_user_prompt(**self._base_kwargs())
        for section in (
            "【长期音乐品味画像】",
            "【近期强正反馈（星标/入库）】",
            "【资料库近期新欢】",
            "【明确雷区（减少推荐/滑删）】",
            "【永久黑名单",
        ):
            self.assertNotIn(section, prompt)
        self.assertIn("【最近播放（必须全部排除）】", prompt)

    def test_dynamic_sections_are_injected_with_instructions(self):
        prompt = dj.build_user_prompt(
            **self._base_kwargs(),
            permanent_blacklist=[dj.BlacklistEntry("bad-id", "雷曲", "雷艺人", "")],
            taste_profile_summary="偏爱护城摇滚与细腻编曲，避开甜腻唱腔。",
            recent_likes=[
                fb_entry(
                    "1",
                    "like",
                    title="Lemon",
                    artist="米津玄師",
                    reasons=("favorited", "added_to_library"),
                )
            ],
            recent_library_adds=[
                dj.RecentLibraryAdd("a1", "Drunk", "Thundercat", kind="album")
            ],
            recent_dislikes=[
                fb_entry(
                    "2",
                    "dislike",
                    title="噪歌",
                    artist="噪乐队",
                    reasons=("removed_from_today",),
                )
            ],
        )
        for section in (
            "【长期音乐品味画像】",
            "【近期强正反馈（星标/入库）】",
            "【资料库近期新欢】",
            "【明确雷区（减少推荐/滑删）】",
            "【永久黑名单（历史减少推荐/滑删，禁止推荐）】",
        ):
            self.assertIn(section, prompt)
        self.assertIn("偏爱护城摇滚与细腻编曲，避开甜腻唱腔。", prompt)
        self.assertIn("- Lemon — 米津玄師（星标收藏、转正入库）", prompt)
        self.assertIn("- [专辑] Drunk — Thundercat", prompt)
        self.assertIn("- 噪歌 — 噪乐队（从今日歌单滑删）", prompt)
        self.assertIn("- 雷曲 — 雷艺人", prompt)
        self.assertIn("不要重复推荐这些曲目本身", prompt)
        self.assertIn("高度雷同", prompt)
        # 日区硬约束仍在
        self.assertIn("官方原语言写法", prompt)
        self.assertIn("严禁翻成中文或转成简体中文", prompt)


# ---------------------------------------------------------------------------
# AppleMusicClient 新增只读接口
# ---------------------------------------------------------------------------


if __name__ == "__main__":
    unittest.main()
