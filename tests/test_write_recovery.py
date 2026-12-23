"""Require durable append intent and retain expiry records on failed deletes."""

import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import httpx
from test_daily_dj import FakeApple, FakeLLM, catalog_song, llm_payload, make_config, make_jwt

import daily_dj as dj
from daily_dj_adapter import AppleMusicClient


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
                self.assertEqual(sum(sent[0] == playlist for sent in self.posts), 1)
                self.assertEqual((plan["append_ambiguous"], plan["archive_ambiguous"]), ([], []))
                self.apple.get_library_playlist_tracks = real_get
                self.assertEqual(self.run_day(2, hour=1), 0)
                self.assertEqual(self.ids("today"), ["201", "202"])

    def test_unauthorized_second_batch_stays_uncertain(self):
        posts = []

        def handler(request):
            posts.append(request)
            return httpx.Response(204 if len(posts) == 1 else 401)

        with AppleMusicClient(
            user_token="unit-token", transport=httpx.MockTransport(handler), sleep=no_sleep
        ) as client:
            client._dev_token = make_jwt()
            with self.assertRaises(dj.AppleWriteError) as caught:
                client.add_tracks_to_playlist("p.test", [str(i) for i in range(51)])
        self.assertTrue(caught.exception.may_have_written)
        self.assertEqual(caught.exception.status_code, 401)
        self.assertEqual(len(posts), 2)

    def test_unauthorized_first_batch_is_rejected_without_retry(self):
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(401)

        with AppleMusicClient(
            user_token="unit-token", transport=httpx.MockTransport(handler), sleep=no_sleep
        ) as client:
            client._dev_token = make_jwt()
            with self.assertRaises(dj.AppleAuthExpiredError):
                client.add_tracks_to_playlist("p.test", ["101"])
        self.assertEqual(len(requests), 1)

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
