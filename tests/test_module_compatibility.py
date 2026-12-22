"""Ensure the legacy entry point shares the implementation and state paths."""

import os
import subprocess
import sys
import unittest
from pathlib import Path

import daily_dj as legacy


class ModuleCompatibilityTests(unittest.TestCase):
    def test_facade_preserves_identity_and_paths(self):
        from am_daily import config, errors, models, planner, security, state

        self.assertIs(legacy.Config, config.Config)
        self.assertIs(legacy.LibraryTrack, models.LibraryTrack)
        self.assertIs(legacy.AppleWriteError, errors.AppleWriteError)
        self.assertIs(legacy.apply_update_plan, planner.apply_update_plan)
        self.assertIs(legacy.load_state, state.load_state)
        fixture = "module-shared-fixture-token"
        legacy.register_secret(fixture)
        self.assertNotIn(fixture, security.redact(fixture))
        self.assertEqual(legacy.STATE_FILE, Path(legacy.__file__).with_name("state.json"))
        self.assertEqual(legacy.ENV_FILE, Path(legacy.__file__).with_name(".env"))

    def test_script_help_has_all_legacy_flags(self):
        run = subprocess.run(
            [sys.executable, legacy.__file__, "--help"],
            cwd=Path(legacy.__file__).parent.parent,
            env={**os.environ, "PYTHONUTF8": "1"},
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        for flag in (
            "--dry-run",
            "--sync-state",
            "--discard-pending",
            "--recover",
            "--prepare",
            "--apply",
            "--force",
            "--persist-remote",
            "--write-summary",
        ):
            with self.subTest(flag=flag):
                self.assertIn(flag, run.stdout)
