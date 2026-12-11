"""SSE run engine: observe the existing solver and answer from server-side output."""

from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import re
import unicodedata
import uuid
from collections import OrderedDict
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from ag_ui.core import Event, RunAgentInput
from pydantic import TypeAdapter

from student_agent.config import Settings
from student_agent.contracts import Contracts
from student_agent.mcp_gateway import connect_gateway
from student_agent.resilience import GatewayError, ResilientGateway
from student_agent.trace import TraceWriter
from student_agent.workflow import solve_case

from .case_review import case_id, safe_file
from .observing import AttemptSource, ObservingGateway, ObservingTrace

EVENT = TypeAdapter(Event)
IDENTIFIER = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def answer(question: str, output: dict[str, Any]) -> str:
    q = "".join(
        c for c in unicodedata.normalize("NFD", question.lower()) if unicodedata.category(c) != "Mn"
    ).replace("đ", "d")
    if any(term in q for term in ("hoan", "refund", "bao nhieu", "amount")):
        f = output["financial_resolution"]
        return f"Recommended refund: {f['recommended_refund_brl']:.2f} {f['currency']}."
    if any(term in q for term in ("trach nhiem", "responsib", "party")):
        parties = output["root_cause_analysis"]["responsible_parties"]
        return (
            "Responsible: "
            + "; ".join(
                p["party_type"] + (": " + p["party_id"] if p["party_id"] else " (ID unspecified)")
                for p in parties
            )
            + "."
        )
    if any(term in q for term in ("bang chung", "evidence", "ref")):
        return "Evidence references: " + ", ".join(output["evidence_refs"]) + "."
    if any(term in q for term in ("ket luan", "issue", "summary", "status")):
        a = output["assessment"]
        return (
            f"{output['case_id']}: {a['primary_issue']}; {a['case_status']}; "
            f"confidence {a['confidence']}."
        )
    return (
        "The saved output does not answer that question. "
        "Ask about refund, responsibility or evidence."
    )


class RunEngine:
    def __init__(self, root: Path, gateway_factory: Any = None, solver: Any = solve_case):
        self.root, self.factory, self.solver = root.resolve(), gateway_factory, solver
        self.outputs: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self.active: set[str] = set()

    def gateway(self) -> Any:
        if self.factory is not None:
            return self.factory()
        settings = Settings.load(self.root)
        return connect_gateway(
            settings.mcp_endpoint, settings.team_api_key, Contracts(self.root / "contracts/schemas")
        )

    async def events(self, request: RunAgentInput) -> AsyncIterator[dict[str, Any]]:
        queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=2048)

        def send(kind: str, **kwargs: Any) -> None:
            event = EVENT.validate_python({"type": kind, **kwargs})
            queue.put_nowait(event.model_dump(mode="json", by_alias=True, exclude_none=True))

        def message(text: str) -> None:
            mid = uuid.uuid4().hex
            send("TEXT_MESSAGE_START", messageId=mid, role="assistant")
            send("TEXT_MESSAGE_CONTENT", messageId=mid, delta=text)
            send("TEXT_MESSAGE_END", messageId=mid)

        async def produce() -> None:
            trace = None
            owns_thread = False
            send("RUN_STARTED", threadId=request.thread_id, runId=request.run_id)
            try:
                if not all(IDENTIFIER.fullmatch(v) for v in (request.thread_id, request.run_id)):
                    raise ValueError("Invalid threadId or runId")
                if request.thread_id in self.active or len(self.active) >= 4:
                    raise ValueError("Thread is busy or server concurrency limit reached")
                self.active.add(request.thread_id)
                owns_thread = True
                props = request.forwarded_props or {}
                if props.get("mode") == "chat":
                    output = self.outputs.get(request.thread_id)
                    if output is None:
                        raise ValueError(
                            "Run an investigation in this thread before asking questions"
                        )
                    user = next((m for m in reversed(request.messages) if m.role == "user"), None)
                    if user is None or not isinstance(user.content, str):
                        raise ValueError("A text user question is required")
                    message(answer(user.content[:2000], output))
                    send("RUN_FINISHED", threadId=request.thread_id, runId=request.run_id)
                    return
                # Never accept a client-supplied output as the basis for a follow-up answer.
                self.outputs.pop(request.thread_id, None)
                cid = case_id(props.get("case_id", ""))
                path = safe_file(self.root, "inputs", f"{cid}.json")
                case = json.loads(path.read_text(encoding="utf-8"))
                if case.get("case_id") != cid:
                    raise ValueError("Input identity mismatch")
                send(
                    "STATE_SNAPSHOT",
                    snapshot={"status": "running", "case_id": cid, "timeline": [], "output": None},
                )
                trace_path = self.root / "traces" / f"agui-{uuid.uuid4().hex}.jsonl"
                trace = ObservingTrace(
                    TraceWriter(trace_path, Contracts(self.root / "contracts/schemas")), send
                )
                trace.emit(case_id=cid, event_type="case_received", actor="coordinator")
                async with self.gateway() as raw:
                    resilient = ResilientGateway(AttemptSource(raw, send))
                    await resilient.list_tools()
                    output = await self.solver(case, ObservingGateway(resilient, send), trace)
                    trace.contracts.validate_output(output, "AG-UI output")
                    if output.get("case_id") != cid:
                        raise ValueError("Solver returned an incorrect case_id")
                    trace.emit(case_id=cid, event_type="case_finalized", actor="coordinator")
                    trace.close_steps()
                    send("CUSTOM", name="mcp_stats", value=resilient.stats.as_dict())
                self.outputs[request.thread_id] = copy.deepcopy(output)
                while len(self.outputs) > 128:
                    self.outputs.popitem(last=False)
                send(
                    "STATE_DELTA",
                    delta=[
                        {"op": "replace", "path": "/output", "value": output},
                        {"op": "replace", "path": "/status", "value": "done"},
                    ],
                )
                message(answer("summary", output) + " " + answer("refund", output))
                send("RUN_FINISHED", threadId=request.thread_id, runId=request.run_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if trace is not None:
                    trace.close_steps()
                if isinstance(exc, GatewayError):
                    detail = "MCP evidence unavailable after bounded retries. Try again later."
                elif isinstance(exc, NotImplementedError):
                    detail = "The solver is not implemented."
                elif isinstance(exc, ValueError) and str(exc) in {
                    "Invalid threadId or runId",
                    "Invalid case_id",
                    "Input identity mismatch",
                    "Thread is busy or server concurrency limit reached",
                    "Run an investigation in this thread before asking questions",
                    "A text user question is required",
                    "Solver returned an incorrect case_id",
                }:
                    detail = str(exc)
                elif isinstance(exc, FileNotFoundError):
                    detail = "Case input not found."
                else:
                    detail = "Investigation failed (" + type(exc).__name__ + "). Check local logs."
                send("RUN_ERROR", message=detail, code="INVESTIGATION_FAILED")
            finally:
                if owns_thread:
                    self.active.discard(request.thread_id)
                queue.put_nowait(None)

        task = asyncio.create_task(produce())
        try:
            while (event := await queue.get()) is not None:
                yield event
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
