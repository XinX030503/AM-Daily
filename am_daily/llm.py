"""OpenAI-compatible model requests, parsing, and provider failover."""

from __future__ import annotations

import json
import math
import random
import re
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from typing import Any, Protocol, Self

import httpx

from .config import (
    Config,
)
from .constants import (
    DEFAULT_LLM_TEMPERATURE,
    FENCED_BLOCK_RE,
    LLM_FAILOVER_MAX_RETRIES,
    LLM_MAX_RETRIES,
    LLM_MAX_RETRY_AFTER,
    THINK_BLOCK_RE,
    T,
)
from .errors import (
    LLMError,
)
from .security import (
    logger,
    redact,
    register_secret,
)
from .text import (
    clean_single_line,
)


def chat_completions_url(base_url: str) -> str:
    return f"{base_url.rstrip('/')}/chat/completions"


def strip_think_tags(text: str) -> str:
    previous = None
    cleaned = text or ""
    while previous != cleaned:
        previous = cleaned
        cleaned = THINK_BLOCK_RE.sub("", cleaned)
    lowered = cleaned.lower()
    if "</think>" in lowered:
        idx = lowered.find("</think>")
        prefix = cleaned[:idx]
        if "{" not in prefix:
            cleaned = cleaned[idx + len("</think>") :]
    return cleaned.strip().lstrip("\ufeff").strip()


def parse_llm_json(content: str) -> dict[str, Any]:
    """剥离 <think> 与 Markdown 代码块后解析 JSON 对象，出错只抛安全提示。"""
    if not isinstance(content, str) or not content.strip():
        raise ValueError("模型返回内容为空")

    text = strip_think_tags(content)
    if not text:
        raise ValueError("剥离思考标签后模型返回内容为空")

    fenced_blocks = [
        m.group(1).strip() for m in FENCED_BLOCK_RE.finditer(text) if m.group(1).strip()
    ]
    # 候选顺序：原文 -> 去掉代码块后的正文（兼容“先给代码块草稿、最后给正文 JSON”）
    # -> 倒序代码块（兼容“先给草稿、最后用代码块给正式 JSON”）
    candidates: list[str] = [text]
    if fenced_blocks:
        without_fences = FENCED_BLOCK_RE.sub("", text).strip()
        if without_fences and without_fences != text:
            candidates.append(without_fences)
        candidates.extend(reversed(fenced_blocks))

    saw_non_object_json = False
    for candidate in candidates:
        attempts = [candidate]
        first_brace = candidate.find("{")
        last_brace = candidate.rfind("}")
        if first_brace != -1 and last_brace > first_brace:
            sliced = candidate[first_brace : last_brace + 1]
            if sliced != candidate:
                attempts.append(sliced)
        for attempt in attempts:
            try:
                parsed = json.loads(attempt)
            except (json.JSONDecodeError, TypeError):
                continue
            if isinstance(parsed, dict):
                return parsed
            saw_non_object_json = True

    if saw_non_object_json:
        raise ValueError("模型返回的 JSON 不是对象（应为 {...}）")
    raise ValueError("模型返回内容不是合法的 JSON 对象")


def _extract_choice_content(payload: Any) -> str:
    if not isinstance(payload, dict):
        raise ValueError("大模型响应不是 JSON 对象")  # noqa: TRY004 - 统一由调用方按可重试校验错误处理
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ValueError("大模型响应缺少 choices")
    first = choices[0] if isinstance(choices[0], dict) else {}
    message = first.get("message") if isinstance(first.get("message"), dict) else {}
    content = message.get("content")
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
            elif isinstance(part, str):
                parts.append(part)
        content = "".join(parts)
    if not isinstance(content, str) or not content.strip():
        raise ValueError("大模型响应缺少 choices[0].message.content 文本")
    return content


def _extract_provider_error(resp: httpx.Response) -> str:
    detail = ""
    try:
        payload = resp.json()
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict):
                detail = str(error.get("message") or "")
            elif isinstance(error, str):
                detail = error
            if not detail:
                detail = str(payload.get("message") or "")
    except ValueError:
        detail = resp.text
    detail = redact(clean_single_line(detail))
    return detail[:300]


