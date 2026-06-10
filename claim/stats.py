import math
from flask import Blueprint, request, jsonify
from datetime import datetime
from .store import (
    cases, complaint_records, subrogation_records,
    parse_dt, days_between,
)


stats_bp = Blueprint("stats", __name__, url_prefix="/api/stats")


def _filter_cases_by_period(case_list, period, period_value):
    if not period or not period_value:
        return case_list
    result = []
    for c in case_list:
        dt = parse_dt(c["reported_at"])
        if period == "month":
            if dt.strftime("%Y-%m") == period_value:
                result.append(c)
        elif period == "quarter":
            parts = period_value.split("-Q")
            if len(parts) == 2:
                year = int(parts[0])
                q = int(parts[1])
                if dt.year == year and math.ceil(dt.month / 3) == q:
                    result.append(c)
    return result


def _median(values):
    if not values:
        return 0
    s = sorted(values)
    n = len(s)
    if n % 2 == 0:
        return (s[n // 2 - 1] + s[n // 2]) / 2
    return s[n // 2]


def _mean(values):
    if not values:
        return 0
    return sum(values) / len(values)


def _insurance_category(ins_type):
    if ins_type.startswith("auto"):
        return "auto"
    if ins_type.startswith("property"):
        return "property"
    if ins_type.startswith("personal"):
        return "personal"
    if ins_type.startswith("liability"):
        return "liability"
    return "other"


@stats_bp.route("/processing-time", methods=["GET"])
def processing_time_stats():
    period = request.args.get("period")
    period_value = request.args.get("period_value")
    by_insurance = request.args.get("by_insurance", "false").lower() == "true"

    closed_cases = [c for c in cases.values() if c["status"] == "closed" and c.get("filed_at") and c.get("paid_at")]
    closed_cases = _filter_cases_by_period(closed_cases, period, period_value)

    if not by_insurance:
        durations = [days_between(c["filed_at"], c["paid_at"]) for c in closed_cases]
        return jsonify({
            "total_closed_cases": len(closed_cases),
            "median_days": _median(durations),
            "mean_days": round(_mean(durations), 2),
            "min_days": min(durations) if durations else 0,
            "max_days": max(durations) if durations else 0,
        })

    by_type = {}
    for c in closed_cases:
        cat = _insurance_category(c["insurance_type"])
        if cat not in by_type:
            by_type[cat] = []
        by_type[cat].append(days_between(c["filed_at"], c["paid_at"]))

    result = {}
    for cat, durs in by_type.items():
        result[cat] = {
            "case_count": len(durs),
            "median_days": _median(durs),
            "mean_days": round(_mean(durs), 2),
            "min_days": min(durs),
            "max_days": max(durs),
        }
    return jsonify(result)


@stats_bp.route("/loss-ratio", methods=["GET"])
def loss_ratio_stats():
    period = request.args.get("period")
    period_value = request.args.get("period_value")
    premium_income = float(request.args.get("premium_income", 0))

    paid_cases = [c for c in cases.values() if c["status"] in ("paid", "closed") and c.get("claim_amount", 0) > 0]
    paid_cases = _filter_cases_by_period(paid_cases, period, period_value)

    total_claim = sum(c["claim_amount"] for c in paid_cases)
    ratio = (total_claim / premium_income * 100) if premium_income > 0 else 0

    by_type = {}
    for c in paid_cases:
        cat = _insurance_category(c["insurance_type"])
        if cat not in by_type:
            by_type[cat] = {"count": 0, "total_claim": 0}
        by_type[cat]["count"] += 1
        by_type[cat]["total_claim"] += c["claim_amount"]

    return jsonify({
        "total_claim_amount": total_claim,
        "premium_income": premium_income,
        "loss_ratio_pct": round(ratio, 2),
        "paid_case_count": len(paid_cases),
        "by_insurance_type": by_type,
    })


@stats_bp.route("/fraud", methods=["GET"])
def fraud_stats():
    period = request.args.get("period")
    period_value = request.args.get("period_value")

    all_cases = list(cases.values())
    all_cases = _filter_cases_by_period(all_cases, period, period_value)

    flagged_cases = [c for c in all_cases if c.get("fraud_status") not in ("none", None)]
    confirmed_cases = [c for c in all_cases if c.get("fraud_status") == "confirmed"]
    cleared_cases = [c for c in all_cases if c.get("fraud_status") == "cleared"]

    hit_rate = (len(confirmed_cases) / len(flagged_cases) * 100) if len(flagged_cases) > 0 else 0

    by_rule = {}
    for c in flagged_cases:
        for flag in c.get("fraud_flags", []):
            rid = flag["rule_id"]
            if rid not in by_rule:
                by_rule[rid] = {"hit_count": 0, "severity": flag["severity"]}
            by_rule[rid]["hit_count"] += 1

    return jsonify({
        "total_cases": len(all_cases),
        "flagged_cases": len(flagged_cases),
        "confirmed_cases": len(confirmed_cases),
        "cleared_cases": len(cleared_cases),
        "pending_cases": len(flagged_cases) - len(confirmed_cases) - len(cleared_cases),
        "fraud_hit_rate_pct": round(hit_rate, 2),
        "by_rule": by_rule,
    })


@stats_bp.route("/recovery", methods=["GET"])
def recovery_stats():
    total = len(subrogation_records)
    total_amount = sum(r["recovery_amount"] for r in subrogation_records.values())
    recovered_amount = sum(r["recovered_amount"] for r in subrogation_records.values())

    fully_recovered = sum(1 for r in subrogation_records.values() if r.get("result") == "fully_recovered")
    partial_recovered = sum(1 for r in subrogation_records.values() if r.get("result") == "partial_recovered")
    unrecovered = sum(1 for r in subrogation_records.values() if r.get("result") == "unrecovered")
    litigation = sum(1 for r in subrogation_records.values() if r.get("result") == "litigation")

    success_rate = (recovered_amount / total_amount * 100) if total_amount > 0 else 0
    closure_rate = ((fully_recovered + partial_recovered + unrecovered) / total * 100) if total > 0 else 0

    return jsonify({
        "total_subrogation_cases": total,
        "total_recovery_amount": total_amount,
        "total_recovered_amount": recovered_amount,
        "fully_recovered": fully_recovered,
        "partial_recovered": partial_recovered,
        "unrecovered": unrecovered,
        "litigation": litigation,
        "recovery_success_rate_pct": round(success_rate, 2),
        "closure_rate_pct": round(closure_rate, 2),
    })


@stats_bp.route("/complaints", methods=["GET"])
def complaint_stats():
    total = len(complaint_records)
    by_reason = {}
    for c in complaint_records.values():
        r = c.get("reason", "unknown")
        if r not in by_reason:
            by_reason[r] = 0
        by_reason[r] += 1

    return jsonify({
        "total_complaints": total,
        "by_reason": by_reason,
    })


@stats_bp.route("/overview", methods=["GET"])
def overview_stats():
    total = len(cases)
    by_status = {}
    for c in cases.values():
        s = c["status"]
        if s not in by_status:
            by_status[s] = 0
        by_status[s] += 1

    by_type = {}
    for c in cases.values():
        t = c["insurance_type"]
        if t not in by_type:
            by_type[t] = 0
        by_type[t] += 1

    total_claim = sum(c["claim_amount"] for c in cases.values() if c["status"] in ("paid", "closed"))

    return jsonify({
        "total_cases": total,
        "by_status": by_status,
        "by_insurance_type": by_type,
        "total_claim_amount_paid": total_claim,
        "total_complaints": len(complaint_records),
        "total_subrogation": len(subrogation_records),
    })
