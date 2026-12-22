import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from test_daily_dj import (
    FakeApple,
    FakeLLM,
    base_env,
    catalog_song,
    lib_track,
    llm_payload,
    make_config,
)

import daily_dj as dj


def no_sleep(_):
    pass


class ManualRefreshTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.day = date(2026, 12, 22)
        self.manual = make_config(
            self.root, daily_track_count=1, force=True, archive_history=False
        )
        self.scheduled = make_config(self.root, daily_track_count=1)
        self.old = lib_track("i.100", "100", "Previous", "Previous Artist")
        self.expired = lib_track("i.99", "99", "Expired", "Expired Artist")
        self.history = [{"catalog_id": "99", "archived_date": "2026-12-01"}]
        self.apple = FakeApple(
            today_tracks=[self.old],
            history_tracks=[self.expired],
            search_results={
                (f"Track {cid}", f"Artist {cid}"): [
                    catalog_song(str(cid), f"Track {cid}", f"Artist {cid}")
                ]
                for cid in range(101, 106)
            },
        )

    def seed_state(self, previous_date):
        state = dj.empty_state()
        state["last_run"] = {"date": previous_date.isoformat()}
        state["last_scheduled_date"] = previous_date.isoformat()
        state["history"] = self.history
        dj.save_state(self.manual.state_path, state)

    def llm(self, cid):
        return FakeLLM(
            llm_payload([(f"Track {cid}", f"Artist {cid}", "preference")])
        )

    def run_update(self, config, cid, day=None):
        self.assertEqual(
            dj.run_pipeline(
                config, self.apple, self.llm(cid), today=day or self.day, sleep=no_sleep
            ),
            0,
        )

    def assert_history_untouched(self):
        self.assertFalse(any(event[1:2] == ("history",) for event in self.apple.events))
        self.assertEqual(self.apple.playlists["history"], [self.expired])
        self.assertEqual(dj.load_state(self.manual.state_path)["history"], self.history)

    def test_same_day_refresh_only_archives_the_final_version_on_the_next_day(self):
        self.seed_state(self.day)
        self.run_update(self.manual, 101)
        self.run_update(self.manual, 102)
        self.assert_history_untouched()
        self.assertEqual([t.catalog_id for t in self.apple.playlists["today"]], ["102"])
        self.run_update(self.scheduled, 103)  # 当天定时已经完成，重复定时不覆盖手动版
        self.assertEqual([t.catalog_id for t in self.apple.playlists["today"]], ["102"])
        self.assert_history_untouched()
        self.run_update(self.scheduled, 103, self.day + timedelta(days=1))
        self.assertEqual([t.catalog_id for t in self.apple.playlists["history"]], ["102"])

    def test_refresh_before_schedule_preserves_previous_day_for_scheduled_archive(self):
        self.seed_state(self.day - timedelta(days=1))
        self.run_update(self.manual, 101)
        self.run_update(self.manual, 102)
        self.assert_history_untouched()
        state = dj.load_state(self.manual.state_path)
        self.assertEqual(
            [t["catalog_id"] for t in state["deferred_archive_tracks"]], ["100"]
        )
        self.run_update(self.scheduled, 103)
        self.assertEqual([t.catalog_id for t in self.apple.playlists["history"]], ["100"])
        self.assertEqual([t.catalog_id for t in self.apple.playlists["today"]], ["103"])
        self.assertEqual(
            dj.load_state(self.manual.state_path)["deferred_archive_tracks"], []
        )

    def test_pending_manual_refresh_keeps_its_mode_when_schedule_recovers_it(self):
        self.seed_state(self.day - timedelta(days=1))
        dj.prepare_update(
            self.manual, self.apple, self.llm(101), today=self.day, sleep=no_sleep
        )
        self.assertFalse(
            dj.load_state(self.manual.state_path)["pending_update"]["archive_history"]
        )
        dj.recover_pending_update(
            self.scheduled, self.apple, today=self.day, sleep=no_sleep
        )
        self.assert_history_untouched()
        self.run_update(self.scheduled, 102)
        self.assertEqual([t.catalog_id for t in self.apple.playlists["history"]], ["100"])

    def test_manual_refresh_refuses_to_execute_pending_scheduled_plan(self):
        self.seed_state(self.day - timedelta(days=1))
        dj.prepare_update(
            self.scheduled, self.apple, self.llm(101), today=self.day, sleep=no_sleep
        )
        before = self.manual.state_path.read_bytes()
        self.apple.events.clear()
        for command in (dj.recover_pending_update, dj.apply_pending_update):
            with self.assertRaisesRegex(dj.DailyDJError, "尚未完成的定时更新计划"):
                command(self.manual, self.apple, today=self.day, sleep=no_sleep)
        self.assertEqual(self.apple.events, [])
        self.assertEqual(self.manual.state_path.read_bytes(), before)

    def test_runner_configuration_enables_archiving_only_in_scheduled_mode(self):
        self.assertFalse(dj.load_config(base_env(), force=True).archive_history)
        self.assertFalse(
            dj.load_config(base_env(DAILY_DJ_SCHEDULED="false")).archive_history
        )
        self.assertTrue(
            dj.load_config(base_env(DAILY_DJ_SCHEDULED="true")).archive_history
        )
