"""Run with: python -m pytest -q advanced/tests."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import shutil
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path

import httpx2
import pytest
from advanced.agui import RunEngine
from advanced.app import build_app
from advanced.case_review import RESOURCE_URI, ReviewStore, build_server
from ag_ui.core import RunAgentInput
from mcp import Client

from student_agent.selfcheck import Source

ROOT = Path(__file__).resolve().parents[2]


class MockSource(Source):
    def __init__(self, transient=False):
        super().__init__()
        self.transient = transient

    async def call(self, tool_name, *, case_id, **args):
        if self.transient:
            self.transient = False
            raise RuntimeError("503 service unavailable")
        result = await super().call(tool_name, case_id=case_id, **args)
        domains = {
            "get_order_items": "item",
            "get_payments": "payment",
            "get_refunds": "refund",
            "get_policy": "policy",
            "get_seller": "seller",
            "get_order": "order",
            "get_shipment": "shipment",
        }
        result["domain"] = domains[tool_name]
        return result


@pytest.fixture
def repo(tmp_path):
    shutil.copytree(ROOT / "contracts", tmp_path / "contracts")
    (tmp_path / "inputs").mkdir()
    (tmp_path / "outputs").mkdir()
    (tmp_path / "traces").mkdir()
    case = {
        "case_id": "CHECK_001",
        "customer_id": "c1",
        "referenced_order_ids": ["o1"],
        "received_at": "2018-01-20T12:00:00Z",
        "customer_message": "My order arrived late",
    }
    (tmp_path / "inputs/CHECK_001.json").write_text(json.dumps(case), encoding="utf-8")
    # A temporary review fixture, copied only from this repository's own final output.
    with zipfile.ZipFile(ROOT / "submission/submission.zip") as archive:
        output = json.loads(archive.read("outputs/L3A_MOCK_021.json"))
        events = [json.loads(raw) for raw in archive.read("trace.jsonl").splitlines()]
    output["case_id"] = "CHECK_001"
    (tmp_path / "outputs/CHECK_001.json").write_text(json.dumps(output), encoding="utf-8")
    events = [dict(e, case_id="CHECK_001") for e in events if e["case_id"] == "L3A_MOCK_021"]
    (tmp_path / "traces/trace.jsonl").write_text(
        "\n".join(json.dumps(e) for e in events), encoding="utf-8"
    )
    return tmp_path


def request(mode="investigate", thread="thread1", question=None):
    return RunAgentInput(
        threadId=thread,
        runId="run1",
        state={},
        tools=[],
        context=[],
        messages=([{"id": "q1", "role": "user", "content": question}] if question else []),
        forwardedProps={"mode": mode, "case_id": "CHECK_001"},
    )


def factory(transient=False):
    @asynccontextmanager
    async def connect():
        yield MockSource(transient=transient)

    return connect


def collect(engine, payload):
    async def run():
        return [event async for event in engine.events(payload)]

    return asyncio.run(asyncio.wait_for(run(), timeout=20))


def apply_events(events):
    state = None
    for event in events:
        if event["type"] == "STATE_SNAPSHOT":
            state = copy.deepcopy(event["snapshot"])
        elif event["type"] == "STATE_DELTA":
            for op in event["delta"]:
                if op["path"] == "/timeline/-":
                    state["timeline"].append(op["value"])
                else:
                    state[op["path"][1:]] = op["value"]
    return state


def assert_protocol(events):
    kinds = [e["type"] for e in events]
    assert kinds[0] == "RUN_STARTED"
    assert kinds[-1] in {"RUN_FINISHED", "RUN_ERROR"}
    assert sum(k in {"RUN_FINISHED", "RUN_ERROR"} for k in kinds) == 1
    tools, messages, steps = {}, {}, {}
    for event in events:
        kind = event["type"]
        if kind.startswith("TOOL_CALL_"):
            tools.setdefault(event["toolCallId"], []).append(kind)
        if kind.startswith("TEXT_MESSAGE_"):
            messages.setdefault(event["messageId"], []).append(kind)
        if kind.startswith("STEP_"):
            steps.setdefault(event["stepName"], []).append(kind)
    assert all(
        v == ["TOOL_CALL_START", "TOOL_CALL_ARGS", "TOOL_CALL_END", "TOOL_CALL_RESULT"]
        for v in tools.values()
    )
    assert all(
        v == ["TEXT_MESSAGE_START", "TEXT_MESSAGE_CONTENT", "TEXT_MESSAGE_END"]
        for v in messages.values()
    )
    assert all(v == ["STEP_STARTED", "STEP_FINISHED"] for v in steps.values())


def test_mcp_metadata_resource_and_text_fallback(repo):
    async def check():
        async with Client(build_server(repo)) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            assert tools["review_case"].meta["ui"]["resourceUri"] == RESOURCE_URI
            assert tools["flag_case"].meta["ui"]["visibility"] == ["app"]
            assert {"list_cases", "list_flagged"} <= tools.keys()
            resource = await client.read_resource(RESOURCE_URI)
            assert resource.contents[0].mime_type == "text/html;profile=mcp-app"
            assert "ui/initialize" in resource.contents[0].text
            result = await client.call_tool("review_case", {"case_id": "CHECK_001"})
            assert result.content[0].text and result.structured_content["case_id"] == "CHECK_001"
            for created in (True, False):
                flag = await client.call_tool(
                    "flag_case", {"case_id": "CHECK_001", "reason_code": "DATA_CONFLICT"}
                )
                assert flag.structured_content["created"] == created
            invalid = await client.call_tool("review_case", {"case_id": "../secrets"})
            assert invalid.is_error

    asyncio.run(check())


def test_review_detects_unlinked_evidence(repo):
    trace = repo / "traces/trace.jsonl"
    trace.write_text("", encoding="utf-8")
    data = ReviewStore(repo).review("CHECK_001")
    assert data["unlinked_count"] == len(data["evidence_refs"]) > 0


def test_flags_are_idempotent_and_do_not_edit_outputs(repo):
    store = ReviewStore(repo)
    path = repo / "outputs/CHECK_001.json"
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    assert store.flag("CHECK_001", "DATA_CONFLICT")["created"]
    assert not store.flag("CHECK_001", "DATA_CONFLICT")["created"]
    assert len(store.list_flagged()) == 1
    assert len((repo / "review/flags.jsonl").read_text().splitlines()) == 1
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


@pytest.mark.parametrize(
    "cid,reason", [("../secrets", "VALID"), ("CHECK_001", "../bad"), ("CHECK_001", "x")]
)
def test_flag_rejects_unsafe_input(repo, cid, reason):
    with pytest.raises(ValueError):
        ReviewStore(repo).flag(cid, reason)


def test_investigation_protocol_patches_and_privacy(repo):
    before = (repo / "traces/trace.jsonl").read_bytes()
    events = collect(RunEngine(repo, factory()), request())
    assert_protocol(events)
    state = apply_events(events)
    assert state["status"] == "done" and state["output"]["case_id"] == "CHECK_001"
    expected = {
        "case_received",
        "task_assigned",
        "handoff",
        "verification_completed",
        "case_finalized",
    }
    assert expected <= {e["event_type"] for e in state["timeline"]}
    for event in events:
        if event["type"] == "TOOL_CALL_RESULT":
            data = json.loads(event["content"])
            assert set(data) == {"evidence_ref", "domain", "found"}
    assert (repo / "traces/trace.jsonl").read_bytes() == before
    assert list((repo / "traces").glob("agui-*.jsonl"))


def test_retry_is_visible_and_run_finishes(repo):
    events = collect(RunEngine(repo, factory(transient=True)), request())
    assert_protocol(events)
    assert events[-1]["type"] == "RUN_FINISHED"
    attempts = [e["value"] for e in events if e["type"] == "CUSTOM" and e["name"] == "mcp_attempt"]
    assert any(e["status"] == "failed" for e in attempts)
    assert any(e["attempt"] == 2 and e["status"] == "started" for e in attempts)


def test_followup_uses_server_output_not_client_state(repo):
    engine = RunEngine(repo, factory())
    events = collect(engine, request())
    output = apply_events(events)["output"]
    followup = request("chat", question="Hoàn bao nhiêu?")
    followup.state = {"output": {"financial_resolution": {"recommended_refund_brl": 99999}}}
    reply = collect(engine, followup)
    assert_protocol(reply)
    text = "".join(e["delta"] for e in reply if e["type"] == "TEXT_MESSAGE_CONTENT")
    assert f"{output['financial_resolution']['recommended_refund_brl']:.2f}" in text
    assert "99999" not in text
    other = collect(engine, request("chat", thread="other", question="Refund?"))
    assert other[-1]["type"] == "RUN_ERROR"


@pytest.mark.parametrize("error", [NotImplementedError, RuntimeError, ValueError])
def test_solver_error_is_terminal_and_redacted(repo, error):
    async def fail(*args):
        raise error("sk-team-DO_NOT_STREAM_THIS")

    events = collect(RunEngine(repo, factory(), solver=fail), request())
    assert_protocol(events)
    assert events[-1]["type"] == "RUN_ERROR"
    assert "sk-team-" not in json.dumps(events)


def test_run_endpoint_sse_and_invalid_request(repo):
    async def check():
        app = build_app(repo, RunEngine(repo, factory()))
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://localhost"
        ) as client:
            response = await client.post("/run", json=request().model_dump(by_alias=True))
            assert response.status_code == 200
            assert "text/event-stream" in response.headers["content-type"]
            events = [
                json.loads(line[5:])
                for line in response.text.splitlines()
                if line.startswith("data:")
            ]
            assert_protocol(events)
            bad = await client.post("/run", json={"bad": 1})
            assert bad.status_code == 400
            rejected = await client.post(
                "/run",
                json=request().model_dump(by_alias=True),
                headers={"Origin": "https://other.example"},
            )
            assert rejected.status_code == 403

    asyncio.run(check())


def test_disconnect_cancels_solver_and_releases_thread(repo):
    cancelled = asyncio.Event()

    async def slow(*args):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    async def check():
        engine = RunEngine(repo, factory(), solver=slow)
        stream = engine.events(request())
        assert (await anext(stream))["type"] == "RUN_STARTED"
        assert (await anext(stream))["type"] == "STATE_SNAPSHOT"
        await stream.aclose()
        assert not engine.active
        assert cancelled.is_set()

    asyncio.run(check())
