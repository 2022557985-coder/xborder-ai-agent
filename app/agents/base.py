"""Agent 基类：统一输入输出、工具调用记录、异常兜底、执行日志。

约定
- 每个 Agent 只做一件事，输入是一个 task dict，输出 AgentResult。
- 数据全部来自工具（工具背后是业务服务/数据适配层），Agent 自身不写 SQL。
- 大模型只负责「组织语言与建议」，不负责算数；算数必须由确定性工具完成。
- 任何异常都被捕获并写入 agent_runs，返回 status=failed，不向上冒泡中断整个流程。
"""

from __future__ import annotations

import json
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.agents.llm import get_llm
from app.agents.tools import registry
from app.db.models import AgentRun
from app.db.session import session_scope
from app.security.context import current_context, system_context, use_context
from config.settings import get_settings

# P1-04：工具调用记录必须"每次 run 一份"，不能挂在长生命周期单例上。
# 原来 self._calls 只在 __init__ 初始化，run() 从不重置，实测连跑三次得到
# 3 / 6 / 9 条（累积），且同步路由跑在线程池里，并发会往同一个 list append。
# 改用 ContextVar：每次 run() 放一个全新 list，run 结束即丢弃，
# 天然做到串行不累积、并发不串台（每个线程/协程有自己的 context）。
_ACTIVE_CALLS: ContextVar[list["ToolCallRecord"] | None] = ContextVar(
    "agent_tool_calls", default=None
)

# 一次提问只做一次 LLM 改写：专业 Agent 在总控编排下用确定性摘要，
# 由总控统一把结论压成一句话。之前每个 Agent 各调一次（30s），总控再调一次（30s），
# 同一件事改写两遍，用户要等 60~90 秒。ContextVar 保证并发请求互不串台。
_MASTER_COMPOSES: ContextVar[bool] = ContextVar("master_composes", default=False)


def master_composes(flag: bool):
    return _MASTER_COMPOSES.set(flag)


def reset_master_composes(token) -> None:
    _MASTER_COMPOSES.reset(token)


@dataclass
class ToolCallRecord:
    tool: str
    args: dict
    ok: bool = True
    error: str = ""
    duration_ms: int = 0
    result_preview: str = ""

    def to_dict(self) -> dict:
        return {"tool": self.tool, "args": self.args, "ok": self.ok, "error": self.error,
                "duration_ms": self.duration_ms, "result_preview": self.result_preview}


@dataclass
class AgentResult:
    agent: str
    status: str                     # success / failed / degraded
    summary: str = ""
    data: Any = None
    evidence: list[str] = field(default_factory=list)
    recommendations: list[str] = field(default_factory=list)
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    llm_used: bool = False
    error: str = ""
    duration_ms: int = 0
    run_no: str = ""
    # 本轮用到的可调参数（阈值/窗口等）。总控据此把它们登记进会话，
    # 下一轮「下调到 1.2 呢」才能绑定到对应参数上重算，而不是重跑一遍原参数。
    adjustable: dict[str, Any] = field(default_factory=dict)
    # 「点名式」结论：这个域被问「哪个/谁/最…」时的答案句（延迟率最高的承运商、
    # 花费最高的活动）。summary 是整段摘要，直答要的是那一句；
    # 让 Agent 自己声明，省得总控在成稿层拿「数字最多的分句」去猜。
    headline: str = ""

    def to_dict(self) -> dict:
        return {
            "agent": self.agent, "status": self.status, "summary": self.summary, "data": self.data,
            "evidence": self.evidence, "recommendations": self.recommendations,
            "tool_calls": [t.to_dict() for t in self.tool_calls],
            "llm_used": self.llm_used, "error": self.error,
            "duration_ms": self.duration_ms, "run_no": self.run_no,
            "adjustable": self.adjustable, "headline": self.headline,
        }


