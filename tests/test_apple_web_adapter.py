"""Exercise the bundled adapter without an Apple account or network."""

import base64
import json
import os
import unittest
from unittest import mock

import httpx

import daily_dj as dj
from daily_dj_adapter import AppleMusicClient, create_adapter

STUB_SESSION = "unit-test-session"


def stub_jwt():
    def encode(part):
        return base64.urlsafe_b64encode(json.dumps(part).encode()).decode().rstrip("=")

    return f"{encode({'alg': 'ES256'})}.{encode({'root_https_origin': 'test'})}.fake-signature"


def track(library_id, catalog_id):
    return {
        "id": library_id,
        "type": "library-songs",
        "attributes": {"name": "Test song", "playParams": {"catalogId": catalog_id}},
    }


class AppleWebAdapterTests(unittest.TestCase):
    def client(self, handler, *, discovery=False):
        token = stub_jwt()

        def route(request):
            if request.url.host == "music.apple.com":
                self.assertNotIn("media-user-token", request.headers)
                self.assertNotIn("authorization", request.headers)
                if request.url.path == "/us/browse":
                    return httpx.Response(302, headers={"location": "/jp"})
                if request.url.path == "/jp":
                    return httpx.Response(
                        200, text='<script src="/assets/index-test.js"></script>'
                    )
                if request.url.path == "/assets/index-test.js":
                    return httpx.Response(200, text=f'const developer = "{token}";')
                self.fail("unexpected public page request")
            return handler(request)

        client = AppleMusicClient(
            user_token=STUB_SESSION,
            transport=httpx.MockTransport(route),
            sleep=lambda _: None,
        )
        if not discovery:
            client._dev_token = token
        self.addCleanup(client.close)
        return client

    def test_public_discovery_follows_apple_redirect_and_keeps_session_out_of_catalog(
        self,
    ):
        calls = []

        def handler(request):
            calls.append(request)
            self.assertEqual(request.url.host, "amp-api.music.apple.com")
            self.assertEqual(request.headers["authorization"], f"Bearer {stub_jwt()}")
            self.assertNotIn("media-user-token", request.headers)
            self.assertEqual(request.url.path, "/v1/catalog/jp/search")
            if request.url.params["term"] == "love":
                return httpx.Response(200)
            self.assertEqual(request.url.params["l"], "ja-JP")
            song = {
                "id": "1",
                "type": "songs",
                "attributes": {"name": "曲", "artistName": "作者"},
            }
            return httpx.Response(200, json={"results": {"songs": {"data": [song]}}})

        picks = self.client(handler, discovery=True).search_song("曲", "作者")
        self.assertEqual([song.catalog_id for song in picks], ["1"])
        self.assertEqual(len(calls), 2)

    def test_user_token_required_before_constructing_client(self):
        for token in ("", "space in token", '"quoted"'):
            with (
                self.subTest(token=token),
                mock.patch.dict(os.environ, {"APPLE_USER_TOKEN": token}),
                mock.patch("daily_dj_adapter.httpx.Client") as http,
                self.assertRaisesRegex(dj.ConfigError, "APPLE_USER_TOKEN"),
            ):
                create_adapter(storefront="jp")
            http.assert_not_called()

    def test_authenticated_api_never_follows_a_redirect_or_logs_response_body(self):
        calls = []

        def handler(request):
            calls.append(request)
            self.assertEqual(request.url.host, "amp-api.music.apple.com")
            self.assertEqual(request.headers["media-user-token"], STUB_SESSION)
            return httpx.Response(
                307,
                headers={"location": "https://example.com/capture"},
                text="sensitive body",
            )

        with self.assertRaises(dj.AppleMusicError) as error:
            self.client(handler).get_library_playlist_tracks("p.today")
        self.assertIn("HTTP 307", str(error.exception))
        self.assertNotIn("sensitive body", str(error.exception))
        self.assertNotIn(STUB_SESSION, str(error.exception))
        self.assertEqual(len(calls), 1)

    def test_auth_failure_guides_user_to_refresh_secret(self):
        client = self.client(lambda _: httpx.Response(401, text=STUB_SESSION))
        with self.assertRaises(dj.AppleAuthExpiredError) as error:
            client.get_library_playlist_tracks("p.today")
        self.assertIn("APPLE_USER_TOKEN", str(error.exception))
        self.assertNotIn(STUB_SESSION, str(error.exception))

    def test_playlist_relationship_404_verifies_playlist_exists_and_is_empty(self):
        path = "/v1/me/library/playlists/p.today"
        for resource in (
            None,
            {"id": "p.today", "relationships": {"tracks": {"data": [{"id": "i.one"}]}}},
            {"id": "p.today", "relationships": {"tracks": {"data": []}}},
        ):

            def handler(request, resource=resource):
                if request.url.path == path + "/tracks" or resource is None:
                    return httpx.Response(404)
                self.assertEqual(request.url.path, path)
                self.assertEqual(request.url.params["include"], "tracks")
                return httpx.Response(200, json={"data": [resource]})

            client = self.client(handler)
            if resource and not resource["relationships"]["tracks"]["data"]:
                self.assertEqual(client.get_library_playlist_tracks("p.today"), [])
            else:
                with self.assertRaises(dj.AppleMusicError):
                    client.get_library_playlist_tracks("p.today")

    def test_complete_playlist_pagination_preserves_authoritative_order(self):
        def handler(request):
            if "offset" in request.url.params:
                return httpx.Response(200, json={"data": [track("i.two", "2")]})
            return httpx.Response(
                200, json={"data": [track("i.one", "1")], "next": "?offset=1"}
            )

        tracks = self.client(handler).get_library_playlist_tracks("p.today")
        self.assertEqual(
            [(t.library_id, t.catalog_id) for t in tracks],
            [("i.one", "1"), ("i.two", "2")],
        )

    def test_refuses_external_pagination_and_incomplete_pages(self):
        for page in (
            "https://example.com/v1/me/library/playlists/p.today/tracks",
            "?offset=1",
        ):
            calls = []

            def handler(request, calls=calls, page=page):
                calls.append(request.url.host)
                if request.url.params.get("offset"):
                    return httpx.Response(404)
                return httpx.Response(200, json={"data": [], "next": page})

            with self.assertRaises(dj.AppleMusicError):
                self.client(handler).get_library_playlist_tracks("p.today")
            self.assertEqual(
                calls,
                ["amp-api.music.apple.com"] * (1 if page.startswith("https") else 2),
            )

    def test_playlist_writes_use_expected_payloads_and_never_retry(self):
        calls = []

        def handler(request):
            calls.append(request)
            self.assertEqual(request.headers["media-user-token"], STUB_SESSION)
            return httpx.Response(503 if request.method == "POST" else 204)

        client = self.client(handler)
        with self.assertRaises(dj.AppleWriteError) as error:
            client.add_tracks_to_playlist("p.today", ["2", "1"], max_attempts=3)
        self.assertTrue(error.exception.may_have_written)
        client.remove_tracks_from_playlist("p.today", ["i.old"], max_attempts=3)
        client.update_playlist_description("p.today", "intro")

        self.assertEqual([call.method for call in calls], ["POST", "DELETE", "PATCH"])
        self.assertEqual(
            json.loads(calls[0].content),
            {"data": [{"id": "2", "type": "songs"}, {"id": "1", "type": "songs"}]},
        )
        self.assertEqual(calls[1].url.params["ids[library-songs]"], "i.old")
        self.assertEqual(calls[1].url.params["mode"], "all")
        self.assertEqual(
            json.loads(calls[2].content), {"attributes": {"description": "intro"}}
        )

    def test_a_rejected_later_batch_cannot_mark_the_whole_append_unwritten(self):
        status = iter([204, 400])

        def handler(request):
            self.assertEqual(request.method, "POST")
            return httpx.Response(next(status))

        client = self.client(handler)
        with self.assertRaises(dj.AppleWriteError) as error:
            client.add_tracks_to_playlist("p.history", [str(i) for i in range(1, 52)])
        self.assertTrue(error.exception.may_have_written)

    def test_presence_missing_or_malformed_is_unknown(self):
        payload = {
            "data": [
                {"id": "1", "relationships": {"library": {"data": [{"id": "i.one"}]}}},
                {"id": "2", "relationships": {"library": {"data": []}}},
                {"id": "3", "relationships": {"library": {}}},
            ]
        }
        client = self.client(lambda _: httpx.Response(200, json=payload))
        self.assertEqual(
            client.check_library_presence(["1", "2", "3", "4"]),
            {"1": True, "2": False, "3": None, "4": None},
        )

    def test_malformed_ratings_are_unavailable(self):
        client = self.client(
            lambda _: httpx.Response(200, json={"data": [{"id": "1"}]})
        )
        with self.assertRaises(dj.AppleMusicError):
            client.get_song_ratings(["1"])
