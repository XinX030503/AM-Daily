"""Transient failures must not wedge the rotation or abort an otherwise valid selection."""

import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import httpx
from test_apple_web_adapter import stub_jwt
from test_daily_dj import FakeApple, FakeLLM, catalog_song, llm_payload, make_config

import daily_dj as dj
import daily_dj_adapter as adapter


def no_sleep(_):
    pass


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.config = make_config(Path(temp.name), history_retention_days=2)
        self.apple = FakeApple()
        self.real_add = self.apple.add_tracks_to_playlist
        self.posts = []

    def run_day(self, day, hour=0):
        batch = []
        for idx in (1, 2):
            title, artist = f"D{day}T{idx}", f"D{day}A{idx}"
            self.apple.search_results[(title, artist)] = [
                catalog_song(f"{day}0{idx}", title, artist)
            ]
            batch.append((title, artist, "preference"))
        now = f"2030-01-{day:02d}T{hour:02d}:00:00+00:00"
        with (
            mock.patch("am_daily.rotation._plan_now_iso", return_value=now),
            mock.patch("am_daily.planner._plan_now_iso", return_value=now),
        ):
            return dj.run_pipeline(
                self.config,
                self.apple,
                FakeLLM(llm_payload(batch)),
                today=date(2030, 1, day),
                sleep=no_sleep,
            )

    def fail_posts(self, playlist, error, times=1, *, applied=False):
        remaining = [times]

        def add(playlist_id, ids, **kwargs):
            self.posts.append((playlist_id, list(ids)))
            if playlist_id == playlist and remaining[0]:
                remaining[0] -= 1
                if applied:
                    self.real_add(playlist_id, ids, **kwargs)
                raise error
            return self.real_add(playlist_id, ids, **kwargs)

        self.apple.add_tracks_to_playlist = add

    def ids(self, name):
        return [track.catalog_id for track in self.apple.playlists[name]]

    def state(self):
        return dj.load_state(self.config.state_path)

    def test_lost_post_is_resent_only_after_the_wait(self):
        for playlist in ("history", "today"):
            with self.subTest(playlist=playlist):
                self.setUp()
                self.run_day(1)
                self.fail_posts(
                    playlist, dj.AppleWriteError("429", may_have_written=True, status_code=429)
                )
                with self.assertRaises(dj.PlanApplyError):
                    self.run_day(2)
                sent = len(self.posts)
                with self.assertRaises(dj.PlanApplyError):
                    self.run_day(2, hour=11)
                self.assertEqual(len(self.posts), sent)
                self.assertEqual(self.run_day(3), 0)
                self.assertEqual(self.ids("today"), ["301", "302"])
                self.assertEqual(self.ids("history"), ["101", "102", "201", "202"])
                self.assertIsNone(self.state()["pending_update"])

    def test_late_post_is_not_duplicated_after_the_wait(self):
        self.run_day(1)
        self.fail_posts("today", dj.AppleWriteError("502", may_have_written=True), applied=True)
        self.apple.stale_reads_after_add["today"] = 5
        with self.assertRaises(dj.PlanApplyError):
            self.run_day(2)
        self.apple.stale_reads_after_add.clear()
        self.assertEqual(self.run_day(3), 0)
        self.assertEqual(self.posts.count(("today", ["201", "202"])), 1)

    def test_unconfirmable_batch_is_resent_at_most_once(self):
        self.run_day(1)
        self.fail_posts("today", dj.AppleWriteError("502", may_have_written=True), times=99)
        for day in range(2, 7):
            with self.assertRaises(dj.PlanApplyError):
                self.run_day(day)
        self.assertEqual(self.posts.count(("today", ["201", "202"])), 2)

    def test_unauthorized_post_leaves_no_ambiguous_marker(self):
        for playlist in ("history", "today"):
            with self.subTest(playlist=playlist):
                self.setUp()
                self.run_day(1)
                self.fail_posts(playlist, dj.AppleAuthExpiredError("401"))
                real_get = self.apple.get_library_playlist_tracks

                def get(playlist_id, real_get=real_get, playlist=playlist):
                    if any(sent[0] == playlist for sent in self.posts):
                        raise dj.AppleAuthExpiredError("401")
                    return real_get(playlist_id)

                self.apple.get_library_playlist_tracks = get
                with self.assertRaises(dj.PlanApplyError):
                    self.run_day(2)
                plan = self.state()["pending_update"]
                self.assertEqual((plan["append_ambiguous"], plan["archive_ambiguous"]), ([], []))
                self.apple.get_library_playlist_tracks = real_get
                self.assertEqual(self.run_day(2, hour=1), 0)
                self.assertEqual(self.ids("today"), ["201", "202"])

    def test_unauthorized_second_batch_stays_uncertain(self):
        posts = []

        def handler(request):
            posts.append(request)
            return httpx.Response(204 if len(posts) == 1 else 401)

        with adapter.AppleMusicClient(
            user_token="unit-token", transport=httpx.MockTransport(handler), sleep=no_sleep
        ) as client:
            client._dev_token = stub_jwt()
            with self.assertRaises(dj.AppleWriteError) as caught:
                client.add_tracks_to_playlist("p.test", [str(i) for i in range(51)])
        self.assertTrue(caught.exception.may_have_written)

    def test_discard_unblocks_and_keeps_tracks_waiting_for_archive(self):
        self.run_day(1)
        self.fail_posts("today", dj.AppleWriteError("502", may_have_written=True), times=99)
        with self.assertRaises(dj.PlanApplyError):
            self.run_day(2)
        self.apple.add_tracks_to_playlist = self.real_add
        self.assertEqual(dj.discard_pending_update(self.config.state_path), 0)
        self.assertIsNone(self.state()["pending_update"])
        self.assertEqual(self.run_day(2, hour=1), 0)
        self.assertEqual(self.ids("today"), ["201", "202"])
        self.assertEqual(self.ids("history"), ["101", "102"])
        self.assertEqual(self.state()["permanent_blacklist"], [])
        self.assertEqual(dj.discard_pending_update(self.config.state_path), 0)

    def test_failed_expiry_delete_is_retried_later(self):
        for day in (1, 2, 3):
            self.run_day(day)
        # Day 4 archives but its readback lags, so a marker is persisted.
        self.fail_posts("history", dj.AppleWriteError("502", may_have_written=True), applied=True)
        self.apple.stale_reads_after_add["history"] = 5
        with self.assertRaises(dj.PlanApplyError):
            self.run_day(4)
        self.apple.stale_reads_after_add.clear()
        # Day 5 confirms the marker, then the expiry DELETE fails.
        self.apple.remove_behaviors = [("history", "raise_before")]
        with self.assertRaises(dj.PlanApplyError):
            self.run_day(5)
        self.assertIn("101", {row["catalog_id"] for row in self.state()["history"]})
        self.assertEqual(self.run_day(6), 0)
        self.assertEqual(
            set(self.ids("history")), {row["catalog_id"] for row in self.state()["history"]}
        )
        self.assertNotIn("101", self.ids("history"))


