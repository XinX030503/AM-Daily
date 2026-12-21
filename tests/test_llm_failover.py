import json
import unittest
from unittest import mock

import httpx

import daily_dj as dj
from test_daily_dj import base_env


HTTP_CLIENT = httpx.Client
BACKUP = {
    "LLM_FALLBACK_BASE_URL": "https://backup.example/v1/",
    "LLM_FALLBACK_API_KEY": "fake-backup-key",
    "LLM_FALLBACK_MODEL": "backup-model",
}


class FailoverTests(unittest.TestCase):
    def test_backup_settings_are_optional_and_independent(self):
        self.assertIsNone(dj.load_config(base_env()).llm_fallback)
        self.assertIsNone(
            dj.load_config(base_env(**dict.fromkeys(BACKUP, ""))).llm_fallback
        )
        config = dj.load_config(base_env(**BACKUP, LLM_TEMPERATURE="0.5"))
        self.assertEqual(config.llm_fallback.base_url, "https://backup.example/v1")
        self.assertEqual(config.llm_fallback.model, "backup-model")
        self.assertIsNone(config.llm_fallback.temperature)
        self.assertEqual(config.llm_temperature, 0.5)
        self.assertNotIn(BACKUP["LLM_FALLBACK_API_KEY"], repr(config))
        config = dj.load_config(base_env(**BACKUP, LLM_FALLBACK_TEMPERATURE="0.7"))
        self.assertEqual(config.llm_fallback.temperature, 0.7)

    def test_partial_and_invalid_backup_config(self):
        with self.assertRaisesRegex(dj.ConfigError, "LLM_FALLBACK_API_KEY"):
            dj.load_config(base_env(LLM_FALLBACK_BASE_URL=BACKUP["LLM_FALLBACK_BASE_URL"]))
        with self.assertRaisesRegex(dj.ConfigError, "LLM_FALLBACK_TEMPERATURE"):
            dj.load_config(base_env(**BACKUP, LLM_FALLBACK_TEMPERATURE="NaN"))
        with self.assertRaisesRegex(dj.ConfigError, "LLM_FALLBACK_BASE_URL"):
            dj.load_config(
                base_env(**(BACKUP | {"LLM_FALLBACK_BASE_URL": "https://backup.example/?key=abc"}))
            )

    def make_client(self, handlers, *, backup=True):
        config = dj.load_config(
            base_env(
                LLM_BASE_URL="https://primary.example/openai",
                LLM_API_KEY="fake-primary-key",
                LLM_MODEL="primary-model",
                **(BACKUP if backup else {}),
            )
        )
        client = mock.patch.object(
            dj.httpx,
            "Client",
            side_effect=[
                HTTP_CLIENT(transport=httpx.MockTransport(handler))
                for handler in handlers
            ],
        )
        self.enterContext(client)
        self.enterContext(mock.patch.object(dj.LLMClient, "_delay", return_value=0))
        return self.enterContext(dj.open_llm_client(config))

    @staticmethod
    def response(route):
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps({"route": route})}}]}
        )

    @staticmethod
    def call(llm):
        return llm.chat_json("system", "user", lambda item: item["route"])

    def test_gemini_429_then_503_switches_and_backup_handles_later_requests(self):
        primary_status = iter([429, 503])
        seen = []

        def primary(req):
            seen.append(("primary", req))
            return httpx.Response(next(primary_status))

        def backup(req):
            seen.append(("backup", req))
            return self.response("backup")

        llm = self.make_client([primary, backup])
        with self.assertLogs(dj.logger, level="INFO") as log:
            self.assertEqual(self.call(llm), "backup")
            self.assertEqual(self.call(llm), "backup")
        self.assertIn("切换到备用接口", "\n".join(log.output))
        self.assertEqual([route for route, _ in seen], ["primary", "primary", "backup", "backup"])
        for route, req in seen:
            payload = json.loads(req.content)
            self.assertEqual(req.url.host, f"{route}.example")
            self.assertEqual(req.headers["Authorization"], f"Bearer fake-{route}-key")
            self.assertEqual(payload["model"], f"{route}-model")
            self.assertEqual(payload["response_format"], {"type": "json_object"})
            self.assertEqual(payload["messages"], [
                {"role": "system", "content": "system"},
                {"role": "user", "content": "user"},
            ])
            if route == "primary":
                self.assertEqual(req.url.path, "/openai/chat/completions")
                self.assertEqual(payload["temperature"], dj.DEFAULT_LLM_TEMPERATURE)
            else:
                self.assertEqual(req.url.path, "/v1/chat/completions")
                self.assertNotIn("temperature", payload)

    def test_primary_recovers_on_retry_without_contacting_backup(self):
        primary = mock.Mock(side_effect=[httpx.Response(503), self.response("primary")])
        backup = mock.Mock()
        llm = self.make_client([primary, backup])
        self.assertEqual(self.call(llm), "primary")
        self.assertEqual(primary.call_count, 2)
        backup.assert_not_called()

    def test_primary_without_backup_keeps_original_retries(self):
        primary = mock.Mock(return_value=httpx.Response(503))
        llm = self.make_client([primary], backup=False)
        with self.assertRaisesRegex(dj.LLMError, "503"):
            self.call(llm)
        self.assertEqual(primary.call_count, dj.LLM_MAX_RETRIES + 1)

    def test_both_fail_without_including_keys(self):
        primary = mock.Mock(return_value=httpx.Response(503))
        backup = mock.Mock(
            return_value=httpx.Response(
                401, json={"error": {"message": "fake-backup-key fake-primary-key"}}
            )
        )
        llm = self.make_client([primary, backup])
        with self.assertRaises(dj.LLMError) as exc:
            self.call(llm)
        message = str(exc.exception)
        for text in ("503", "401", "LLM_FALLBACK_API_KEY"):
            self.assertIn(text, message)
        for key in ("fake-backup-key", "fake-primary-key"):
            self.assertNotIn(key, message)
        self.assertEqual(primary.call_count, 2)
        backup.assert_called_once()

    def test_invalid_primary_json_also_uses_backup(self):
        primary = mock.Mock(return_value=httpx.Response(200, json={"choices": []}))
        llm = self.make_client([primary, lambda req: self.response("backup")])
        self.assertEqual(self.call(llm), "backup")
        self.assertEqual(primary.call_count, 2)

    def test_network_timeout_uses_backup_and_next_run_starts_on_primary(self):
        failed_primary = mock.Mock(side_effect=httpx.ReadTimeout("read timed out"))
        working_backup = mock.Mock(return_value=self.response("backup"))
        first_run = self.make_client([failed_primary, working_backup])
        self.assertEqual(self.call(first_run), "backup")
        self.assertEqual(failed_primary.call_count, 2)
        working_backup.assert_called_once()

        next_primary = mock.Mock(return_value=self.response("primary"))
        next_backup = mock.Mock()
        next_run = self.make_client([next_primary, next_backup])
        self.assertEqual(self.call(next_run), "primary")
        next_primary.assert_called_once()
        next_backup.assert_not_called()

    def test_workflow_passes_optional_backup_settings(self):
        workflow = (dj.BASE_DIR / ".github/workflows/daily_dj.yml").read_text(encoding="utf-8")
        for name in BACKUP:
            self.assertIn(name + ": ${{ secrets." + name + " }}", workflow)
        self.assertIn("vars.LLM_FALLBACK_TEMPERATURE", workflow)
