"""Tests for deployment behavior added to the credential-free template."""

import io
import os
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from test_daily_dj import FakeApple, FakeLLM, base_env, llm_payload, make_config

import daily_dj as dj
from scripts import configure


class TemplateTests(unittest.TestCase):
    def test_empty_state(self):
        self.assertEqual(dj.load_state(dj.STATE_FILE), dj.empty_state())

    def test_adapter_is_required_and_fails_before_network(self):
        with (
            mock.patch.dict(os.environ, base_env(), clear=True),
            mock.patch.object(dj, "load_dotenv"),
            mock.patch.object(
                dj.importlib,
                "import_module",
                side_effect=ModuleNotFoundError(name="daily_dj_adapter"),
            ),
            mock.patch.object(dj, "LLMClient") as llm,
        ):
            self.assertEqual(dj.main(["--dry-run"]), 1)
        llm.assert_not_called()

    def test_adapter_receives_selected_storefront(self):
        fake = FakeApple()
        fake.storefront = "us"
        factory = mock.Mock(return_value=nullcontext(fake))
        module = SimpleNamespace(create_adapter=factory)
        with (
            mock.patch.object(dj.importlib, "import_module", return_value=module),
            dj.load_apple_adapter("us") as adapter,
        ):
            self.assertIs(adapter, fake)
        factory.assert_called_once_with(storefront="us")

    def test_ids_are_distinct_library_playlist_ids(self):
        with self.assertRaises(dj.ConfigError):
            dj.load_config(base_env(TODAY_PLAYLIST_ID="pl.u-shared"))
        with self.assertRaises(dj.ConfigError):
            dj.load_config(
                base_env(TODAY_PLAYLIST_ID="p.same", HISTORY_PLAYLIST_ID="p.same")
            )

    def test_personal_notes_reach_prompt(self):
        llm = FakeLLM(llm_payload([("Track", "Artist", "preference")]))
        with tempfile.TemporaryDirectory() as temp:
            config = make_config(Path(temp), listener_preferences="Prefer jazz flute.")
            dj.generate_recommendations(
                llm,
                config=config,
                today=dj.current_date(config.app_timezone),
                profile=dj.ListeningProfile(),
                blacklist=[],
            )
        system, user = llm.calls[0]
        self.assertNotIn("Prefer jazz flute.", system)
        self.assertIn("Prefer jazz flute.", user)

    def test_configure_never_writes_or_replaces_keys(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            mock.patch.object(configure, "ROOT", Path(temp)),
            mock.patch.object(configure, "is_timezone", return_value=True),
            mock.patch(
                "builtins.input",
                side_effect=["us", "", "p.today", "p.today", "p.archive", "model-id"],
            ),
            mock.patch("sys.stdout", new_callable=io.StringIO),
        ):
            src = Path(temp) / ".env.example"
            src.write_text(
                (dj.BASE_DIR / ".env.example").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            self.assertEqual(configure.main(), 0)
            path = Path(temp) / ".env"
            data = path.read_text(encoding="utf-8")
            self.assertIn("TODAY_PLAYLIST_ID=p.today\n", data)
            self.assertIn("HISTORY_PLAYLIST_ID=p.archive\n", data)
            self.assertIn("LLM_API_KEY=\n", data)
            self.assertIn("APPLE_USER_TOKEN=\n", data)
            self.assertIn("APPLE_STOREFRONT=us\n", data)
            self.assertEqual(configure.main(), 1)
            self.assertEqual(path.read_text(encoding="utf-8"), data)

    def test_workflow_safety_defaults(self):
        workflow = (dj.BASE_DIR / ".github/workflows/daily_dj.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("github.event.repository.private", workflow)
        self.assertIn("vars.ENABLE_DAILY_SCHEDULE == 'true'", workflow)
        self.assertLess(workflow.index("default: true"), workflow.index("      force:"))
        self.assertIn("--apply --persist-remote", workflow)
        self.assertIn("--recover --persist-remote", workflow)
        self.assertIn("secrets.LISTENER_PREFERENCES", workflow)
        self.assertIn("APPLE_USER_TOKEN: ${{ secrets.APPLE_USER_TOKEN }}", workflow)

    def test_cli_dry_run_checks_both_configured_playlist_ids_before_selection(self):
        fake = FakeApple()
        with (
            mock.patch.dict(
                os.environ,
                base_env(TODAY_PLAYLIST_ID="p.today", HISTORY_PLAYLIST_ID="p.history"),
                clear=True,
            ),
            mock.patch.object(dj, "load_dotenv"),
            mock.patch.object(dj, "load_apple_adapter", return_value=nullcontext(fake)),
            mock.patch.object(dj, "LLMClient"),
            mock.patch.object(dj, "run_pipeline", return_value=0) as pipeline,
            mock.patch.object(
                fake, "get_library_playlist_tracks", return_value=[]
            ) as read,
        ):
            self.assertEqual(dj.main(["--dry-run"]), 0)
        self.assertEqual(
            read.call_args_list, [mock.call("p.today"), mock.call("p.history")]
        )
        self.assertTrue(pipeline.call_args.args[0].dry_run)

    def test_cli_dry_run_with_unreadable_playlist_does_not_call_pipeline(self):
        fake = FakeApple()
        with (
            mock.patch.dict(
                os.environ,
                base_env(TODAY_PLAYLIST_ID="p.today", HISTORY_PLAYLIST_ID="p.invalid"),
                clear=True,
            ),
            mock.patch.object(dj, "load_dotenv"),
            mock.patch.object(dj, "load_apple_adapter", return_value=nullcontext(fake)),
            mock.patch.object(dj, "LLMClient"),
            mock.patch.object(dj, "run_pipeline") as pipeline,
            mock.patch.object(
                fake,
                "get_library_playlist_tracks",
                side_effect=[[], dj.AppleMusicError("HTTP 404")],
            ),
        ):
            self.assertEqual(dj.main(["--dry-run"]), 1)
        pipeline.assert_not_called()
