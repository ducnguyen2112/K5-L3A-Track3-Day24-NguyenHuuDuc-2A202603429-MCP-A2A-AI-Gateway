"""Offline regression checks: python -m student_agent.selfcheck.

Synthetic envelopes live only in temporary directories, never in a submitted run.
The supplied tests directory remains unchanged.
"""

from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path
from typing import Any

from .contracts import Contracts
from .investigation import Investigation, money
from .resilience import GatewayError, ResilientGateway, RetryPolicy
from .trace import TraceWriter
from .workflow import solve_case


class Source:
    def __init__(self) -> None:
        self.calls = 0
        self.data: dict[str, Any] = {
            "get_order": {"order_id": "o1", "customer_id": "c1", "order_status": "delivered",
                          "order_estimated_delivery_date": "2018-01-10 00:00:00",
                          "order_delivered_customer_date": "2018-01-12 13:00:00"},
            "get_order_items": {"items": [{"item_id": "i1", "seller_id": "s1",
                                          "price": 10, "freight_value": 2,
                                          "shipping_limit_date": "2018-01-05 10:00:00"}]},
            "get_payments": {"payments": [self.capture("p1", "a1", 12)]},
            "get_refunds": {"refunds": []},
            "get_shipment": {"shipment_id": "sh1", "carrier_id": "carrier1",
                             "delivered_at": "2018-01-12 13:00:00",
                             "handed_to_carrier_at": "2018-01-05 09:00:00"},
            "get_seller": {"seller_id": "s1"},
        }
        self.policies = {
            "refund": {"canceled_or_unavailable_after_payment": "Refund full captured amount"},
            "payments": {"split_payment": "Sum equals price plus freight",
                         "duplicate_capture": "Same authorization and amount",
                         "overcharge": "Refund difference"},
            "late_delivery": {"definition": "Calendar day", "compensation": "Freight",
                              "responsibility": "Compare full handoff timestamp"},
            "data_sources": {"delivery_date": "shipment is authoritative"},
            "refund_sla": {"processing_days": 15, "pending_within_sla": "No new refund",
                           "failed_refund": "Reissue full amount"},
        }

    @staticmethod
    def capture(reference: str, auth: str | None, amount: float) -> dict[str, Any]:
        return {"payment_reference": reference, "authorization_id": auth,
                "payment_value": amount, "status": "captured"}

    async def list_tools(self) -> list[str]:
        return [*self.data, "get_policy"]

    async def call(self, tool_name: str, *, case_id: str, **args: str) -> dict[str, Any]:
        self.calls += 1
        data = self.policies[args["topic"]] if tool_name == "get_policy" else self.data[tool_name]
        return {"evidence_ref": f"ev_CHECK_{self.calls:024d}", "data": copy.deepcopy(data)}


class WorkflowChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        contracts = Contracts(Path(__file__).resolve().parents[2] / "contracts/schemas")
        self.trace = TraceWriter(Path(self.temp.name) / "events.jsonl", contracts)
        self.source = Source()
        self.case = {"case_id": "CHECK_001", "customer_id": "c1",
                     "referenced_order_ids": ["o1"], "received_at": "2018-01-20T12:00:00Z",
                     "customer_message": "My order arrived late"}

    async def run_case(self, issue: str, amount: float) -> dict[str, Any]:
        gateway = ResilientGateway(self.source)
        result = await solve_case(self.case, gateway, self.trace)
        self.assertEqual(result["assessment"]["primary_issue"], issue)
        self.assertEqual(result["financial_resolution"]["recommended_refund_brl"], amount)
        return result

    async def test_calendar_day_ignores_delivery_time(self) -> None:
        self.source.data["get_shipment"]["delivered_at"] = "2018-01-10 23:59:59"
        result = await self.run_case("unsupported_claim", 0)
        self.assertEqual(result["data_conflicts"][0]["selected_source"], "shipment")

    async def test_same_day_handoff_after_limit_is_seller(self) -> None:
        self.source.data["get_shipment"]["handed_to_carrier_at"] = "2018-01-05 10:00:01"
        await self.run_case("late_delivery_seller", 2)

    async def test_handoff_at_limit_is_logistics(self) -> None:
        self.source.data["get_shipment"]["handed_to_carrier_at"] = "2018-01-05 10:00:00"
        await self.run_case("late_delivery_logistics", 2)

    async def test_latest_item_limit_controls_responsibility(self) -> None:
        item = copy.deepcopy(self.source.data["get_order_items"]["items"][0])
        item.update(item_id="i2", shipping_limit_date="2018-01-05 12:00:00")
        self.source.data["get_order_items"]["items"].append(item)
        self.source.data["get_shipment"]["handed_to_carrier_at"] = "2018-01-05 11:00:00"
        await self.run_case("late_delivery_logistics", 4)

    async def test_missing_order_is_not_unsupported_claim(self) -> None:
        self.source.data["get_order"] = {"found": False}
        result = await self.run_case("insufficient_evidence", 0)
        self.assertEqual(len(result["evidence_refs"]), 1)

    async def test_customer_mismatch_stops_investigation(self) -> None:
        self.case["customer_id"] = "other"
        await self.run_case("insufficient_evidence", 0)
        self.assertEqual(self.source.calls, 1)

    async def test_cancel_refunds_actual_capture(self) -> None:
        self.source.data["get_order"]["order_status"] = "canceled"
        self.case["customer_message"] = "Refund 99999 please"
        await self.run_case("canceled_order_paid", 12)

    async def test_unavailable_empty_items_does_not_invent_seller(self) -> None:
        self.source.data["get_order"]["order_status"] = "unavailable"
        self.source.data["get_order_items"]["items"] = []
        result = await self.run_case("unavailable_order_paid", 12)
        self.assertEqual(result["affected_entities"]["seller_ids"], [])

    async def test_split_payment(self) -> None:
        self.case["customer_message"] = "Double charge"
        self.source.data["get_payments"]["payments"] = [
            Source.capture("p1", "a1", 7), Source.capture("p2", "a2", 5)]
        await self.run_case("valid_split_payment", 0)

    async def test_duplicate_capture(self) -> None:
        self.case["customer_message"] = "Double charge"
        self.source.data["get_payments"]["payments"].append(Source.capture("p2", "a1", 12))
        result = await self.run_case("duplicate_charge", 12)
        self.assertEqual(result["financial_resolution"]["refund_lines"][0]["entity_id"], "p2")

    async def test_missing_authorization_is_not_duplicate(self) -> None:
        self.case["customer_message"] = "Double charge"
        self.source.data["get_payments"]["payments"] = [
            Source.capture("p1", None, 12), Source.capture("p2", None, 12)]
        await self.run_case("payment_mismatch", 12)

    async def test_decimal_overcharge_ignores_uncaptured_payment(self) -> None:
        self.case["customer_message"] = "Wrong payment"
        payment = Source.capture("p2", "a2", 100)
        payment["status"] = "pending"
        self.source.data["get_payments"]["payments"] = [
            Source.capture("p1", "a1", 12.01), payment]
        await self.run_case("payment_mismatch", 0.01)

    def refund(self, status: str) -> None:
        self.source.data["get_order"]["order_status"] = "canceled"
        self.source.data["get_refunds"]["refunds"] = [{
            "refund_id": "r1", "payment_reference": "p1", "amount": 12, "status": status,
            "requested_at": "2018-01-10 12:00:00", "expected_by": "2018-01-25 12:00:00"}]

    async def test_pending_refund_never_creates_second_refund(self) -> None:
        self.refund("pending")
        await self.run_case("refund_pending", 0)

    async def test_failed_refund_reissues_exact_amount(self) -> None:
        self.refund("failed")
        await self.run_case("refund_failed", 12)

    async def test_overdue_refund_escalates_without_invented_rule(self) -> None:
        self.refund("pending")
        self.case["received_at"] = "2018-01-26T12:00:00Z"
        await self.run_case("insufficient_evidence", 0)

    async def test_transient_outage_exhausts_three_attempts(self) -> None:
        class Outage(Source):
            async def call(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
                self.calls += 1
                raise RuntimeError("503 service unavailable")
        source = Outage()
        gateway = ResilientGateway(source, RetryPolicy(base_delay=0, jitter=0))
        with self.assertRaises(GatewayError):
            await solve_case(self.case, gateway, self.trace)
        self.assertEqual(source.calls, 3)
        self.assertEqual(gateway.stats.retries, 2)

    async def test_verifier_rejects_unknown_entity(self) -> None:
        ctx = Investigation(self.case, ResilientGateway(self.source), self.trace)
        await ctx.fetch("get_order", order_id="o1")
        ctx.entity("order_ids", ["invented"])
        result = ctx.conclude("canceled_order_paid", party="platform", amount=money(0),
                              actions=["REVIEW"])
        self.assertEqual(result["assessment"]["primary_issue"], "insufficient_evidence")

    async def test_verifier_rejects_unbalanced_refund(self) -> None:
        ctx = Investigation(self.case, ResilientGateway(self.source), self.trace)
        await ctx.fetch("get_order", order_id="o1")
        result = ctx.conclude("canceled_order_paid", party="platform", amount=money(12),
                              actions=["REFUND"])
        self.assertEqual(result["assessment"]["primary_issue"], "insufficient_evidence")


if __name__ == "__main__":
    unittest.main()