class SelectionTests(unittest.TestCase):
    def select(self, count, *, broken=(), top_up=None, target=5, error=None):
        apple = FakeApple()

        def search(title, artist):
            if title in broken:
                raise error or dj.AppleMusicError("HTTP 500")
            return [catalog_song(title, title, artist)]

        apple.search_results["*"] = search
        return dj.select_valid_tracks_report(
            [self.candidate(i) for i in range(count)],
            apple=apple,
            daily_track_count=target,
            blacklist=dj.ExclusionIndex(),
            recent=dj.ExclusionIndex(),
            sleep=no_sleep,
            top_up=top_up,
        )

    @staticmethod
    def candidate(index):
        return dj.RecommendationCandidate(
            title=f"Song{index}", artist=f"Artist{index}", reason="", category="preference"
        )

    def test_short_model_response_uses_top_up(self):
        report = self.select(4, top_up=lambda *_: [self.candidate(i) for i in range(10, 16)])
        self.assertEqual(len(report.picks), 5)
        self.assertTrue(report.top_up_used)

    def test_short_response_still_fails_when_top_up_is_insufficient(self):
        with self.assertRaises(dj.DailyDJError):
            self.select(4, top_up=lambda *_: [])

    def test_isolated_search_error_skips_one_candidate(self):
        report = self.select(8, broken={"Song1"})
        self.assertEqual(len(report.picks), 5)
        self.assertEqual(report.search_errors, 1)

    def test_outage_and_expired_token_still_abort(self):
        with self.assertRaises(dj.AppleMusicError):
            self.select(8, broken={f"Song{i}" for i in range(8)})
        with self.assertRaises(dj.AppleAuthExpiredError):
            self.select(8, broken={"Song1"}, error=dj.AppleAuthExpiredError("401"))

    def test_malformed_items_are_skipped_without_using_up_the_limit(self):
        good = [{"title": f"T{i}", "artist": f"A{i}"} for i in range(3)]
        payload = {
            "theme": "主题",
            "intro": "简介",
            "recommendations": [{"title": "x"}, "bad", *good],
        }
        _, _, candidates = dj.validate_recommendations_payload(payload, max_candidates=3)
        self.assertEqual([item.title for item in candidates], ["T0", "T1", "T2"])


if __name__ == "__main__":
    unittest.main()
