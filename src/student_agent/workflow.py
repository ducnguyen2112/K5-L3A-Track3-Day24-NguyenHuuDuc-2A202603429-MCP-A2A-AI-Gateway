from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from .investigation import Investigation, money
from .resilience import ResilientGateway
from .trace import TraceWriter


def timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def line(reason: str, amount: Decimal, entity: str) -> dict[str, Any]:
    return {"reason_code": reason, "amount_brl": float(money(amount)), "entity_id": entity}


async def items_for(ctx: Investigation, oid: str) -> list[dict[str, Any]] | None:
    data = await ctx.fetch("get_order_items", order_id=oid)
    if data.get("found") is False or not isinstance(data.get("items"), list):
        return None
    items = data["items"]
    ctx.entity("item_ids", [item.get("item_id") for item in items])
    ctx.entity("seller_ids", [item.get("seller_id") for item in items])
    return items


async def policy_for(ctx: Investigation, topic: str) -> dict[str, Any]:
    policy = await ctx.fetch("get_policy", topic=topic)
    ctx.emit("policy_decided", "policy-agent", decision_code=f"APPLY_{topic.upper()}",
             evidence_refs=[next(reversed(ctx.evidence))])
    return policy


async def refund_case(ctx: Investigation, refunds: list[dict[str, Any]]) -> dict[str, Any]:
    policy = await policy_for(ctx, "refund_sla")
    if len(refunds) != 1:
        return ctx.unknown("AMBIGUOUS_REFUND_HISTORY")
    refund = refunds[0]
    ctx.entity("payment_references", [refund.get("payment_reference")])
    if refund.get("status") == "failed" and "failed_refund" in policy:
        amount = money(refund["amount"])
        return ctx.conclude(
            "refund_failed", party="payment_provider", amount=amount,
            lines=[line("REISSUE_FAILED_REFUND", amount, refund["refund_id"])],
            actions=["REISSUE_REFUND", "NOTIFY_CUSTOMER"],
        )
    if refund.get("status") == "pending" and "pending_within_sla" in policy:
        requested = timestamp(refund["requested_at"])
        deadline = requested + timedelta(days=int(policy["processing_days"]))
        expected = timestamp(refund["expected_by"]) if refund.get("expected_by") else deadline
        now = timestamp(ctx.case["received_at"])
        if requested <= now <= min(deadline, expected):
            return ctx.conclude(
                "refund_pending", party="platform", status="no_action",
                actions=["INFORM_REFUND_EXPECTED_DATE"],
            )
        return ctx.unknown("REFUND_OUTSIDE_DOCUMENTED_SLA")
    return ctx.unknown("REFUND_STATUS_NOT_COVERED_BY_POLICY")


async def payment_case(
    ctx: Investigation, oid: str, payments: list[dict[str, Any]], items: list[dict[str, Any]]
) -> dict[str, Any]:
    policy = await policy_for(ctx, "payments")
    captures = [payment for payment in payments if payment.get("status") == "captured"]
    if not captures or not items:
        return ctx.unknown("MISSING_CAPTURE_OR_ITEM_TOTAL")
    groups: dict[tuple[str, Decimal], list[dict[str, Any]]] = {}
    for payment in captures:
        authorization = payment.get("authorization_id")
        if authorization:
            groups.setdefault((authorization, money(payment["payment_value"])), []).append(payment)
    duplicates = [payment for group in groups.values() for payment in group[1:]]
    if duplicates and "duplicate_capture" in policy:
        lines = [line("DUPLICATE_CAPTURE", money(p["payment_value"]), p["payment_reference"])
                 for p in duplicates]
        amount = sum((money(p["payment_value"]) for p in duplicates), Decimal(0))
        return ctx.conclude("duplicate_charge", party="payment_provider", amount=amount,
                            lines=lines, actions=["REFUND_DUPLICATE_CAPTURE", "NOTIFY_CUSTOMER"])
    captured = sum((money(p["payment_value"]) for p in captures), Decimal(0))
    expected = sum((money(i["price"]) + money(i["freight_value"]) for i in items), Decimal(0))
    if captured > expected and "overcharge" in policy:
        difference = captured - expected
        return ctx.conclude("payment_mismatch", party="payment_provider", amount=difference,
                            lines=[line("OVERCHARGE", difference, oid)],
                            actions=["REFUND_OVERCHARGE", "NOTIFY_CUSTOMER"])
    if captured == expected and len(captures) > 1 and "split_payment" in policy:
        return ctx.conclude("valid_split_payment", party="customer", status="no_action",
                            party_id=ctx.case.get("customer_id"),
                            actions=["EXPLAIN_SPLIT_PAYMENT"])
    return ctx.unknown("PAYMENT_PATTERN_NOT_COVERED_BY_POLICY")