class BaseAgent:
    name: str = "base"
    display_name: str = "基础 Agent"
    description: str = ""
    tools: list[str] = []
    system_prompt: str = "你是跨境电商运营专家。只能基于给定事实回答，不要编造数据。"

    def __init__(self):
        self.llm = get_llm()

    # ---------------- 工具 ----------------
    def _sink(self) -> list[ToolCallRecord]:
        """取当前 run 的调用记录容器。

        正常情况下由 run() 提前放入；若有人直接调 call_tool（脚本/测试），
        就地创建一个，避免抛异常。
        """
        sink = _ACTIVE_CALLS.get()
        if sink is None:
            sink = []
            _ACTIVE_CALLS.set(sink)
        return sink

    def call_tool(self, name: str, **kwargs) -> Any:
        t0 = time.time()
        try:
            result = registry.call(name, **kwargs)
            preview = json.dumps(result, ensure_ascii=False, default=str)[:300]
            self._sink().append(ToolCallRecord(name, kwargs, True, "", int((time.time() - t0) * 1000), preview))
            return result
        except Exception as exc:
            self._sink().append(ToolCallRecord(name, kwargs, False, f"{type(exc).__name__}: {exc}",
                                               int((time.time() - t0) * 1000)))
            raise

    def safe_call(self, name: str, default: Any = None, **kwargs) -> Any:
        try:
            return self.call_tool(name, **kwargs)
        except Exception:
            return default

    # ---------------- 执行 ----------------
    def execute(self, task: dict) -> dict:
        raise NotImplementedError

    def run(self, task: dict | None = None) -> AgentResult:
        task = task or {}
        run_no = f"{self.name.upper()}-{uuid.uuid4().hex[:8]}"
        t0 = time.time()
        result = AgentResult(agent=self.name, status="success", run_no=run_no)
        # 每次 run 一份独立记录，结束后丢弃——修掉跨运行累积与并发串台
        sink: list[ToolCallRecord] = []
        token = _ACTIVE_CALLS.set(sink)
        # C0.3：Agent 执行必须带调用者上下文。
        # - 已有上下文（C1 认证依赖或显式脚本注入）：沿用，不提权；
        # - 本地开发/MOCK 且无上下文：显式签发内部系统身份，保证原有流程可用；
        # - 生产环境无上下文：不自动放行，工具会默认拒绝。
        existing = current_context()
        ctx_cm = None
        if not existing.authenticated and not get_settings().is_production:
            ctx_cm = use_context(system_context(source="agent-dev", request_id=run_no))
            ctx_cm.__enter__()
        try:
            try:
                payload = self.execute(task) or {}
                result.summary = payload.get("summary", "")
                result.data = payload.get("data")
                result.evidence = payload.get("evidence", [])
                result.recommendations = payload.get("recommendations", [])
                result.llm_used = bool(payload.get("llm_used", False))
                result.adjustable = payload.get("adjustable") or {}
                result.headline = str(payload.get("headline") or "")
                if payload.get("status"):
                    result.status = payload["status"]
            except Exception as exc:
                result.status = "failed"
                result.error = f"{type(exc).__name__}: {exc}"
                result.summary = f"{self.display_name}执行失败：{result.error}"
            result.duration_ms = int((time.time() - t0) * 1000)
            result.tool_calls = list(sink)
        finally:
            if ctx_cm is not None:
                ctx_cm.__exit__(None, None, None)
            _ACTIVE_CALLS.reset(token)
        self._log(result, task)
        return result

    def _log(self, result: AgentResult, task: dict) -> None:
        try:
            with session_scope() as s:
                s.add(AgentRun(
                    run_no=result.run_no, agent_name=self.name, task_no=task.get("task_no"),
                    status=result.status,
                    input_json=json.dumps(task, ensure_ascii=False, default=str)[:4000],
                    output_json=json.dumps({"summary": result.summary, "evidence": result.evidence,
                                            "recommendations": result.recommendations},
                                           ensure_ascii=False, default=str)[:8000],
                    error=result.error[:2000], duration_ms=result.duration_ms,
                    created_at=datetime.now(),
                ))
        except Exception:
            pass  # 日志失败不影响业务返回

    @property
    def composed_by_master(self) -> bool:
        """本轮是否由总控编排。

        总控编排下 Agent 只负责出事实与确定性摘要，不做「生成型」调用
        （文案、客服草稿等）。那些调用走的是另一个模型请求、耗时 60 秒，
        而用户问的往往是检查/诊断，生成结果根本用不上。
        单独跑 Agent（脚本、API 直调、测试）时仍需生成能力，故以本标记区分。
        """
        return bool(_MASTER_COMPOSES.get())

    # ---------------- 文案 ----------------
    def narrate(self, facts: dict, fallback: str) -> tuple[str, bool]:
        """让大模型把事实组织成中文结论；不可用时用确定性模板，绝不编造。

        总控编排下（_MASTER_COMPOSES=True）直接用确定性摘要：总控随后会对
        直答做一次 grounded 改写，Agent 再改写一遍纯属重复，白等 30 秒。
        单独跑某个 Agent（脚本/测试）时没有总控，仍按原逻辑改写。
        """
        if _MASTER_COMPOSES.get() or not self.llm.available:
            return fallback, False
        prompt = (
            "以下是系统用确定性代码算出的真实数据（JSON）。请用中文写一段 120-200 字的业务结论，"
            "必须引用其中的关键数字，不要编造任何未给出的事实，不要给出空泛建议。\n\n"
            + json.dumps(facts, ensure_ascii=False, default=str)[:6000]
        )
        text = self.llm.summarize(self.system_prompt, prompt, timeout=30)
        return (text, True) if text else (fallback, False)
