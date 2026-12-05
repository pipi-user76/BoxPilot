"""文件职责：OpenAI 兼容的最小 LLM 网关。

只依赖标准库，便于在沙箱、测试和离线环境复用：
- `chat` 统一超时、重试、错误码与 token 用量；
- `chat_json` 强制 JSON 输出并解析，失败抛 `LLM_BAD_JSON`；
- `embed` 供向量检索使用。

未配置 API Key 时 `available()` 返回 False，调用方应降级而不是崩溃。
"""

from __future__ import annotations

import http.client
import json
import logging
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Iterator, Callable

import httpx

from backend.config import settings

logger = logging.getLogger("boxpilot.llm")

# 传输层可注入，测试不需要真实网络；签名：(path, payload, timeout) -> dict。
Transport = Callable[[str, dict[str, Any], float], dict[str, Any]]


class LLMError(RuntimeError):
    """LLM 调用失败；code 用于前端和日志归类。"""

    def __init__(self, code: str, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    raw_arguments: str = ""
    parse_error: str | None = None


@dataclass
class ChatResult:
    text: str
    model: str = ""
    usage: dict[str, int] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str = ""



def _extract_error_text(raw: str) -> str:
    """从错误响应文本中提取简短的 JSON error.message 或摘要。"""
    text = (raw or "").strip()
    if not text:
        return ""
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict):
                msg = str(err.get("message") or err.get("code") or "").strip()
                if msg:
                    return msg[:220]
            msg = str(parsed.get("message") or "").strip()
            if msg:
                return msg[:220]
    except json.JSONDecodeError:
        pass
    return " ".join(text.split())[:220]


def _extract_http_error_detail(exc: urllib.error.HTTPError) -> str:
    """提取模型接口 HTTP 错误响应中的简短原因，方便定位模型名或鉴权问题。"""
    try:
        raw = exc.read().decode("utf-8", errors="ignore").strip()
    except Exception:  # noqa: BLE001
        return ""
    return _extract_error_text(raw)


def _is_truncated_finish(finish_reason: str) -> bool:
    """统一识别各 OpenAI 兼容网关返回的长度截断信号。"""
    return (finish_reason or "").strip().lower() in {"length", "max_tokens", "max_output_tokens"}


def _stitch_continuation(existing: str, continuation: str) -> str:
    """将续写片段无缝拼接到已有正文末尾，自动剥离模型重复输出的尾/首重叠片段。"""
    left = (existing or "").rstrip()
    right = (continuation or "").lstrip("\r\n")
    if not left:
        return right
    if not right:
        return left
    # 探测 6~120 字符的尾首重叠，防止续写时出现“复读”半句话
    max_overlap = min(120, len(left), len(right))
    overlap = 0
    for size in range(max_overlap, 5, -1):
        if left[-size:] == right[:size]:
            overlap = size
            break
    if overlap > 0:
        right = right[overlap:]
        if not right:
            return left
    # 若续写以 Markdown 标题、列表项、表格行或代码围栏开头，补一个换行防止粘连
    if right.startswith(("#", "- ", "* ", "|", "```")) and not left.endswith("\n"):
        return f"{left}\n{right}"
    return f"{left}{right}"


def _loads_json_object(text: str) -> dict[str, Any] | None:
    """尽量从模型输出里取出一个 JSON 对象：容忍代码围栏与前后说明文字。"""
    raw = (text or "").strip()
    if not raw:
        return None
    candidates = [raw]
    if raw.startswith("```"):
        body = raw.strip("`")
        if body.lower().startswith("json"):
            body = body[4:]
        candidates.append(body.strip())
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end > start:
        candidates.append(raw[start : end + 1])
    for candidate in candidates:
        try:
            value = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    return None


