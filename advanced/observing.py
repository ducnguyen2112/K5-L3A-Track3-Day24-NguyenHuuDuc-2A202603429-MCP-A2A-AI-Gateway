"""AG-UI adapters; no changes to the submitted solver or gateway."""

from __future__ import annotations

import contextvars
import json
import uuid
from collections import defaultdict
from typing import Any

from student_agent.resilience import GatewayError, ResilientGateway, ToolOutcome, idempotency_key

CALL_ID: contextvars.ContextVar[str] = contextvars.ContextVar("call_id", default="")


class AttemptSource:
    """Observe actual transport attempts inside ResilientGateway, including retries."""

    def __init__(self, inner: Any, emit: Any):
        self.inner, self.emit = inner, emit
        self.attempts: dict[str, int] = defaultdict(int)

    async def list_tools(self) -> list[str]:
        return await self.inner.list_tools()

    async def call(self, tool_name: str, *, case_id: str, **args: str) -> dict[str, Any]:
        call_id = CALL_ID.get()
        self.attempts[call_id] += 1
        attempt = self.attempts[call_id]
        self.emit(
            "CUSTOM",
            name="mcp_attempt",
            value={
                "toolCallId": call_id,
                "tool": tool_name,
                "attempt": attempt,
                "status": "started",
            },
        )
        try:
            evidence = await self.inner.call(tool_name, case_id=case_id, **args)
        except Exception:
            self.emit(
                "CUSTOM",
                name="mcp_attempt",
                value={
                    "toolCallId": call_id,
                    "tool": tool_name,
                    "attempt": attempt,
                    "status": "failed",
                },
            )
            raise
        self.emit(
            "CUSTOM",
            name="mcp_attempt",
            value={
                "toolCallId": call_id,
                "tool": tool_name,
                "attempt": attempt,
                "status": "succeeded",
            },
        )
        return evidence


class ObservingGateway:
    def __init__(self, inner: ResilientGateway, emit: Any):
        self.inner, self.emit = inner, emit

    async def list_tools(self) -> list[str]:
        return await self.inner.list_tools()

    async def call(self, tool_name: str, *, case_id: str, **args: str) -> dict[str, Any]:
        call_id = "call_" + uuid.uuid4().hex
        token = CALL_ID.set(call_id)
        self.emit("TOOL_CALL_START", toolCallId=call_id, toolCallName=tool_name)
        self.emit(
            "TOOL_CALL_ARGS", toolCallId=call_id, delta=json.dumps({"case_id": case_id, **args})
        )
        try:
            evidence = await self.inner.call(tool_name, case_id=case_id, **args)
        except BaseException:
            self.emit("TOOL_CALL_END", toolCallId=call_id)
            self.emit(
                "TOOL_CALL_RESULT",
                toolCallId=call_id,
                messageId=uuid.uuid4().hex,
                role="tool",
                content=json.dumps({"error": "EVIDENCE_UNAVAILABLE"}),
            )
            raise
        else:
            self.emit("TOOL_CALL_END", toolCallId=call_id)
            self.emit(
                "TOOL_CALL_RESULT",
                toolCallId=call_id,
                messageId=uuid.uuid4().hex,
                role="tool",
                content=json.dumps(
                    {
                        "evidence_ref": evidence["evidence_ref"],
                        "domain": evidence["domain"],
                        "found": evidence["data"].get("found", True)
                        if isinstance(evidence["data"], dict)
                        else True,
                    }
                ),
            )
            return evidence
        finally:
            CALL_ID.reset(token)

    async def try_call(self, tool_name: str, *, case_id: str, **args: str) -> ToolOutcome:
        key = idempotency_key(case_id, tool_name, args)
        try:
            evidence = await self.call(tool_name, case_id=case_id, **args)
        except GatewayError as exc:
            return ToolOutcome(False, None, exc.kind, "Evidence unavailable", key)
        return ToolOutcome(True, evidence, None, None, key)


class ObservingTrace:
    def __init__(self, inner: Any, emit: Any):
        self.inner, self._send = inner, emit
        self.contracts = inner.contracts
        self.steps: dict[str, str] = {}
        self.serial = 0

    def emit(self, **kwargs: Any) -> dict[str, Any]:
        event = self.inner.emit(**kwargs)
        actor, kind = event["actor"], event["event_type"]
        if kind == "task_assigned":
            self.serial += 1
            target = event["target"]
            name = f"{self.serial:02d} / {target} / {event.get('decision_code', 'task')}"
            self.steps[target] = name
            self.emit_event("STEP_STARTED", stepName=name)
        if kind == "handoff" and actor in self.steps:
            self.emit_event("STEP_FINISHED", stepName=self.steps.pop(actor))
        if kind == "verification_completed" and "verifier" in self.steps:
            self.emit_event("STEP_FINISHED", stepName=self.steps.pop("verifier"))
        visible = {
            k: event[k]
            for k in (
                "event_id",
                "case_id",
                "actor",
                "event_type",
                "decision_code",
                "occurred_at",
                "tool_name",
                "evidence_refs",
            )
            if k in event
        }
        self.emit_event(
            "STATE_DELTA", delta=[{"op": "add", "path": "/timeline/-", "value": visible}]
        )
        return event

    def emit_event(self, kind: str, **kwargs: Any) -> None:
        # Kept separate because solve_case expects an emit(**event) method.
        self._send(kind, **kwargs)

    def close_steps(self) -> None:
        for name in self.steps.values():
            self._send("STEP_FINISHED", stepName=name)
        self.steps.clear()
