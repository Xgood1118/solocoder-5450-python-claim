from flask import Blueprint, request, jsonify
from datetime import timedelta
from .store import (
    cases, doc_records, survey_records, CaseLock,
    parse_dt, days_between, haversine_km, now_iso,
    require_fields, fraud_flags,
)


fraud_bp = Blueprint("fraud", __name__, url_prefix="/api/fraud")

_seen_invoice_numbers = {}


def run_all_rules(case_id):
    case = cases.get(case_id)
    if not case:
        return []

    flags = []

    f1 = rule_frequent_claims(case)
    if f1:
        flags.append(f1)

    f2 = rule_gps_mismatch(case)
    if f2:
        flags.append(f2)

    f3 = rule_policy_waiting_period(case)
    if f3:
        flags.append(f3)

    f4 = rule_near_sum_insured(case)
    if f4:
        flags.append(f4)

    f5 = rule_duplicate_invoice(case)
    if f5:
        flags.append(f5)

    return flags


def rule_frequent_claims(case):
    insured_id = case["insured_id_card"]
    incident_time = parse_dt(case["incident_time"])

    count = 0
    for c in cases.values():
        if c["insured_id_card"] != insured_id:
            continue
        if c["case_id"] == case["case_id"]:
            continue
        other_time = parse_dt(c["incident_time"])
        if abs((other_time - incident_time).days) <= 90:
            count += 1

    if count >= 2:
        return {
            "rule_id": "FREQ_CLAIMS_90D",
            "severity": "red",
            "description": f"同一被保人 90 天内出险 {count + 1} 次（含本次）",
        }
    return None


def rule_gps_mismatch(case):
    if case.get("incident_lat") is None or case.get("incident_lng") is None:
        return None

    for srv in survey_records.get(case["case_id"], {}).values():
        if srv.get("gps_lat") is not None and srv.get("gps_lng") is not None:
            dist = haversine_km(
                float(case["incident_lat"]), float(case["incident_lng"]),
                float(srv["gps_lat"]), float(srv["gps_lng"]),
            )
            if dist > 50:
                return {
                    "rule_id": "GPS_MISMATCH_50KM",
                    "severity": "red",
                    "description": f"查勘 GPS 坐标与报案地点距离 {dist:.1f} 公里（超 50 公里）",
                }

    for doc in doc_records.get(case["case_id"], {}).values():
        if doc.get("exif_gps_lat") is not None and doc.get("exif_gps_lng") is not None:
            dist = haversine_km(
                float(case["incident_lat"]), float(case["incident_lng"]),
                float(doc["exif_gps_lat"]), float(doc["exif_gps_lng"]),
            )
            if dist > 50:
                return {
                    "rule_id": "EXIF_GPS_MISMATCH_50KM",
                    "severity": "red",
                    "description": f"单证 EXIF GPS 与报案地点距离 {dist:.1f} 公里（超 50 公里）",
                }

    return None


def rule_policy_waiting_period(case):
    if not case.get("policy_effective_date"):
        return None
    try:
        effective = parse_dt(case["policy_effective_date"])
        incident = parse_dt(case["incident_time"])
        days = (incident - effective).days
        if 0 <= days <= 90:
            return {
                "rule_id": "SHORT_WAITING_PERIOD",
                "severity": "yellow",
                "description": f"出险距保单生效仅 {days} 天（≤ 90 天等待期内）",
            }
    except Exception:
        pass
    return None


def rule_near_sum_insured(case):
    if case.get("claim_amount", 0) <= 0 or case.get("insured_amount", 0) <= 0:
        return None
    ratio = case["claim_amount"] / case["insured_amount"]
    if ratio >= 0.8:
        return {
            "rule_id": "NEAR_SUM_INSURED",
            "severity": "yellow",
            "description": f"赔款金额占保额 {ratio*100:.1f}%（≥ 80%）",
        }
    return None


def rule_duplicate_invoice(case):
    flagged = []
    for doc in doc_records.get(case["case_id"], {}).values():
        inv = doc.get("invoice_no")
        if not inv:
            continue
        if inv in _seen_invoice_numbers and _seen_invoice_numbers[inv] != case["case_id"]:
            flagged.append(inv)
        _seen_invoice_numbers[inv] = case["case_id"]

    if flagged:
        return {
            "rule_id": "DUPLICATE_INVOICE",
            "severity": "blacklist",
            "description": f"重复医疗发票号: {', '.join(flagged)}（疑似黄牛/造假）",
        }
    return None


@fraud_bp.route("/scan/<case_id>", methods=["POST"])
def scan_case(case_id):
    case = cases.get(case_id)
    if not case:
        return jsonify({"error": "Case not found"}), 404

    with CaseLock(case_id):
        flags = run_all_rules(case_id)
        case["fraud_flags"] = flags
        if flags:
            max_sev = max(f["severity"] for f in flags)
            if max_sev == "blacklist":
                case["fraud_status"] = "blacklist"
            elif max_sev == "red":
                case["fraud_status"] = "red"
            elif max_sev == "yellow":
                case["fraud_status"] = "yellow"
            else:
                case["fraud_status"] = "flagged"
        else:
            case["fraud_status"] = "none"

    return jsonify({
        "case_id": case_id,
        "fraud_status": case["fraud_status"],
        "flags": flags,
        "should_investigate": len(flags) > 0,
    })


@fraud_bp.route("/<case_id>/mark", methods=["POST"])
def mark_fraud(case_id):
    data = request.get_json() or {}
    err = require_fields(data, ["result", "investigator"])
    if err:
        return jsonify({"error": err}), 400

    result = data["result"]
    if result not in ("confirmed", "cleared"):
        return jsonify({"error": "result must be 'confirmed' or 'cleared'"}), 400

    with CaseLock(case_id):
        case = cases.get(case_id)
        if not case:
            return jsonify({"error": "Case not found"}), 404

        case["fraud_status"] = "confirmed" if result == "confirmed" else "cleared"
        case["fraud_final_result"] = result
        case["fraud_investigator"] = data["investigator"]
        case["fraud_note"] = data.get("note", "")
        case["fraud_decided_at"] = now_iso()

    return jsonify({
        "case_id": case_id,
        "fraud_status": case["fraud_status"],
        "result": result,
    })


@fraud_bp.route("/flags", methods=["GET"])
def list_flagged_cases():
    severity = request.args.get("severity")
    flagged = []
    for c in cases.values():
        if c.get("fraud_status") in ("none", "cleared"):
            continue
        if severity and c.get("fraud_status") != severity:
            continue
        flagged.append({
            "case_id": c["case_id"],
            "insurance_type": c["insurance_type"],
            "insured_name": c["insured_name"],
            "fraud_status": c.get("fraud_status"),
            "flags": c.get("fraud_flags", []),
            "claim_amount": c.get("claim_amount", 0),
        })
    return jsonify({"count": len(flagged), "items": flagged})
