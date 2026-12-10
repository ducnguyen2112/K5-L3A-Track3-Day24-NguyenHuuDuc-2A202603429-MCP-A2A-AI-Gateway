"""Case-local specialist handoffs and a verifier with no access to tools."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .contracts import ContractError
from .fallback import insufficient_evidence_output
from .resilience import GatewayError, ResilientGateway
from .trace import TraceWriter

OWNERS = {
    "get_order": "order-agent",
    "get_order_items": "order-agent",
    "get_seller": "order-agent",
    "get_customer": "order-agent",
    "get_product": "order-agent",
    "get_payments": "payment-agent",
    "get_shipment": "shipment-agent",
    "get_refunds": "refund-agent",
    "get_policy": "policy-agent",
}


def money(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class Investigation:
    def __init__(self, case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter):
        self.case = case
        self.cid = case["case_id"]
        self.gateway = gateway
        self.trace = trace
        self.evidence: dict[str, dict[str, Any]] = {}
        self.entities: dict[str, list[str]] = {
            "order_ids": [], "item_ids": [], "seller_ids": [],
            "payment_references": [], "shipment_ids": [],
        }
        self.conflicts: list[dict[str, Any]] = []

    def emit(self, event: str, actor: str, **kwargs: Any) -> None:
        self.trace.emit(case_id=self.cid, event_type=event, actor=actor, **kwargs)

    async def fetch(self, tool: str, **args: str) -> Any:
        """A specialist consumes a validated MCP envelope before returning its handoff."""
        actor = OWNERS[tool]
        self.emit("task_assigned", "coordinator", target=actor,
                  decision_code=f"REQUEST_{tool.upper()}")
        try:
            evidence = await self.gateway.call(tool, case_id=self.cid, **args)
        except GatewayError:
            self.emit("handoff", actor, target="coordinator", decision_code="SOURCE_UNREACHABLE")
            raise
        ref = evidence["evidence_ref"]
        self.evidence[ref] = evidence
        self.emit("tool_result_consumed", actor, tool_name=tool, evidence_refs=[ref])
        self.emit("handoff", actor, target="coordinator", decision_code="EVIDENCE_READY",
                  evidence_refs=[ref])
        return evidence["data"]

    def entity(self, field: str, values: list[Any]) -> None:
        self.entities[field] = list(dict.fromkeys(str(v) for v in values if v is not None))

    def unknown(self, reason: str) -> dict[str, Any]:
        output = insufficient_evidence_output(self.cid, reason=reason,
                                              evidence_refs=self.evidence)
        output["affected_entities"] = self.entities
        output["data_conflicts"] = self.conflicts
        return self.verify(output)

    def conclude(
        self, issue: str, *, party: str, party_id: str | None = None,
        amount: Decimal = Decimal(0), lines: list[dict[str, Any]] | None = None,
        actions: list[str], status: str = "action_required", confidence: float = 0.95,
        cause: str | None = None,
    ) -> dict[str, Any]:
        output = {
            "schema_version": "day24-l3a-output-v2", "case_id": self.cid,
            "assessment": {"primary_issue": issue, "case_status": status,
                           "confidence": confidence},
            "affected_entities": self.entities,
            "root_cause_analysis": {
                "ranked_causes": [{"cause_code": cause or issue.upper(), "rank": 1}],
                "responsible_parties": [{"party_type": party, "party_id": party_id}],
            },
            "evidence_refs": list(self.evidence), "data_conflicts": self.conflicts,
            "financial_resolution": {
                "currency": "BRL", "recommended_refund_brl": float(money(amount)),
                "refund_lines": lines or [],
            },
            "resolution_actions": actions,
        }
        return self.verify(output)

    def verify(self, output: dict[str, Any]) -> dict[str, Any]:
        """Use only the handoff bundle; the verifier never makes a gateway call."""
        self.emit("task_assigned", "coordinator", target="verifier",
                  decision_code="VERIFY_DRAFT")
        assessment = output["assessment"]
        finance = output["financial_resolution"]
        amount = money(finance["recommended_refund_brl"])
        total = sum((money(line["amount_brl"]) for line in finance["refund_lines"]), Decimal(0))
        refs = output["evidence_refs"]
        fields = {"order_id": "order_ids", "item_id": "item_ids", "seller_id": "seller_ids",
                  "payment_reference": "payment_references", "shipment_id": "shipment_ids"}
        allowed: dict[str, set[str]] = {field: set() for field in self.entities}
        identifiers: set[str] = set()

        def collect(value: Any) -> None:
            if isinstance(value, dict):
                for key, child in value.items():
                    if key in fields and isinstance(child, str):
                        allowed[fields[key]].add(child)
                    if (key in fields or key in {"refund_id", "customer_id", "carrier_id"}) \
                            and isinstance(child, str):
                        identifiers.add(child)
                    collect(child)
            elif isinstance(value, list):
                for child in value:
                    collect(child)

        for evidence in self.evidence.values():
            collect(evidence["data"])
        valid_entities = all(set(values) <= allowed[field]
                             for field, values in output["affected_entities"].items())
        valid_parties = all(p["party_id"] is None or p["party_id"] in identifiers
                            for p in output["root_cause_analysis"]["responsible_parties"])
        valid = (
            total == amount and amount >= 0 and valid_entities and valid_parties
            and output["case_id"] == self.cid
            and all(money(part["amount_brl"]) >= 0 and part["entity_id"] in identifiers
                    for part in finance["refund_lines"])
            and set(refs) <= self.evidence.keys()
            and (refs or assessment["primary_issue"] == "insufficient_evidence")
            and 0 <= assessment["confidence"] <= 1
            and (assessment["case_status"] != "no_action" or amount == 0)
            and (assessment["case_status"] != "action_required" or output["resolution_actions"])
            and (assessment["primary_issue"] != "insufficient_evidence"
                 or (amount == 0 and assessment["confidence"] <= 0.3
                     and assessment["case_status"] == "needs_investigation"))
        )
        try:
            self.trace.contracts.validate_output(output, "verifier draft")
        except ContractError:
            valid = False
        if not valid:
            output = insufficient_evidence_output(self.cid, reason="VERIFICATION_FAILED",
                                                  evidence_refs=self.evidence)
        self.trace.contracts.validate_output(output, "verifier output")
        self.emit("verification_completed", "verifier",
                  decision_code="PASS" if valid else "VERIFICATION_FAILED",
                  evidence_refs=output["evidence_refs"][:20], attributes={"passed": bool(valid)})
        return output
