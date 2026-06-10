from flask import Blueprint, request, jsonify
from .store import cases, subrogation_records, CaseLock, gen_id, now_iso, require_fields


subrogation_bp = Blueprint("subrogation", __name__, url_prefix="/api/subrogation")


@subrogation_bp.route("", methods=["POST"])
def create_subrogation():
    data = request.get_json() or {}
    err = require_fields(data, ["case_id", "third_party_name", "third_party_type",
                                 "recovery_amount"])
    if err:
        return jsonify({"error": err}), 400

    case_id = data["case_id"]
    with CaseLock(case_id):
        case = cases.get(case_id)
        if not case:
            return jsonify({"error": "Case not found"}), 404
        if case["status"] != "paid":
            return jsonify({"error": "Subrogation only after payout"}), 400

        sid = gen_id("SUB")
        record = {
            "subrogation_id": sid,
            "case_id": case_id,
            "third_party_name": data["third_party_name"],
            "third_party_type": data["third_party_type"],
            "third_party_contact": data.get("third_party_contact", ""),
            "recovery_amount": float(data["recovery_amount"]),
            "recovered_amount": 0,
            "status": "pending",
            "result": None,
            "note": data.get("note", ""),
            "created_at": now_iso(),
            "closed_at": None,
        }
        subrogation_records[sid] = record
    return jsonify(record), 201


@subrogation_bp.route("/<subrogation_id>", methods=["GET"])
def get_subrogation(subrogation_id):
    rec = subrogation_records.get(subrogation_id)
    if not rec:
        return jsonify({"error": "Not found"}), 404
    return jsonify(rec)


@subrogation_bp.route("", methods=["GET"])
def list_subrogation():
    status = request.args.get("status")
    result = []
    for r in subrogation_records.values():
        if status and r["status"] != status:
            continue
        result.append(r)
    return jsonify({"count": len(result), "items": result})


@subrogation_bp.route("/<subrogation_id>/update", methods=["POST"])
def update_subrogation(subrogation_id):
    data = request.get_json() or {}
    rec = subrogation_records.get(subrogation_id)
    if not rec:
        return jsonify({"error": "Not found"}), 404

    case_id = rec["case_id"]
    with CaseLock(case_id):
        if "recovered_amount" in data:
            rec["recovered_amount"] = float(data["recovered_amount"])
        if "status" in data:
            rec["status"] = data["status"]
        if "result" in data:
            rec["result"] = data["result"]
            if data["result"] in ("fully_recovered", "partial_recovered", "unrecovered", "litigation"):
                rec["closed_at"] = now_iso()
        if "note" in data:
            rec["note"] = data["note"]
    return jsonify(rec)


@subrogation_bp.route("/stats", methods=["GET"])
def subrogation_stats():
    total = len(subrogation_records)
    total_amount = sum(r["recovery_amount"] for r in subrogation_records.values())
    recovered_amount = sum(r["recovered_amount"] for r in subrogation_records.values())

    by_result = {}
    for r in subrogation_records.values():
        key = r["result"] or "pending"
        if key not in by_result:
            by_result[key] = {"count": 0, "recovery_amount": 0, "recovered_amount": 0}
        by_result[key]["count"] += 1
        by_result[key]["recovery_amount"] += r["recovery_amount"]
        by_result[key]["recovered_amount"] += r["recovered_amount"]

    success_rate = (recovered_amount / total_amount * 100) if total_amount > 0 else 0

    return jsonify({
        "total_count": total,
        "total_recovery_amount": total_amount,
        "total_recovered_amount": recovered_amount,
        "recovery_success_rate_pct": round(success_rate, 2),
        "by_result": by_result,
    })
