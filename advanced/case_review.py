"""Read-only artifact review via the MCP Apps extension."""

from __future__ import annotations

import json
import re
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mcp.server import MCPServer
from mcp.server.apps import Apps
from mcp.types import CallToolResult, TextContent

from student_agent.cases import CASE_ID_PATTERN

ROOT = Path(__file__).resolve().parents[1]
RESOURCE_URI = "ui://case-review/review.html"
REASON = re.compile(r"^[A-Z][A-Z0-9_]{2,79}$")


def safe_file(root: Path, folder: str, filename: str) -> Path:
    base = (root / folder).resolve()
    target = (base / filename).resolve()
    if not base.is_relative_to(root.resolve()) or not target.is_relative_to(base):
        raise ValueError("Path outside the artifact directory")
    return target


def case_id(value: str) -> str:
    if not CASE_ID_PATTERN.fullmatch(value):
        raise ValueError("Invalid case_id")
    return value


class ReviewStore:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.lock = threading.Lock()

    def review(self, cid: str) -> dict[str, Any]:
        case_id(cid)
        path = safe_file(self.root, "outputs", f"{cid}.json")
        if not path.is_file():
            raise ValueError("Case output not found")
        output = json.loads(path.read_text(encoding="utf-8"))
        if output.get("case_id") != cid:
            raise ValueError("Case output identity mismatch")
        timeline = []
        consumers: dict[str, set[str]] = {}
        trace = safe_file(self.root, "traces", "trace.jsonl")
        if trace.exists():
            for raw in trace.read_text(encoding="utf-8").splitlines():
                event = json.loads(raw)
                if event.get("case_id") != cid:
                    continue
                visible = {
                    k: event[k]
                    for k in (
                        "actor",
                        "event_type",
                        "decision_code",
                        "occurred_at",
                        "tool_name",
                        "evidence_refs",
                    )
                    if k in event
                }
                timeline.append(visible)
                if event["event_type"] == "tool_result_consumed":
                    for ref in event.get("evidence_refs", []):
                        consumers.setdefault(ref, set()).add(event["actor"])
        refs = [
            {
                "evidence_ref": ref,
                "agents": sorted(consumers.get(ref, set())),
                "linked": bool(consumers.get(ref)),
            }
            for ref in output["evidence_refs"]
        ]
        return {
            "case_id": cid,
            "assessment": output["assessment"],
            "financial_resolution": output["financial_resolution"],
            "responsible_parties": output["root_cause_analysis"]["responsible_parties"],
            "data_conflicts": output["data_conflicts"],
            "timeline": timeline,
            "evidence_refs": refs,
            "unlinked_count": sum(not r["linked"] for r in refs),
            "resolution_actions": output["resolution_actions"],
        }

    def list_cases(self) -> list[dict[str, Any]]:
        result = []
        for path in sorted((self.root / "outputs").glob("*.json")):
            cid = case_id(path.stem)
            data = json.loads(
                safe_file(self.root, "outputs", path.name).read_text(encoding="utf-8")
            )
            result.append(
                {
                    "case_id": cid,
                    **data["assessment"],
                    "refund_brl": data["financial_resolution"]["recommended_refund_brl"],
                }
            )
        return result

    def list_flagged(self) -> list[dict[str, Any]]:
        path = safe_file(self.root, "review", "flags.jsonl")
        if not path.exists():
            return []
        return [json.loads(raw) for raw in path.read_text(encoding="utf-8").splitlines()]

    def flag(self, cid: str, reason_code: str) -> dict[str, Any]:
        case_id(cid)
        if not REASON.fullmatch(reason_code):
            raise ValueError("Invalid reason_code")
        self.review(cid)
        # One server process owns this append-only store. Concurrent tools share the lock.
        with self.lock:
            for item in self.list_flagged():
                if (item["case_id"], item["reason_code"]) == (cid, reason_code):
                    return {**item, "created": False}
            item = {
                "case_id": cid,
                "reason_code": reason_code,
                "flagged_at": datetime.now(UTC).isoformat(),
            }
            path = safe_file(self.root, "review", "flags.jsonl")
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(item) + "\n")
            return {**item, "created": True}


def result(data: Any, summary: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=summary)], structuredContent=data)


def build_server(root: Path = ROOT) -> MCPServer:
    store = ReviewStore(root)
    apps = Apps()
    html = (Path(__file__).parent / "web" / "review.html").read_text(encoding="utf-8")
    apps.add_html_resource(RESOURCE_URI, html, name="Case review", prefers_border=True)

    @apps.tool(resource_uri=RESOURCE_URI, description="Review a completed case and its evidence.")
    def review_case(case_id: str) -> CallToolResult:
        data = store.review(case_id)
        a = data["assessment"]
        return result(
            data,
            f"{case_id}: {a['primary_issue']}; refund BRL "
            f"{data['financial_resolution']['recommended_refund_brl']:.2f}; "
            f"{data['unlinked_count']} unlinked evidence references.",
        )

    @apps.tool(
        resource_uri=RESOURCE_URI,
        visibility=["app"],
        description="Flag a case for manual review, without editing its output.",
    )
    def flag_case(case_id: str, reason_code: str) -> CallToolResult:
        data = store.flag(case_id, reason_code)
        return result(data, f"{case_id}: flagged {reason_code}; created={data['created']}.")

    server = MCPServer("case-review", extensions=[apps])

    @server.tool(description="List completed cases.")
    def list_cases() -> CallToolResult:
        data = store.list_cases()
        return result({"cases": data}, f"{len(data)} completed cases.")

    @server.tool(description="List flags raised by human reviewers.")
    def list_flagged() -> CallToolResult:
        data = store.list_flagged()
        return result({"flags": data}, f"{len(data)} manual-review flags.")

    return server


if __name__ == "__main__":
    build_server().run()
