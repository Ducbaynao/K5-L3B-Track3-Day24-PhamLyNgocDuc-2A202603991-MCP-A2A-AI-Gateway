from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from . import OUTPUT_SCHEMA_VERSION
from .fallback import insufficient_evidence_output
from .resilience import ResilientGateway
from .trace import TraceWriter

_CENT = Decimal("0.01")
_UNKNOWN_PARTY = {"party_type": "unknown", "party_id": None}


def _money(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not amount.is_finite():
        return None
    return amount.quantize(_CENT, rounding=ROUND_HALF_UP)


def _amount_float(value: Decimal) -> float:
    return float(value.quantize(_CENT, rounding=ROUND_HALF_UP))


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _utc_naive(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def _same_timestamp(left: Any, right: Any) -> bool:
    left_time = _timestamp(left)
    right_time = _timestamp(right)
    if left_time is not None and right_time is not None:
        return _utc_naive(left_time) == _utc_naive(right_time)
    return left == right


def _records(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [record for record in value if isinstance(record, dict)]


def _claim_flags(message: Any) -> dict[str, bool]:
    text = message if isinstance(message, str) else ""
    return {
        "cancel": bool(re.search(r"\bcancel(?:ed|led|lation)\b", text, re.I)),
        "unavailable": bool(re.search(r"\bunavailable\b|\bout of stock\b", text, re.I)),
        "refund": bool(re.search(r"\brefund\b|money back|money is still gone", text, re.I)),
        "late": bool(re.search(
            r"\blate\b|\bdelayed?\b|after (?:the )?promised date|after expected date",
            text,
            re.I,
        )),
        "never_received": bool(re.search(
            r"never received|haven't received|have not received|didn't receive|did not receive",
            text,
            re.I,
        )),
        "payment": bool(re.search(
            r"\bcharge(?:d|s)?\b|\bpayment\b|\bcapture\b|overcharg|amount (?:taken|charged)"
            r"|does not match|doesn't match|same charge|double charge|several payments",
            text,
            re.I,
        )),
        "overcharge": bool(re.search(
            r"charged more|overcharg|double charge|charged twice|same charge twice"
            r"|more than .* price|more than .* order",
            text,
            re.I,
        )),
    }


def _policy_value(policy: dict[str, Any] | None, key: str) -> str:
    value = policy.get(key) if policy is not None else None
    return value.strip() if isinstance(value, str) else ""


def _captured_payments(data: dict[str, Any] | None) -> list[dict[str, Any]]:
    if data is None:
        return []
    return [
        payment
        for payment in _records(data.get("payments"))
        if str(payment.get("status", "")).strip().lower() == "captured"
    ]


def _payment_total(payments: list[dict[str, Any]]) -> Decimal | None:
    amounts = [_money(payment.get("payment_value")) for payment in payments]
    if any(amount is None for amount in amounts):
        return None
    return sum((amount for amount in amounts if amount is not None), Decimal("0.00"))


def _items_total(data: dict[str, Any] | None) -> Decimal | None:
    if data is None or data.get("found") is False:
        return None
    items = _records(data.get("items"))
    if not items:
        return None
    total = Decimal("0.00")
    for item in items:
        price = _money(item.get("price"))
        freight = _money(item.get("freight_value"))
        if price is None or freight is None:
            return None
        total += price + freight
    return total.quantize(_CENT, rounding=ROUND_HALF_UP)


def _freight_total(data: dict[str, Any] | None) -> Decimal | None:
    if data is None or data.get("found") is False:
        return None
    items = _records(data.get("items"))
    if not items:
        return None
    amounts = [_money(item.get("freight_value")) for item in items]
    if any(amount is None for amount in amounts):
        return None
    return sum((amount for amount in amounts if amount is not None), Decimal("0.00"))


def _payment_sort_key(payment: dict[str, Any]) -> tuple[datetime, int]:
    captured_at = _timestamp(payment.get("captured_at"))
    sequential = payment.get("payment_sequential")
    order = sequential if isinstance(sequential, int) else 0
    return (_utc_naive(captured_at) if captured_at else datetime.min, order)


def _duplicate_captures(payments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, Decimal], list[dict[str, Any]]] = {}
    for payment in payments:
        authorization = payment.get("authorization_id")
        amount = _money(payment.get("payment_value"))
        if not isinstance(authorization, str) or not authorization or amount is None:
            continue
        groups.setdefault((authorization, amount), []).append(payment)

    duplicates: list[dict[str, Any]] = []
    for group in groups.values():
        if len(group) > 1:
            duplicates.extend(sorted(group, key=_payment_sort_key)[1:])
    return duplicates


def _refund_records(data: dict[str, Any] | None) -> list[dict[str, Any]]:
    return _records(data.get("refunds")) if data is not None else []


def _source_conflicts(
    order: dict[str, Any] | None, shipment: dict[str, Any] | None
) -> list[dict[str, Any]]:
    if order is None or shipment is None or shipment.get("found") is False:
        return []
    fields = (
        ("delivered_at", "order_delivered_customer_date", "delivered_at"),
        ("estimated_delivery_date", "order_estimated_delivery_date", "estimated_delivery_date"),
        ("handed_to_carrier_at", "order_delivered_carrier_date", "handed_to_carrier_at"),
    )
    conflicts: list[dict[str, Any]] = []
    for name, order_field, shipment_field in fields:
        order_value = order.get(order_field)
        shipment_value = shipment.get(shipment_field)
        if order_value is None or shipment_value is None:
            continue
        if not _same_timestamp(order_value, shipment_value):
            conflicts.append({
                "field": name,
                "sources": ["order", "shipment"],
                "selected_source": None,
                "resolution_code": "SOURCE_PRIORITY_UNRESOLVED",
            })
    return conflicts[:5]


def _case_entities(
    order_id: str | None,
    order: dict[str, Any] | None,
    items: dict[str, Any] | None,
    payments: dict[str, Any] | None,
    shipment: dict[str, Any] | None,
    refunds: dict[str, Any] | None,
) -> dict[str, list[str]]:
    entities: dict[str, list[str]] = {
        "order_ids": [],
        "item_ids": [],
        "seller_ids": [],
        "payment_references": [],
        "shipment_ids": [],
    }

    def add(field: str, value: Any) -> None:
        if isinstance(value, str) and value and value not in entities[field]:
            entities[field].append(value)

    if order is not None and order.get("found") is not False:
        add("order_ids", order.get("order_id") or order_id)
    if items is not None:
        for item in _records(items.get("items")):
            add("item_ids", item.get("item_id"))
            add("seller_ids", item.get("seller_id"))
    if payments is not None:
        for payment in _records(payments.get("payments")):
            add("payment_references", payment.get("payment_reference"))
    if refunds is not None:
        for refund in _refund_records(refunds):
            add("payment_references", refund.get("payment_reference"))
    if shipment is not None and shipment.get("found") is not False:
        add("shipment_ids", shipment.get("shipment_id"))
    return {field: values[:20] for field, values in entities.items()}


def _unknown_parties() -> list[dict[str, Any]]:
    return [dict(_UNKNOWN_PARTY)]


def _answer(
    case_id: str,
    issue: str,
    case_status: str,
    confidence: float,
    cause_code: str,
    parties: list[dict[str, Any]],
    evidence_refs: list[str],
    entities: dict[str, list[str]],
    conflicts: list[dict[str, Any]],
    refund_lines: list[dict[str, Any]],
    actions: list[str],
) -> dict[str, Any]:
    refund_total = sum(
        (_money(line.get("amount_brl")) or Decimal("0.00") for line in refund_lines),
        Decimal("0.00"),
    )
    return {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "case_id": case_id,
        "assessment": {
            "primary_issue": issue,
            "case_status": case_status,
            "confidence": confidence,
        },
        "affected_entities": entities,
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": cause_code, "rank": 1}],
            "responsible_parties": parties or _unknown_parties(),
        },
        "evidence_refs": list(dict.fromkeys(evidence_refs))[:30],
        "data_conflicts": conflicts[:5],
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": _amount_float(refund_total),
            "refund_lines": refund_lines[:10],
        },
        "resolution_actions": list(dict.fromkeys(actions))[:8],
    }


