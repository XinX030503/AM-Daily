"""Selection regressions for incomplete model output and transient catalog failures."""

import unittest

from test_daily_dj import FakeApple, catalog_song

import daily_dj as dj


def no_sleep(_):
    pass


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

    def test_search_errors_are_consecutive_and_redacted(self):
        secret = "test-private-catalog-secret"
        dj.register_secret(secret)
        with self.assertLogs("daily_dj", level="WARNING") as logs:
            report = self.select(
                14,
                broken={f"Song{i}" for i in (0, 1, 3, 4)},
                error=dj.AppleMusicError(secret),
            )
        self.assertEqual(report.search_errors, 4)
        self.assertNotIn(secret, "\n".join(logs.output))

    def test_outage_and_expired_token_still_abort(self):
        with self.assertRaisesRegex(dj.AppleMusicError, "连续失败 3 次"):
            self.select(8, broken={f"Song{i}" for i in range(8)})
        with self.assertRaises(dj.AppleAuthExpiredError):
            self.select(8, broken={"Song1"}, error=dj.AppleAuthExpiredError("401"))

    def test_malformed_items_are_skipped_without_using_up_the_limit(self):
        good = [{"title": f"T{i}", "artist": f"A{i}"} for i in range(3)]
        payload = {
            "theme": "主题",
            "intro": "简介",
            "recommendations": [
                {"title": "x"},
                "bad",
                {"title": 42, "artist": "A"},
                {"title": "T", "artist": ["A"]},
                *good,
            ],
        }
        _, _, candidates = dj.validate_recommendations_payload(payload, max_candidates=3)
        self.assertEqual([item.title for item in candidates], ["T0", "T1", "T2"])


if __name__ == "__main__":
    unittest.main()