async def shipment_case(
    ctx: Investigation, oid: str, order: dict[str, Any]
) -> dict[str, Any]:
    shipment = await ctx.fetch("get_shipment", order_id=oid)
    if shipment.get("found") is False:
        return ctx.unknown("SHIPMENT_NOT_FOUND")
    ctx.entity("shipment_ids", [shipment.get("shipment_id")])
    delivered = shipment.get("delivered_at")
    recorded = order.get("order_delivered_customer_date")
    if recorded != delivered:
        sources = await policy_for(ctx, "data_sources")
        if "shipment" not in sources.get("delivery_date", "").lower():
            return ctx.unknown("NO_AUTHORITATIVE_DELIVERY_SOURCE")
        ctx.conflicts.append({
            "field": "delivered_at", "sources": ["order", "shipment"],
            "selected_source": "shipment", "resolution_code": "PREFER_CARRIER_TRACKING",
        })
    policy = await policy_for(ctx, "late_delivery")
    estimated = order.get("order_estimated_delivery_date")
    if not delivered or not estimated or "definition" not in policy:
        return ctx.unknown("DELIVERY_DATES_MISSING")
    if timestamp(delivered).date() <= timestamp(estimated).date():
        return ctx.conclude("unsupported_claim", party="customer",
                            party_id=order.get("customer_id"), status="no_action",
                            actions=["EXPLAIN_DELIVERY_EVIDENCE"])
    items = await items_for(ctx, oid)
    handed = shipment.get("handed_to_carrier_at")
    if not items or not handed or any(not item.get("shipping_limit_date") for item in items):
        return ctx.unknown("MISSING_HANDOFF_OR_SHIPPING_LIMIT")
    if "compensation" not in policy or "responsibility" not in policy:
        return ctx.unknown("MISSING_LATE_DELIVERY_POLICY")
    seller_late = timestamp(handed) > max(timestamp(i["shipping_limit_date"]) for i in items)
    if seller_late:
        for sid in ctx.entities["seller_ids"]:
            seller = await ctx.fetch("get_seller", seller_id=sid)
            if seller.get("found") is False:
                return ctx.unknown("SELLER_NOT_FOUND")
    amount = sum((money(i["freight_value"]) for i in items), Decimal(0))
    return ctx.conclude(
        "late_delivery_seller" if seller_late else "late_delivery_logistics",
        party="seller" if seller_late else "logistics_provider",
        party_id=(ctx.entities["seller_ids"][0] if len(ctx.entities["seller_ids"]) == 1 else None)
        if seller_late else shipment.get("carrier_id"),
        amount=amount, lines=[line("LATE_DELIVERY_FREIGHT", amount, oid)],
        actions=["REFUND_SHIPPING", "NOTIFY_CUSTOMER"],
    )


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    """Route claims to evidence specialists; decide from source data and policy only."""
    ctx = Investigation(case, gateway, trace)
    orders = case.get("referenced_order_ids", [])
    if len(orders) != 1:
        return ctx.unknown("ORDER_SCOPE_AMBIGUOUS")
    oid = orders[0]
    order = await ctx.fetch("get_order", order_id=oid)
    if order.get("found") is False:
        return ctx.unknown("ORDER_NOT_FOUND")
    if order.get("order_id") != oid or order.get("customer_id") != case.get("customer_id"):
        return ctx.unknown("ORDER_IDENTITY_MISMATCH")
    ctx.entity("order_ids", [order["order_id"]])
    message = case.get("customer_message", "").lower()
    status = order.get("order_status")
    # A refund already in progress takes precedence over creating a second refund.
    if status in {"canceled", "unavailable"} or "refund" in message:
        refund_data = await ctx.fetch("get_refunds", order_id=oid)
        if refund_data.get("found") is False or not isinstance(refund_data.get("refunds"), list):
            return ctx.unknown("REFUND_HISTORY_UNAVAILABLE")
        if refund_data["refunds"]:
            return await refund_case(ctx, refund_data["refunds"])
    if status in {"canceled", "unavailable"}:
        data = await ctx.fetch("get_payments", order_id=oid)
        if data.get("found") is False or not isinstance(data.get("payments"), list):
            return ctx.unknown("PAYMENT_HISTORY_UNAVAILABLE")
        captures = [p for p in data["payments"] if p.get("status") == "captured"]
        ctx.entity("payment_references", [p.get("payment_reference") for p in captures])
        amount = sum((money(p["payment_value"]) for p in captures), Decimal(0))
        if amount <= 0:
            return ctx.unknown("NO_CAPTURE_FOR_CANCELED_ORDER")
        party, party_id = "platform", None
        if status == "unavailable":
            items = await items_for(ctx, oid)
            if items is None:
                return ctx.unknown("ITEM_HISTORY_UNAVAILABLE")
            for sid in ctx.entities["seller_ids"]:
                seller = await ctx.fetch("get_seller", seller_id=sid)
                if seller.get("found") is False:
                    return ctx.unknown("SELLER_NOT_FOUND")
            if ctx.entities["seller_ids"]:
                party = "seller"
                party_id = (ctx.entities["seller_ids"][0]
                            if len(ctx.entities["seller_ids"]) == 1 else None)
        policy = await policy_for(ctx, "refund")
        if "canceled_or_unavailable_after_payment" not in policy:
            return ctx.unknown("REFUND_POLICY_MISSING")
        return ctx.conclude(
            "canceled_order_paid" if status == "canceled" else "unavailable_order_paid",
            party=party, party_id=party_id, amount=amount,
            lines=[line("FULL_ORDER_REFUND", amount, oid)], actions=["REFUND_FULL_AMOUNT"],
        )
    if any(term in message for term in ("charge", "payment", "amount taken")):
        data = await ctx.fetch("get_payments", order_id=oid)
        if data.get("found") is False or not isinstance(data.get("payments"), list):
            return ctx.unknown("PAYMENT_HISTORY_UNAVAILABLE")
        ctx.entity("payment_references", [p.get("payment_reference") for p in data["payments"]])
        items = await items_for(ctx, oid)
        if items is None:
            return ctx.unknown("ITEM_HISTORY_UNAVAILABLE")
        return await payment_case(ctx, oid, data["payments"], items)
    if any(term in message for term in ("late", "promised", "never received", "package")):
        return await shipment_case(ctx, oid, order)
    return ctx.unknown("UNRECOGNIZED_COMPLAINT")