def _insufficient(
    case_id: str,
    reason: str,
    evidence_refs: list[str],
    entities: dict[str, list[str]],
    conflicts: list[dict[str, Any]],
) -> dict[str, Any]:
    output = insufficient_evidence_output(
        case_id, reason=reason, evidence_refs=evidence_refs
    )
    output["affected_entities"] = entities
    output["data_conflicts"] = conflicts[:5]
    return output


def _refund_within_sla(
    case: dict[str, Any], refund: dict[str, Any], policy: dict[str, Any] | None
) -> bool | None:
    received_at = _timestamp(case.get("received_at"))
    if received_at is None or policy is None:
        return None
    processing_days = policy.get("processing_days")
    if not isinstance(processing_days, int) or isinstance(processing_days, bool):
        return None

    received = _utc_naive(received_at)
    requested_at = _timestamp(refund.get("requested_at"))
    expected_by = _timestamp(refund.get("expected_by"))
    deadlines: list[datetime] = []
    if requested_at is not None:
        deadlines.append(_utc_naive(requested_at) + timedelta(days=processing_days))
    if expected_by is not None:
        deadlines.append(_utc_naive(expected_by))
    if not deadlines:
        return None
    return received <= min(deadlines)


def _is_data_source_authoritative(policy: dict[str, Any] | None) -> bool:
    rule = _policy_value(policy, "delivery_date").lower()
    return "authoritative" in rule and (
        "shipment" in rule or "carrier tracking" in rule
    )


