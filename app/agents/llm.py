"""大模型网关。

- 走 OpenAI 兼容协议，因此 Qwen(DashScope) / DeepSeek / OpenAI / 自建中转站都能用，改配置即可。
- 默认供应商是 qwen：优先 DashScope 官方通道，没有官方 Key 时回退到 virtaicloud 中转。
- 没有 API Key 时不报错也不编内容：available=False，调用方必须走确定性降级路径。
- 每次调用都记录 token 用量与耗时，写入 agent_runs（由 Agent 基类负责）。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from config.settings import get_settings


@dataclass
class LLMResponse:
    content: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    duration_ms: int = 0
    model: str = ""
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error


class LLMGateway:
    def __init__(self):
        self.settings = get_settings()
        self._client = None

    @property
    def available(self) -> bool:
        return self.settings.llm_enabled

    @property
    def channel(self) -> str:
        return self.settings.llm_endpoint["channel"]

    @property
    def client(self):
        if self._client is None:
            from openai import OpenAI

            self._client = OpenAI(
                api_key=self.settings.llm_api_key,
                base_url=self.settings.llm_base_url,
                timeout=self.settings.llm_timeout,
                # 不重试：中转站超时就说明这条路是堵的，重试一次等于让用户多等一倍时间。
                # 各 Agent 都有确定性兜底文案，宁可降级也不要卡住。
                max_retries=0,
            )
        return self._client

    def chat(self, messages: list[dict], temperature: float | None = None, max_tokens: int = 1200,
             tools: list[dict] | None = None, tool_choice: str | None = None,
             timeout: float | None = None) -> LLMResponse:
        if not self.available:
            return LLMResponse(
                error="未配置大模型 API Key（qwen 需 DASHSCOPE_API_KEY 或 VIRTAICLOUD_API_KEY，"
                      "也可用 XBORDER_LLM_API_KEY 直接指定）"
            )
        t0 = time.time()
        try:
            kwargs: dict[str, Any] = dict(
                model=self.settings.llm_model, messages=messages,
                temperature=self.settings.llm_temperature if temperature is None else temperature,
                max_tokens=max_tokens,
            )
            if timeout:
                # 单次覆盖：短句压缩这类调用不该陪同一个慢请求干等两分钟
                kwargs["timeout"] = timeout
            if tools:
                kwargs["tools"] = tools
                kwargs["tool_choice"] = tool_choice or "auto"
            resp = self.client.chat.completions.create(**kwargs)
            msg = resp.choices[0].message
            calls = []
            if getattr(msg, "tool_calls", None):
                import json

                for tc in msg.tool_calls:
                    try:
                        args = json.loads(tc.function.arguments or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    calls.append({"id": tc.id, "name": tc.function.name, "arguments": args})
            usage = getattr(resp, "usage", None)
            return LLMResponse(
                content=(msg.content or "").strip(), tool_calls=calls,
                prompt_tokens=getattr(usage, "prompt_tokens", 0) or 0,
                completion_tokens=getattr(usage, "completion_tokens", 0) or 0,
                duration_ms=int((time.time() - t0) * 1000),
                model=self.settings.llm_model,
            )
        except Exception as exc:  # 网络/额度/模型名错误都不应让整个 Agent 崩掉
            return LLMResponse(error=f"{type(exc).__name__}: {exc}",
                               duration_ms=int((time.time() - t0) * 1000),
                               model=self.settings.llm_model)

    def summarize(self, system: str, user: str, max_tokens: int = 900,
                  timeout: float | None = None) -> str:
        r = self.chat([{"role": "system", "content": system}, {"role": "user", "content": user}],
                      max_tokens=max_tokens, timeout=timeout)
        return r.content if r.ok and r.content else ""


_gateway: LLMGateway | None = None


def get_llm() -> LLMGateway:
    global _gateway
    if _gateway is None:
        _gateway = LLMGateway()
    return _gateway