def _rejects_response_format(resp: httpx.Response) -> bool:
    if resp.status_code != 400:
        return False
    try:
        data = resp.json()
    except ValueError:
        data = None
    if isinstance(data, dict):
        error = data.get("error", data)
        if isinstance(error, dict) and isinstance(error.get("param"), str):
            param = error["param"].strip()
            if param:
                return param == "response_format" or param.startswith("response_format.")
    return (
        re.search(r"\bresponse[ _-]format\b", _extract_provider_error(resp), re.IGNORECASE)
        is not None
    )


class LLMBackend(Protocol):
    def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        validator: Callable[[dict[str, Any]], T],
    ) -> T: ...


class LLMClient:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        temperature: float | None = DEFAULT_LLM_TEMPERATURE,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        max_retries: int = LLM_MAX_RETRIES,
        env_prefix: str = "LLM",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.url = chat_completions_url(base_url)
        self.model = model
        self.temperature = temperature
        self._api_key = api_key
        self._sleep = sleep
        self._max_retries = max(0, int(max_retries))
        self._env_prefix = env_prefix
        register_secret(api_key)
        self._http = httpx.Client(
            # 推理模型/长 JSON 输出可能较慢（实测 Gemini 4 生成 30 首候选可达 3 分钟），
            # 读超时放宽到 240 秒；4 次尝试仍在工作流 30 分钟上限内
            timeout=httpx.Timeout(240.0, connect=15.0),
            transport=transport,
            headers={"User-Agent": "AM-Daily/1.0"},
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    def _delay(self, retry_index: int, retry_after: float | None = None) -> float:
        if retry_after is not None:
            return max(1.0, min(retry_after, LLM_MAX_RETRY_AFTER))
        base = 2.0 * (2**retry_index)  # 2s、4s、8s
        return min(base + random.uniform(0.0, 0.3), 10.0)

    @staticmethod
    def _parse_retry_after(resp: httpx.Response) -> float | None:
        raw = resp.headers.get("retry-after")
        if not raw:
            return None
        try:
            value = float(raw.strip())
        except ValueError:
            return None
        if not math.isfinite(value) or value < 0:
            return None
        return value

    def build_payload(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "response_format": {"type": "json_object"},
        }
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        return payload

    def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        validator: Callable[[dict[str, Any]], T],
    ) -> T:
        """调用 /chat/completions，自动重试 429 / 5xx / 网络抖动 / JSON 或字段校验失败。"""
        payload = self.build_payload(system_prompt, user_prompt)
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        total_attempts = self._max_retries + 1
        last_validation_error = ""

        for attempt in range(total_attempts):
            try:
                resp = self._http.post(self.url, json=payload, headers=headers)
                if "response_format" in payload and _rejects_response_format(resp):
                    logger.warning(
                        "%s 接口拒绝 response_format（HTTP 400），省略该字段并重试一次",
                        self._env_prefix,
                    )
                    payload.pop("response_format")
                    resp = self._http.post(self.url, json=payload, headers=headers)
            except httpx.RequestError as exc:
                if attempt < self._max_retries:
                    delay = self._delay(attempt)
                    logger.warning(
                        "大模型网络请求失败（%s），%.1f 秒后重试（%s/%s）",
                        type(exc).__name__,
                        delay,
                        attempt + 1,
                        self._max_retries,
                    )
                    self._sleep(delay)
                    continue
                raise LLMError(
                    f"调用大模型失败（{type(exc).__name__}），已重试 {self._max_retries} 次"
                ) from None

            status = resp.status_code

            if status == 429 or status == 408 or status >= 500:
                if attempt < self._max_retries:
                    delay = self._delay(attempt, self._parse_retry_after(resp))
                    logger.warning(
                        "大模型接口返回 HTTP %s，%.1f 秒后重试（%s/%s）",
                        status,
                        delay,
                        attempt + 1,
                        self._max_retries,
                    )
                    self._sleep(delay)
                    continue
                if status == 429:
                    raise LLMError(
                        f"大模型接口触发限流（HTTP 429），重试 {self._max_retries} 次后仍失败，"
                        "请稍后再试或检查免费额度"
                    )
                raise LLMError(
                    f"大模型接口暂时不可用（HTTP {status}），重试 {self._max_retries} 次后仍失败"
                )

            if status >= 400:
                detail = _extract_provider_error(resp)
                suffix = f"：{detail}" if detail else ""
                if status in {401, 403}:
                    raise LLMError(
                        f"大模型接口鉴权失败（HTTP {status}），请检查 {self._env_prefix}_API_KEY 是否正确、"
                        f"是否有权访问模型 {self.model}{suffix}"
                    )
                if status == 404:
                    raise LLMError(
                        f"大模型接口地址或模型不存在（HTTP 404），请检查 "
                        f"{self._env_prefix}_BASE_URL、{self._env_prefix}_MODEL 是否正确{suffix}"
                    )
                if status == 400 and "temperature" in detail.lower():
                    raise LLMError(
                        f"大模型拒绝了 temperature 参数（HTTP 400），"
                        f"请将 {self._env_prefix}_TEMPERATURE 设为 none 后重试"
                        f"{suffix}"
                    )
                raise LLMError(f"大模型请求被拒绝（HTTP {status}）{suffix}")

            try:
                response_payload = resp.json()
                content = _extract_choice_content(response_payload)
                parsed = parse_llm_json(content)
                validated = validator(parsed)
            except (ValueError, TypeError) as exc:
                last_validation_error = redact(str(exc)) or "响应格式错误"
                if attempt < self._max_retries:
                    delay = self._delay(attempt)
                    logger.warning(
                        "大模型响应解析/字段校验失败（%s），%.1f 秒后重试（%s/%s）",
                        last_validation_error,
                        delay,
                        attempt + 1,
                        self._max_retries,
                    )
                    self._sleep(delay)
                    continue
                raise LLMError(
                    f"大模型返回内容无法通过解析或字段校验：{last_validation_error}"
                ) from None

            usage = response_payload.get("usage") if isinstance(response_payload, dict) else None
            if isinstance(usage, dict):
                prompt_tokens = usage.get("prompt_tokens", usage.get("input_tokens"))
                completion_tokens = usage.get("completion_tokens", usage.get("output_tokens"))
                if isinstance(prompt_tokens, int) or isinstance(completion_tokens, int):
                    logger.info(
                        "大模型调用成功（输入 tokens：%s，输出 tokens：%s）",
                        prompt_tokens if isinstance(prompt_tokens, int) else "-",
                        completion_tokens if isinstance(completion_tokens, int) else "-",
                    )
            return validated

        raise LLMError(  # pragma: no cover - 循环内必然 return 或 raise
            f"大模型调用失败：{last_validation_error or '重试次数已用尽'}"
        )


