"""Regression tests for version filtering, preferences, and search locales."""

import unittest
from datetime import date
from unittest.mock import patch

import httpx

import daily_dj as dj
from daily_dj_adapter import AppleMusicClient


class PromptAndVersionTests(unittest.TestCase):
    def test_preferences_heading_is_readable(self):
        prompt = dj.build_user_prompt(
            today=date(2030, 1, 1),
            storefront="jp",
            daily_track_count=5,
            profile=dj.ListeningProfile(recent=[], heavy=[]),
            blacklist=[],
            dedupe_days=30,
            listener_preferences="喜欢原声乐器",
        )
        self.assertIn("【用户补充偏好】", prompt)
        self.assertIn("喜欢原声乐器", prompt)
        self.assertNotIn("???", prompt)

    def test_instrumental_opt_in_still_excludes_other_versions(self):
        for keyword in ("Instrumental", "Off Vocal", "オフボーカル", "Inst."):
            with self.subTest(keyword=keyword):
                self.assertTrue(dj.is_excluded_version("Song", keyword))
                self.assertFalse(
                    dj.is_excluded_version(
                        "Song",
                        keyword,
                        allow_instrumental=True,
                    )
                )
        for keyword in ("Karaoke", "Cover", "TV Size", "Music Box", "カバー"):
            with self.subTest(keyword=keyword):
                self.assertTrue(
                    dj.is_excluded_version(
                        "Song (Instrumental)",
                        keyword,
                        allow_instrumental=True,
                    )
                )
        self.assertFalse(dj.is_excluded_version("Undercover", allow_instrumental=True))


class SearchLocaleTests(unittest.TestCase):
    def test_song_and_artist_search_share_storefront_locale(self):
        for code, language in {
            "jp": "ja-JP",
            "cn": "zh-Hans-CN",
            "tw": "zh-Hant-TW",
            "hk": "zh-Hant-HK",
            "kr": "ko-KR",
            "us": None,
        }.items():
            with (
                self.subTest(storefront=code),
                AppleMusicClient(
                    user_token="fixture",
                    storefront=code,
                ) as client,
                patch.object(
                    client,
                    "_request",
                    return_value=httpx.Response(200, json={}),
                ) as request,
            ):
                client.search_song("Song", "Artist")
                client.search_artists("Artist")
                self.assertEqual(request.call_count, 2)
                for call in request.call_args_list:
                    self.assertEqual(call.args[1], f"/v1/catalog/{code}/search")
                    self.assertEqual(call.kwargs["params"].get("l"), language)