class LLMClient:
    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        embedding_model: str | None = None,
        timeout: float | None = None,
        max_retries: int | None = None,
        transport: Transport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.base_url = (base_url or settings.LLM_BASE_URL).rstrip("/")
        self.api_key = settings.LLM_API_KEY if api_key is None else api_key
        self.model = model or settings.LLM_MODEL
        self.embedding_model = embedding_model or settings.LLM_EMBEDDING_MODEL
        self.timeout = float(timeout or settings.LLM_TIMEOUT_SECONDS)
        self.max_retries = settings.LLM_MAX_RETRIES if max_retries is None else max_retries
        self._transport = transport
        self._sleep = sleep
        self._http_lock = threading.Lock()
        self._http_client: httpx.Client | None = None
        self._http_trust_env: bool | None = None
        self._fallback_clients: dict[str, LLMClient] = {}

    def _get_fallback_client(self, fallback_model: str) -> LLMClient:
        """按模型名复用备用客户端并共享同一底层 HTTP Keep-Alive 连接池，避免每次回退新建连接泄露句柄。"""
        with self._http_lock:
            cached = self._fallback_clients.get(fallback_model)
            if cached is None:
                cached = LLMClient(
                    base_url=self.base_url,
                    api_key=self.api_key,
                    model=fallback_model,
                    embedding_model=self.embedding_model,
                    timeout=self.timeout,
                    max_retries=self.max_retries,
                    sleep=self._sleep,
                )
                self._fallback_clients[fallback_model] = cached
        # 共享主客户端的 httpx 连接池
        cached._http_client = self._get_http_client()
        cached._http_trust_env = self._http_trust_env
        return cached

    def _get_http_client(self) -> httpx.Client:
        """懒加载复用的长连接池客户端（HTTP Keep-Alive），显著减少重复 TLS 握手与连接抖动。"""
        trust_env = bool(getattr(settings, "LLM_TRUST_ENV_PROXY", True))
        with self._http_lock:
            if self._http_client is not None and self._http_trust_env == trust_env and not self._http_client.is_closed:
                return self._http_client
            if self._http_client is not None:
                try:
                    self._http_client.close()
                except Exception:  # noqa: BLE001
                    pass
            self._http_client = httpx.Client(
                trust_env=trust_env,
                limits=httpx.Limits(max_connections=16, max_keepalive_connections=8, keepalive_expiry=60.0),
                follow_redirects=True,
            )
            self._http_trust_env = trust_env
            return self._http_client

    def available(self) -> bool:
        return bool(self.api_key)

    # ---------- 对话 ----------

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        json_mode: bool = False,
        timeout: float | None = None,
        retries: int | None = None,
    ) -> ChatResult:
        if not self.api_key:
            raise LLMError("LLM_NOT_CONFIGURED", "未配置 LLM_API_KEY")
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": settings.LLM_MAX_OUTPUT_TOKENS if max_tokens is None else max_tokens,
        }
        effective_temperature = settings.LLM_TEMPERATURE if temperature is None else temperature
        # 推理类模型（如 kimi-k3）不接受 temperature，未配置时不要发送该字段。
        if effective_temperature is not None:
            payload["temperature"] = effective_temperature
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        try:
            body = self._post("/chat/completions", payload, timeout=timeout, retries=retries)
        except Exception as exc:
            code = exc.code if isinstance(exc, LLMError) else "LLM_UNAVAILABLE"
            fallback = (settings.LLM_FALLBACK_MODEL or "").strip()
            if (
                self._transport is None
                and fallback
                and fallback != self.model
                and code in {"LLM_UNAVAILABLE", "LLM_HTTP_ERROR"}
            ):
                logger.warning("llm_fallback model=%s from=%s reason=%s", fallback, self.model, code)
                return self._get_fallback_client(fallback).chat(
                    messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    json_mode=json_mode,
                    timeout=timeout,
                    retries=retries,
                )
            if isinstance(exc, LLMError):
                raise
            raise LLMError(code, str(exc) or "模型服务不可用") from exc
        try:
            choice = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("LLM_BAD_RESPONSE", "模型返回结构不完整") from exc
        if not str(choice or "").strip():
            fallback = (settings.LLM_FALLBACK_MODEL or "").strip()
            if self._transport is None and fallback and fallback != self.model:
                logger.warning("llm_fallback model=%s from=%s reason=empty", fallback, self.model)
                return self._get_fallback_client(fallback).chat(
                    messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    json_mode=json_mode,
                    timeout=timeout,
                    retries=retries,
                )
        usage = body.get("usage") or {}
        finish_reason = str((body.get("choices") or [{}])[0].get("finish_reason") or "")
        result = ChatResult(
            text=str(choice).strip(),
            model=str(body.get("model") or self.model),
            usage={key: int(value) for key, value in usage.items() if isinstance(value, int)},
            raw=body,
            finish_reason=finish_reason,
        )
        logger.info(
            "llm_chat",
            extra={
                "model": result.model,
                "prompt_tokens": result.usage.get("prompt_tokens", 0),
                "completion_tokens": result.usage.get("completion_tokens", 0),
                "finish_reason": finish_reason,
            },
        )
        return result

    def chat_complete(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout: float | None = None,
        retries: int | None = None,
        max_continuations: int = 2,
        continuation_tokens: int = 1500,
    ) -> ChatResult:
        """带截断自愈的对话调用：识别 length/max_tokens 截断信号，自动无缝去重续写收尾。"""
        result = self.chat(
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=timeout,
            retries=retries,
        )
        combined = result.text
        total_usage = dict(result.usage)
        finish_reason = result.finish_reason

        for _ in range(max(0, max_continuations)):
            if not _is_truncated_finish(finish_reason) or not combined:
                break
            tail_hint = combined[-180:].strip()
            cont_messages = [
                *messages,
                {"role": "assistant", "content": combined},
                {
                    "role": "user",
                    "content": (
                        "你的上一条输出因长度限制中断了。请严格紧接中断末尾（"
                        f"……{tail_hint[-40:]}）无缝续写剩余内容并完整收尾，绝对不要重复已输出的部分。"
                    ),
                },
            ]
            try:
                cont = self.chat(
                    cont_messages,
                    temperature=temperature,
                    max_tokens=continuation_tokens,
                    timeout=timeout,
                    retries=0,
                )
            except Exception as exc:  # noqa: BLE001 - 续写失败保留已有内容
                logger.warning("llm_continuation_failed: %s", exc)
                break
            if not cont.text:
                break
            combined = _stitch_continuation(combined, cont.text)
            for key, value in cont.usage.items():
                if isinstance(value, int):
                    total_usage[key] = total_usage.get(key, 0) + value
            finish_reason = cont.finish_reason

        return ChatResult(
            text=combined,
            model=result.model,
            usage=total_usage,
            raw=result.raw,
            finish_reason=finish_reason,
        )

    def chat_json(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        result = self.chat(messages, temperature=temperature, max_tokens=max_tokens, json_mode=True)
        parsed = _loads_json_object(result.text)
        if parsed is None:
            raise LLMError("LLM_BAD_JSON", "模型没有返回合法 JSON")
        return parsed

    def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        timeout: float | None = None,
        retries: int | None = None,
    ) -> ChatResult:
        """支持 OpenAI 协议原生 Function Calling（tools / tool_calls / cached_tokens 统计）。"""
        if not self.api_key:
            raise LLMError("LLM_NOT_CONFIGURED", "未配置 LLM_API_KEY")
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": settings.LLM_MAX_OUTPUT_TOKENS if max_tokens is None else max_tokens,
        }
        effective_temperature = settings.LLM_TEMPERATURE if temperature is None else temperature
        if effective_temperature is not None:
            payload["temperature"] = effective_temperature
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice if tool_choice is not None else "auto"
        try:
            body = self._post("/chat/completions", payload, timeout=timeout, retries=retries)
        except Exception as exc:
            code = exc.code if isinstance(exc, LLMError) else "LLM_UNAVAILABLE"
            fallback = (settings.LLM_FALLBACK_MODEL or "").strip()
            if (
                self._transport is None
                and fallback
                and fallback != self.model
                and code in {"LLM_UNAVAILABLE", "LLM_HTTP_ERROR"}
            ):
                logger.warning("llm_tools_fallback model=%s from=%s reason=%s", fallback, self.model, code)
                return self._get_fallback_client(fallback).chat_with_tools(
                    messages,
                    tools=tools,
                    tool_choice=tool_choice,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    timeout=timeout,
                    retries=retries,
                )
            if isinstance(exc, LLMError):
                raise
            raise LLMError(code, str(exc) or "模型服务不可用") from exc
        try:
            choice_obj = body["choices"][0]
            message = choice_obj["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("LLM_BAD_RESPONSE", "模型返回结构不完整") from exc

        content = str(message.get("content") or "").strip()
        finish_reason = str(choice_obj.get("finish_reason") or "").strip().lower()
        raw_calls = message.get("tool_calls") or []
        parsed_calls: list[ToolCall] = []
        for idx, item in enumerate(raw_calls):
            if not isinstance(item, dict):
                continue
            fn = item.get("function") or {}
            name = str(fn.get("name") or "").strip()
            if not name:
                continue
            call_id = str(item.get("id") or f"call_{idx + 1}")
            raw_args = fn.get("arguments")
            parse_error: str | None = None
            if isinstance(raw_args, dict):
                args_dict = raw_args
                raw_args_str = json.dumps(raw_args, ensure_ascii=False)
            else:
                raw_args_str = str(raw_args or "{}")
                loaded = _loads_json_object(raw_args_str)
                if isinstance(loaded, dict):
                    args_dict = loaded
                else:
                    args_dict = {}
                    parse_error = (
                        "工具调用参数因模型输出长度上限被截断，JSON 不完整。"
                        if finish_reason == "length"
                        else "工具调用参数不是合法 JSON（可能过长被截断）。"
                    )
            parsed_calls.append(
                ToolCall(
                    id=call_id,
                    name=name,
                    arguments=args_dict,
                    raw_arguments=raw_args_str,
                    parse_error=parse_error,
                )
            )

        raw_usage = body.get("usage") or {}
        usage: dict[str, int] = {
            key: int(value) for key, value in raw_usage.items() if isinstance(value, int)
        }
        # 提取 OpenAI / Gemini 兼容格式的 prompt_tokens_details.cached_tokens
        prompt_details = raw_usage.get("prompt_tokens_details")
        if isinstance(prompt_details, dict) and isinstance(prompt_details.get("cached_tokens"), int):
            usage["cached_tokens"] = int(prompt_details["cached_tokens"])

        # 主模型既没返回正文也没返回工具调用（常见于推理模型思考链耗尽 max_tokens 或聚合网关空包），自动回退备用模型
        if not content and not parsed_calls:
            fallback = (settings.LLM_FALLBACK_MODEL or "").strip()
            if self._transport is None and fallback and fallback != self.model:
                logger.warning(
                    "llm_tools_fallback model=%s from=%s reason=empty finish_reason=%s",
                    fallback,
                    self.model,
                    finish_reason or "unknown",
                )
                return self._get_fallback_client(fallback).chat_with_tools(
                    messages,
                    tools=tools,
                    tool_choice=tool_choice,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    timeout=timeout,
                    retries=retries,
                )

        result = ChatResult(
            text=content,
            model=str(body.get("model") or self.model),
            usage=usage,
            raw=body,
            tool_calls=parsed_calls,
            finish_reason=str(choice_obj.get("finish_reason") or ""),
        )
        logger.info(
            "llm_chat_with_tools",
            extra={
                "model": result.model,
                "prompt_tokens": result.usage.get("prompt_tokens", 0),
                "completion_tokens": result.usage.get("completion_tokens", 0),
                "cached_tokens": result.usage.get("cached_tokens", 0),
                "tool_calls": len(parsed_calls),
            },
        )
        return result

    # ---------- 向量 ----------

    def embed(
        self, texts: list[str], *, timeout: float | None = None, retries: int | None = None
    ) -> list[list[float]]:
        if not self.api_key:
            raise LLMError("LLM_NOT_CONFIGURED", "未配置 LLM_API_KEY")
        if not texts:
            return []
        body = self._post(
            "/embeddings",
            {"model": self.embedding_model, "input": texts},
            timeout=timeout,
            retries=retries,
        )
        try:
            rows = sorted(body["data"], key=lambda item: item.get("index", 0))
            return [[float(value) for value in row["embedding"]] for row in rows]
        except (KeyError, TypeError, ValueError) as exc:
            raise LLMError("LLM_BAD_RESPONSE", "嵌入接口返回结构不完整") from exc

    def chat_stream(
        self, messages: list[dict[str, str]], *, max_tokens: int = 4000
    ) -> Iterator[str]:
        for event in self.chat_stream_events(messages, max_tokens=max_tokens):
            if event["type"] == "content":
                yield event["text"]

    def chat_stream_events(
        self, messages: list[dict[str, str]], *, max_tokens: int = 4000
    ) -> Iterator[dict[str, str]]:
        if not self.api_key:
            raise LLMError("LLM_NOT_CONFIGURED", "未配置 LLM_API_KEY")
        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "stream": True,
        }
        if settings.LLM_TEMPERATURE is not None:
            payload["temperature"] = settings.LLM_TEMPERATURE
        yielded_any = False
        try:
            client = self._get_http_client()
            with client.stream(
                "POST",
                f"{self.base_url}/chat/completions",
                json=payload,
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                timeout=self.timeout,
            ) as response:
                if response.status_code >= 400:
                    detail = _extract_error_text(response.read().decode("utf-8", errors="ignore"))
                    code = "LLM_RATE_LIMITED" if response.status_code == 429 else "LLM_HTTP_ERROR"
                    fallback = (settings.LLM_FALLBACK_MODEL or "").strip()
                    if not yielded_any and fallback and fallback != self.model and code == "LLM_HTTP_ERROR":
                        logger.warning("llm_stream_fallback model=%s from=%s status=%s", fallback, self.model, response.status_code)
                        yield from self._get_fallback_client(fallback).chat_stream_events(
                            messages, max_tokens=max_tokens
                        )
                        return
                    suffix = f"（{detail}）" if detail else ""
                    raise LLMError(code, f"模型服务返回 {response.status_code}{suffix}", status=response.status_code)
                for raw_line in response.iter_lines():
                    line = (raw_line or "").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    piece = choices[0].get("delta") or {}
                    if piece.get("reasoning_content"):
                        yielded_any = True
                        yield {"type": "reasoning", "text": piece["reasoning_content"]}
                    if piece.get("content"):
                        yielded_any = True
                        yield {"type": "content", "text": piece["content"]}
        except LLMError:
            raise
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise LLMError("LLM_TIMEOUT", "模型调用超时") from exc
        except (httpx.HTTPError, urllib.error.URLError, http.client.RemoteDisconnected, ConnectionError, OSError) as exc:
            reason = str(exc)
            if "UNEXPECTED_EOF" in reason or "SSL" in reason.upper():
                raise LLMError(
                    "LLM_UNAVAILABLE",
                    f"无法连接模型服务（TLS 握手被中断：{reason}；若开启了系统代理，可在 .env 设置 LLM_TRUST_ENV_PROXY=false 或将模型域名加入直连规则）",
                ) from exc
            raise LLMError("LLM_UNAVAILABLE", f"模型连接被中断：{reason}") from exc

    # ---------- 传输与重试 ----------

    def _post(
        self, path: str, payload: dict[str, Any], *, timeout: float | None = None,
        retries: int | None = None,
    ) -> dict[str, Any]:
        delay = 1.0
        last_error: LLMError | None = None
        total = self.max_retries if retries is None else retries
        for attempt in range(total + 1):
            try:
                return self._request(path, payload, timeout=timeout)
            except LLMError as exc:
                last_error = exc
                retryable = exc.code in {"LLM_TIMEOUT", "LLM_RATE_LIMITED", "LLM_UNAVAILABLE"} or (
                    exc.status is not None and exc.status >= 500
                )
                if not retryable or attempt >= total:
                    raise
                logger.warning("llm_retry", extra={"path": path, "attempt": attempt + 1, "code": exc.code})
                self._sleep(delay)
                delay *= 2
        raise last_error or LLMError("LLM_FAILED", "模型调用失败")

    def _request(
        self, path: str, payload: dict[str, Any], *, timeout: float | None = None
    ) -> dict[str, Any]:
        effective = self.timeout if timeout is None else timeout
        if self._transport is not None:
            try:
                return self._transport(path, payload, effective)
            except TimeoutError as exc:
                raise LLMError("LLM_TIMEOUT", "模型调用超时") from exc
        try:
            client = self._get_http_client()
            response = client.post(
                f"{self.base_url}{path}",
                json=payload,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.api_key}",
                },
                timeout=effective,
            )
            if response.status_code >= 400:
                code = "LLM_RATE_LIMITED" if response.status_code == 429 else "LLM_HTTP_ERROR"
                detail = _extract_error_text(response.text)
                suffix = f"（{detail}）" if detail else ""
                raise LLMError(code, f"模型服务返回 {response.status_code}{suffix}", status=response.status_code)
            return response.json()
        except LLMError:
            raise
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise LLMError("LLM_TIMEOUT", "模型调用超时，请稍后重试或检查模型服务响应速度") from exc
        except (httpx.HTTPError, urllib.error.URLError, OSError) as exc:
            reason = str(exc)
            if "UNEXPECTED_EOF" in reason or "SSL" in reason.upper():
                raise LLMError(
                    "LLM_UNAVAILABLE",
                    f"无法连接模型服务（TLS 握手被中断：{reason}；若开启了系统代理，可在 .env 设置 LLM_TRUST_ENV_PROXY=false 或将模型域名加入直连规则）",
                ) from exc
            raise LLMError("LLM_UNAVAILABLE", f"无法连接模型服务：{reason}") from exc
        except (json.JSONDecodeError, ValueError) as exc:
            raise LLMError("LLM_BAD_RESPONSE", "模型服务返回的不是 JSON") from exc


llm_client = LLMClient()