class FailoverLLMClient:
    """主接口失败时使用备用接口。切换成功后，本次进程内继续使用备用接口。"""

    def __init__(self, primary: LLMBackend, fallback: LLMBackend) -> None:
        self._primary = primary
        self._fallback = fallback
        self._using_fallback = False

    def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        validator: Callable[[dict[str, Any]], T],
    ) -> T:
        if self._using_fallback:
            return self._fallback.chat_json(system_prompt, user_prompt, validator)
        try:
            return self._primary.chat_json(system_prompt, user_prompt, validator)
        except LLMError as primary_error:
            primary_reason = redact(str(primary_error))
            logger.warning("主大模型调用失败，切换到备用接口：%s", primary_reason)
        try:
            result = self._fallback.chat_json(system_prompt, user_prompt, validator)
        except LLMError as fallback_error:
            raise LLMError(
                f"主备用大模型均调用失败。主接口：{primary_reason}。"
                f"备用接口：{redact(str(fallback_error))}"
            ) from None
        self._using_fallback = True
        logger.info("备用大模型调用成功，本次运行后续模型请求继续使用备用接口")
        return result


@contextmanager
def open_llm_client(
    config: Config, *, client_factory: Callable[..., LLMClient] = LLMClient
) -> Iterator[LLMBackend]:
    with ExitStack() as stack:
        endpoint = config.llm_fallback
        retries = LLM_FAILOVER_MAX_RETRIES if endpoint else LLM_MAX_RETRIES
        primary = stack.enter_context(
            client_factory(
                base_url=config.llm_base_url,
                api_key=config.llm_api_key,
                model=config.llm_model,
                temperature=config.llm_temperature,
                max_retries=retries,
            )
        )
        if endpoint is None:
            yield primary
            return
        fallback = stack.enter_context(
            client_factory(
                base_url=endpoint.base_url,
                api_key=endpoint.api_key,
                model=endpoint.model,
                temperature=endpoint.temperature,
                max_retries=retries,
                env_prefix="LLM_FALLBACK",
            )
        )
        yield FailoverLLMClient(primary, fallback)