def _verified(
    output: dict[str, Any],
    case_id: str,
    observed_refs: set[str],
    evidence_entities: dict[str, list[str]],
    valid_entity_ids: set[str],
    valid_party_ids: set[str],
) -> bool:
    if output.get("case_id") != case_id:
        return False
    assessment = output["assessment"]
    financial = output["financial_resolution"]
    lines = financial["refund_lines"]
    line_amounts = [_money(line.get("amount_brl")) for line in lines]
    if any(amount is None or amount < 0 for amount in line_amounts):
        return False
    line_total = sum(
        (amount for amount in line_amounts if amount is not None), Decimal("0.00")
    )
    recommended = _money(financial.get("recommended_refund_brl"))
    if recommended is None or recommended < 0 or line_total != recommended:
        return False
    if assessment["case_status"] == "no_action" and recommended != 0:
        return False
    if assessment["case_status"] == "action_required" and not output["resolution_actions"]:
        return False
    if (
        assessment["case_status"] == "needs_investigation"
        and assessment["primary_issue"] != "insufficient_evidence"
    ):
        return False
    if assessment["primary_issue"] == "insufficient_evidence" and (
        assessment["case_status"] != "needs_investigation"
        or assessment["confidence"] > 0.2
        or recommended != 0
    ):
        return False
    confidence = assessment["confidence"]
    if not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
        return False
    output_entities = output["affected_entities"]
    for field, permitted in evidence_entities.items():
        values = output_entities.get(field)
        if (
            not isinstance(values, list)
            or len(values) != len(set(values))
            or not set(values).issubset(permitted)
        ):
            return False
    for line in lines:
        entity_id = line.get("entity_id")
        if entity_id is not None and entity_id not in valid_entity_ids:
            return False
    for party in output["root_cause_analysis"]["responsible_parties"]:
        party_id = party.get("party_id")
        if party_id is not None and party_id not in valid_party_ids:
            return False
    refs = output["evidence_refs"]
    if len(refs) != len(set(refs)) or not set(refs).issubset(observed_refs):
        return False
    return not (len(lines) > 10 or len(refs) > 30)


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    """Coordinate evidence agents, apply MCP policies, and verify one case output."""
    case_id = str(case.get("case_id", ""))
    observed_refs: list[str] = []
    failures: dict[str, str] = {}

    def assign(agent: str, decision: str) -> None:
        trace.emit(
            case_id=case_id,
            event_type="task_assigned",
            actor="coordinator",
            target=agent,
            decision_code=decision,
        )

    def handoff(agent: str, decision: str) -> None:
        trace.emit(
            case_id=case_id,
            event_type="handoff",
            actor=agent,
            target="coordinator",
            decision_code=decision,
        )

    async def fetch(agent: str, tool: str, **arguments: str) -> dict[str, Any] | None:
        outcome = await gateway.try_call(tool, case_id=case_id, **arguments)
        if not outcome.ok or outcome.evidence is None:
            failures[tool] = outcome.error_kind.value if outcome.error_kind else "unknown"
            return None
        evidence = outcome.evidence
        evidence_ref = evidence["evidence_ref"]
        observed_refs.append(evidence_ref)
        trace.emit(
            case_id=case_id,
            event_type="tool_result_consumed",
            actor=agent,
            tool_name=tool,
            evidence_refs=[evidence_ref],
        )
        data = evidence.get("data")
        if not isinstance(data, dict):
            failures[tool] = "invalid_data"
            return None
        return data

    raw_order_ids = case.get("referenced_order_ids")
    order_id = (
        raw_order_ids[0]
        if isinstance(raw_order_ids, list)
        and raw_order_ids
        and isinstance(raw_order_ids[0], str)
        and raw_order_ids[0]
        else None
    )

    assign("order-item-agent", "LOOKUP_ORDER_AND_ITEMS")
    order_data = (
        await fetch("order-item-agent", "get_order", order_id=order_id)
        if order_id else None
    )
    items_data = (
        await fetch("order-item-agent", "get_order_items", order_id=order_id)
        if order_id else None
    )
    handoff(
        "order-item-agent",
        "ORDER_SOURCE_UNAVAILABLE" if any(
            tool in failures for tool in ("get_order", "get_order_items")
        ) else ("NO_REFERENCED_ORDER" if order_id is None else "ORDER_LOOKUP_COMPLETE"),
    )

    assign("payment-agent", "CHECK_PAYMENTS")
    payments_data = (
        await fetch("payment-agent", "get_payments", order_id=order_id)
        if order_id else None
    )
    handoff(
        "payment-agent",
        "PAYMENT_SOURCE_UNAVAILABLE" if "get_payments" in failures
        else ("NO_REFERENCED_ORDER" if order_id is None else "PAYMENTS_CHECKED"),
    )

    assign("shipment-agent", "CHECK_SHIPMENT")
    shipment_data = (
        await fetch("shipment-agent", "get_shipment", order_id=order_id)
        if order_id else None
    )
    handoff(
        "shipment-agent",
        "SHIPMENT_SOURCE_UNAVAILABLE" if "get_shipment" in failures
        else ("NO_REFERENCED_ORDER" if order_id is None else "SHIPMENT_CHECKED"),
    )

    assign("refund-agent", "CHECK_REFUNDS")
    refunds_data = (
        await fetch("refund-agent", "get_refunds", order_id=order_id)
        if order_id else None
    )
    handoff(
        "refund-agent",
        "REFUND_SOURCE_UNAVAILABLE" if "get_refunds" in failures
        else ("NO_REFERENCED_ORDER" if order_id is None else "REFUNDS_CHECKED"),
    )

    claims = _claim_flags(case.get("customer_message"))
    order_status = (
        str(order_data.get("order_status", "")).strip().lower()
        if order_data is not None else ""
    )
    captures = _captured_payments(payments_data)
    captured_total = _payment_total(captures)
    order_total = _items_total(items_data)
    duplicates = _duplicate_captures(captures)
    payment_overcharge = (
        captured_total is not None
        and order_total is not None
        and captured_total > order_total
    )
    valid_split = (
        len(captures) > 1
        and captured_total is not None
        and order_total is not None
        and captured_total == order_total
    )
    refund_records = _refund_records(refunds_data)
    source_conflicts = _source_conflicts(order_data, shipment_data)

    topics: list[str] = []
    if claims["cancel"] or claims["unavailable"] or order_status in {"canceled", "unavailable"}:
        topics.append("refund")
    if claims["payment"] or duplicates or payment_overcharge or valid_split:
        topics.append("payments")
    if claims["late"] or claims["never_received"]:
        topics.append("late_delivery")
    if claims["refund"] or refund_records:
        topics.append("refund_sla")
    if source_conflicts:
        topics.append("data_sources")
    topic_order = ("refund", "payments", "late_delivery", "refund_sla", "data_sources")
    topics = [topic for topic in topic_order if topic in topics]

    policies: dict[str, dict[str, Any] | None] = {}
    assign("policy-agent", "SELECT_CASE_POLICIES")
    if order_id is not None:
        for topic in topics:
            before_failure_count = len(failures)
            policies[topic] = await fetch("policy-agent", "get_policy", topic=topic)
            policy_data = policies[topic]
            if policy_data is not None:
                evidence_ref = observed_refs[-1]
                trace.emit(
                    case_id=case_id,
                    event_type="policy_decided",
                    actor="policy-agent",
                    decision_code=f"POLICY_{topic.upper()}",
                    evidence_refs=[evidence_ref],
                )
            elif len(failures) == before_failure_count:
                failures[f"get_policy:{topic}"] = "invalid_data"
    handoff(
        "policy-agent",
        "POLICIES_CHECKED" if topics and not any(
            name.startswith("get_policy") for name in failures
        ) else ("POLICY_SOURCE_UNAVAILABLE" if topics else "NO_POLICY_REQUIRED"),
    )

    data_source_policy = policies.get("data_sources")
    conflicts: list[dict[str, Any]] = []
    source_priority_ok = _is_data_source_authoritative(data_source_policy)
    for conflict in source_conflicts:
        resolved = dict(conflict)
        if source_priority_ok:
            resolved["selected_source"] = "shipment"
            resolved["resolution_code"] = "CARRIER_TRACKING_AUTHORITATIVE"
        conflicts.append(resolved)

    entities = _case_entities(
        order_id, order_data, items_data, payments_data, shipment_data, refunds_data
    )
    valid_entity_ids = {
        value for values in entities.values() for value in values
    }
    valid_party_ids = set(entities["seller_ids"])
    if shipment_data is not None:
        for field in ("carrier_id", "carrier_name"):
            value = shipment_data.get(field)
            if isinstance(value, str) and value:
                valid_party_ids.add(value)
    for refund in _refund_records(refunds_data):
        refund_id = refund.get("refund_id")
        if isinstance(refund_id, str) and refund_id:
            valid_entity_ids.add(refund_id)
    refs = list(dict.fromkeys(observed_refs))[:30]
    issue = "insufficient_evidence"
    cause = "INSUFFICIENT_EVIDENCE"
    case_status = "needs_investigation"
    confidence = 0.2
    parties = _unknown_parties()
    refund_lines: list[dict[str, Any]] = []
    actions = ["ESCALATE_TO_MANUAL_REVIEW"]
    insufficient_reason = "REQUIRED_EVIDENCE_UNAVAILABLE"

    order_found = order_data is not None and order_data.get("found") is not False
    items_available = items_data is not None
    payments_available = payments_data is not None
    refunds_available = refunds_data is not None
    refund_sla_policy = policies.get("refund_sla")
    refund_policy = policies.get("refund")
    payments_policy = policies.get("payments")
    late_policy = policies.get("late_delivery")

    failed_refunds = [
        refund for refund in refund_records
        if "fail" in str(refund.get("status", "")).lower()
        or "error" in str(refund.get("status", "")).lower()
    ]
    pending_refunds = [
        refund for refund in refund_records
        if any(marker in str(refund.get("status", "")).lower()
               for marker in ("pending", "processing"))
    ]
    canceled_or_unavailable = order_status in {"canceled", "unavailable"}
    refund_issue_claim = claims["refund"] or claims["cancel"] or claims["unavailable"]

    if order_id is None:
        insufficient_reason = "NO_REFERENCED_ORDER"
    elif not order_found:
        insufficient_reason = "ORDER_NOT_FOUND"
    elif (failed_refunds or pending_refunds) and refund_issue_claim:
        if failed_refunds:
            failed_policy = _policy_value(refund_sla_policy, "failed_refund").lower()
            failed_lines: list[dict[str, Any]] = []
            for refund in failed_refunds:
                amount = _money(refund.get("amount"))
                entity_id = refund.get("refund_id") or refund.get("payment_reference")
                if amount is None or amount <= 0 or not isinstance(entity_id, str):
                    failed_lines = []
                    break
                failed_lines.append({
                    "reason_code": "FAILED_REFUND_REISSUE",
                    "amount_brl": _amount_float(amount),
                    "entity_id": entity_id,
                })
            if (
                "re-issue the full refund amount" in failed_policy
                and "payment provider failed" in failed_policy
                and failed_lines
            ):
                issue = "refund_failed"
                cause = "REFUND_PROCESSING_FAILED"
                case_status = "action_required"
                confidence = 0.92
                parties = [{"party_type": "payment_provider", "party_id": None}]
                refund_lines = failed_lines
                actions = ["REISSUE_FAILED_REFUND"]
            else:
                insufficient_reason = "FAILED_REFUND_POLICY_OR_AMOUNT_UNAVAILABLE"
        elif pending_refunds:
            pending_policy = _policy_value(refund_sla_policy, "pending_within_sla").lower()
            all_within_sla = all(
                _refund_within_sla(case, refund, refund_sla_policy) is True
                for refund in pending_refunds
            )
            if (
                "no new refund" in pending_policy
                and "inform the customer" in pending_policy
                and all_within_sla
            ):
                issue = "refund_pending"
                cause = "REFUND_WITHIN_SLA"
                case_status = "action_required"
                confidence = 0.88
                actions = ["INFORM_CUSTOMER_OF_EXPECTED_REFUND_DATE"]
            else:
                insufficient_reason = "PENDING_REFUND_SLA_UNRESOLVED"
    elif canceled_or_unavailable:
        refund_rule = _policy_value(
            refund_policy, "canceled_or_unavailable_after_payment"
        ).lower()
        if not payments_available or captured_total is None:
            insufficient_reason = "CAPTURE_TOTAL_UNAVAILABLE"
        elif captured_total > 0:
            if "refund the full amount captured" not in refund_rule:
                insufficient_reason = "FULL_CAPTURE_REFUND_POLICY_UNAVAILABLE"
            else:
                issue = (
                    "unavailable_order_paid" if order_status == "unavailable"
                    else "canceled_order_paid"
                )
                cause = (
                    "UNAVAILABLE_ORDER_PAYMENT" if order_status == "unavailable"
                    else "CANCELED_ORDER_PAYMENT"
                )
                case_status = "action_required"
                confidence = 0.9
                refund_lines = [{
                    "reason_code": "FULL_CAPTURE_REFUND",
                    "amount_brl": _amount_float(captured_total),
                    "entity_id": (
                        order_data.get("order_id")
                        if isinstance(order_data.get("order_id"), str)
                        else None
                    ),
                }]
                actions = ["ISSUE_FULL_CAPTURE_REFUND"]
        elif claims["cancel"] or claims["unavailable"] or claims["payment"] or claims["refund"]:
            issue = "unsupported_claim"
            cause = "NO_CAPTURE_FOR_CANCELED_ORDER"
            case_status = "no_action"
            confidence = 0.88
            actions = ["EXPLAIN_NO_CAPTURE_FOUND"]
        else:
            insufficient_reason = "NO_CAPTURE_AND_NO_RELEVANT_CLAIM"
    elif claims["payment"] or duplicates or payment_overcharge or valid_split:
        if not payments_available or not items_available:
            insufficient_reason = "PAYMENT_OR_ITEM_EVIDENCE_UNAVAILABLE"
        elif payments_data.get("found") is False and claims["payment"]:
            issue = "unsupported_claim"
            cause = "NO_CAPTURE_FOUND"
            case_status = "no_action"
            confidence = 0.88
            actions = ["EXPLAIN_NO_CAPTURE_FOUND"]
        elif duplicates:
            rule = _policy_value(payments_policy, "duplicate_capture").lower()
            duplicate_lines: list[dict[str, Any]] = []
            for payment in duplicates:
                amount = _money(payment.get("payment_value"))
                if amount is None or amount <= 0:
                    duplicate_lines = []
                    break
                reference = payment.get("payment_reference")
                duplicate_lines.append({
                    "reason_code": "DUPLICATE_CAPTURE",
                    "amount_brl": _amount_float(amount),
                    "entity_id": reference if isinstance(reference, str) else None,
                })
            if (
                "same authorization_id and amount" in rule
                and "refund the duplicate capture" in rule
                and duplicate_lines
            ):
                issue = "duplicate_charge"
                cause = "DUPLICATE_CAPTURE"
                case_status = "action_required"
                confidence = 0.94
                refund_lines = duplicate_lines
                actions = ["REFUND_DUPLICATE_CAPTURE"]
            else:
                insufficient_reason = "DUPLICATE_CAPTURE_POLICY_OR_AMOUNT_UNAVAILABLE"
        elif payment_overcharge and captured_total is not None and order_total is not None:
            rule = _policy_value(payments_policy, "overcharge").lower()
            difference = captured_total - order_total
            remaining = difference
            mismatch_lines: list[dict[str, Any]] = []
            for payment in sorted(captures, key=_payment_sort_key, reverse=True):
                amount = _money(payment.get("payment_value"))
                if amount is None or amount <= 0 or remaining <= 0:
                    continue
                refund_amount = min(amount, remaining)
                reference = payment.get("payment_reference")
                mismatch_lines.append({
                    "reason_code": "PAYMENT_OVERCHARGE",
                    "amount_brl": _amount_float(refund_amount),
                    "entity_id": reference if isinstance(reference, str) else None,
                })
                remaining -= refund_amount
            if (
                "captured total above items price plus freight" in rule
                and "refund the difference" in rule
                and not remaining
            ):
                issue = "payment_mismatch"
                cause = "PAYMENT_TOTAL_MISMATCH"
                case_status = "action_required"
                confidence = 0.92
                refund_lines = mismatch_lines
                actions = ["REFUND_PAYMENT_DIFFERENCE"]
            else:
                insufficient_reason = "OVERCHARGE_POLICY_OR_ALLOCATION_UNAVAILABLE"
        elif valid_split:
            rule = _policy_value(payments_policy, "split_payment").lower()
            if (
                "several captures are valid" in rule
                and "sum equals items price plus freight" in rule
            ):
                issue = "valid_split_payment"
                cause = "VALID_SPLIT_PAYMENT"
                case_status = "no_action"
                confidence = 0.9
                actions = ["EXPLAIN_VALID_SPLIT_PAYMENT"]
            else:
                insufficient_reason = "SPLIT_PAYMENT_POLICY_UNAVAILABLE"
        elif claims["payment"] and captured_total is not None and order_total is not None:
            issue = "unsupported_claim"
            cause = "PAYMENT_CLAIM_NOT_SUPPORTED"
            case_status = "no_action"
            confidence = 0.86
            actions = ["EXPLAIN_PAYMENT_EVIDENCE"]
        else:
            insufficient_reason = "PAYMENT_TOTAL_NOT_COMPARABLE"
    elif claims["late"] or claims["never_received"]:
        shipment_found = shipment_data is not None and shipment_data.get("found") is not False
        data_priority_ok = not source_conflicts or source_priority_ok
        delivered = _timestamp(
            shipment_data.get("delivered_at") if shipment_data else None
        )
        estimated = _timestamp(
            shipment_data.get("estimated_delivery_date") if shipment_data else None
        )
        if (
            not shipment_found or delivered is None or estimated is None
            or not data_priority_ok
        ):
            insufficient_reason = "DELIVERY_EVIDENCE_OR_SOURCE_PRIORITY_UNAVAILABLE"
        elif claims["never_received"]:
            issue = "unsupported_claim"
            cause = "DELIVERY_RECORD_CONTRADICTS_NONRECEIPT"
            case_status = "no_action"
            confidence = 0.9
            actions = ["EXPLAIN_DELIVERY_RECORD"]
        elif delivered.date() <= estimated.date():
            issue = "unsupported_claim"
            cause = "DELIVERY_WITHIN_PROMISED_CALENDAR_DATE"
            case_status = "no_action"
            confidence = 0.9
            actions = ["EXPLAIN_DELIVERY_DATE"]
        else:
            late_rule = _policy_value(late_policy, "compensation").lower()
            responsibility_rule = _policy_value(late_policy, "responsibility").lower()
            items = _records(items_data.get("items")) if items_data else []
            deadlines = [
                _timestamp(item.get("shipping_limit_date"))
                for item in items
                if _timestamp(item.get("shipping_limit_date")) is not None
            ]
            handed_to_carrier = _timestamp(shipment_data.get("handed_to_carrier_at"))
            freight_total = _freight_total(items_data)
            if (
                "refund the total freight_value" not in late_rule
                or not responsibility_rule
                or handed_to_carrier is None
                or not deadlines
                or freight_total is None
            ):
                insufficient_reason = "LATE_DELIVERY_POLICY_OR_HANDOFF_EVIDENCE_UNAVAILABLE"
            else:
                late_by_seller = _utc_naive(handed_to_carrier) > max(
                    _utc_naive(deadline) for deadline in deadlines
                )
                if late_by_seller and "seller" in responsibility_rule:
                    issue = "late_delivery_seller"
                    cause = "SELLER_HANDOFF_AFTER_SHIPPING_LIMIT"
                    seller_ids = entities["seller_ids"]
                    parties = [
                        {"party_type": "seller", "party_id": seller_id}
                        for seller_id in seller_ids
                    ] or [{"party_type": "seller", "party_id": None}]
                elif not late_by_seller and "logistics provider" in responsibility_rule:
                    issue = "late_delivery_logistics"
                    cause = "LOGISTICS_DELIVERY_AFTER_ESTIMATE"
                    carrier_id = (
                        shipment_data.get("carrier_id")
                        or shipment_data.get("carrier_name")
                    )
                    parties = [{
                        "party_type": "logistics_provider",
                        "party_id": carrier_id if isinstance(carrier_id, str) else None,
                    }]
                else:
                    insufficient_reason = "DELIVERY_RESPONSIBILITY_UNRESOLVED"
                if issue in {"late_delivery_seller", "late_delivery_logistics"}:
                    case_status = "action_required"
                    confidence = 0.9
                    refund_lines = [{
                        "reason_code": "LATE_DELIVERY_FREIGHT",
                        "amount_brl": _amount_float(freight_total),
                        "entity_id": (
                            order_data.get("order_id")
                            if isinstance(order_data.get("order_id"), str)
                            else None
                        ),
                    }] if freight_total > 0 else []
                    actions = ["REFUND_FREIGHT_VALUE"]
    elif (claims["cancel"] and order_status not in {"canceled", "unavailable"}) or (
        claims["unavailable"] and order_status != "unavailable"
    ):
        issue = "unsupported_claim"
        cause = "ORDER_STATUS_CONTRADICTS_CLAIM"
        case_status = "no_action"
        confidence = 0.9
        actions = ["EXPLAIN_ORDER_STATUS"]
    elif claims["refund"]:
        if refunds_available and refund_records and all(
            any(marker in str(refund.get("status", "")).lower()
                for marker in ("completed", "processed", "refunded"))
            for refund in refund_records
        ):
            issue = "unsupported_claim"
            cause = "REFUND_RECORD_SHOWS_COMPLETION"
            case_status = "no_action"
            confidence = 0.88
            actions = ["EXPLAIN_REFUND_STATUS"]
        else:
            insufficient_reason = "REFUND_STATUS_NOT_ESTABLISHED"

    assign("verifier", "VERIFY_OUTPUT_AND_PROVENANCE")
    output = (
        _insufficient(case_id, insufficient_reason, refs, entities, conflicts)
        if issue == "insufficient_evidence"
        else _answer(
            case_id,
            issue,
            case_status,
            confidence,
            cause,
            parties,
            refs,
            entities,
            conflicts,
            refund_lines,
            actions,
        )
    )
    verified = _verified(
        output,
        case_id,
        set(observed_refs),
        entities,
        valid_entity_ids,
        valid_party_ids,
    )
    if not verified:
        output = _insufficient(
            case_id,
            "VERIFIER_INVARIANT_FAILURE",
            refs,
            entities,
            conflicts,
        )
    trace.emit(
        case_id=case_id,
        event_type="verification_completed",
        actor="verifier",
        decision_code="PASS" if verified else "DOWNGRADED_TO_INSUFFICIENT_EVIDENCE",
        evidence_refs=output["evidence_refs"][:20],
        attributes={"evidence_count": len(output["evidence_refs"]), "fallback": not verified},
    )
    return output
