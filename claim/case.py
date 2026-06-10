from flask import Blueprint, request, jsonify
from .store import (
    cases, CaseLock, gen_case_id, gen_id, now_iso,
    require_fields, can_transition, next_state, STATES,
    STATE_TIMESTAMP_FIELDS, insurance_type_deadline_days,
    approval_level, complaint_records, green_channel_approvals,
)
from datetime import timedelta


case_bp = Blueprint("case", __name__, url_prefix="/api/cases")


@case_bp.route("", methods=["POST"])
def report_case():
    data = request.get_json() or {}
    err = require_fields(data, ["insurance_type", "policy_number", "insured_name",
                                 "insured_id_card", "incident_time", "incident_location",
                                 "incident_description", "contact_phone", "insured_amount"])
    if err:
        return jsonify({"error": err}), 400

    case_id = gen_case_id()
    now = now_iso()
    case = {
        "case_id": case_id,
        "insurance_type": data["insurance_type"],
        "policy_number": data["policy_number"],
        "policy_effective_date": data.get("policy_effective_date"),
        "insured_name": data["insured_name"],
        "insured_id_card": data["insured_id_card"],
        "incident_time": data["incident_time"],
        "incident_location": data["incident_location"],
        "incident_lat": data.get("incident_lat"),
        "incident_lng": data.get("incident_lng"),
        "incident_description": data["incident_description"],
        "contact_phone": data["contact_phone"],
        "insured_amount": float(data["insured_amount"]),
        "status": "reported",
        "reported_at": now,
        "filed_at": None,
        "surveyor": None,
        "surveyed_at": None,
        "docs_collected_at": None,
        "investigated_at": None,
        "investigation_result": None,
        "calculated_at": None,
        "claim_amount": 0,
        "approved_at": None,
        "approval_level": None,
        "approver": None,
        "paid_at": None,
        "closed_at": None,
        "deadline_days": insurance_type_deadline_days(data["insurance_type"]),
        "fraud_flags": [],
        "fraud_status": "none",
        "green_channel": False,
        "skip_steps": [],
    }
    with CaseLock(case_id):
        cases[case_id] = case
    return jsonify(case), 201


@case_bp.route("/<case_id>", methods=["GET"])
def get_case(case_id):
    case = cases.get(case_id)
    if not case:
        return jsonify({"error": "Case not found"}), 404
    return jsonify(case)


@case_bp.route("", methods=["GET"])
def list_cases():
    status = request.args.get("status")
    insurance_type = request.args.get("insurance_type")
    result = []
    for c in cases.values():
        if status and c["status"] != status:
            continue
        if insurance_type and c["insurance_type"] != insurance_type:
            continue
        result.append(c)
    return jsonify({"count": len(result), "items": result})


@case_bp.route("/<case_id>/file", methods=["POST"])
def file_case(case_id):
    data = request.get_json() or {}
    err = require_fields(data, ["surveyor"])
    if err:
        return jsonify({"error": err}), 400

    with CaseLock(case_id):
        case = cases.get(case_id)
        if not case:
            return jsonify({"error": "Case not found"}), 404
        if not can_transition(case["status"], "filed"):
            return jsonify({"error": f"Cannot file from status: {case['status']}"}), 400
        case["status"] = "filed"
        case["filed_at"] = now_iso()
        case["surveyor"] = data["surveyor"]
    return jsonify(case)


def _advance_state(case, target_state, extra_fields=None, allow_skip=False):
    if not allow_skip and not can_transition(case["status"], target_state):
        return None, f"Cannot transition from {case['status']} to {target_state}"
    case["status"] = target_state
    ts_field = STATE_TIMESTAMP_FIELDS.get(target_state)
    if ts_field:
        case[ts_field] = now_iso()
    if extra_fields:
        case.update(extra_fields)
    return case, None


@case_bp.route("/<case_id>/survey", methods=["POST"])
def survey_case(case_id):
    data = request.get_json() or {}
    with CaseLock(case_id):
        case = cases.get(case_id)
        if not case:
            return jsonify({"error": "Case not found"}), 404
        if not can_transition(case["status"], "surveyed"):
            return jsonify({"error": f"Cannot survey from status: {case['status']}"}), 400
        case["status"] = "surveyed"
        case["surveyed_at"] = now_iso()
        if "survey_note" in data:
            case["survey_note"] = data["survey_note"]
    return jsonify(case)


@case_bp.route("/<case_id>/docs-done", methods=["POST"])
def docs_done(case_id):
    with CaseLock(case_id):
        case = cases.get(case_id)
        if not case:
            return jsonify({"error": "Case not found"}), 404
        if not can_transition(case["status"], "docs_collected"):
            return jsonify({"error": f"Cannot mark docs done from status: {case['status']}"}), 400
        case["status"] = "docs_collected"
        case["docs_collected_at"] = now_iso()
    return jsonify(case)


@case_bp.route("/<case_id>/investigate", methods=["POST"])
def investigate_case(case_id):
    data = request.get_json() or {}
    with CaseLock(case_id):
        case = cases.get(case_id)
        if not case:
            return jsonify({"error": "Case not found"}), 404
        if case["status"] not in ("docs_collected", "calculated"):
            return jsonify({"error": f"Cannot investigate from status: {case['status']}"}), 400
        case["status"] = "investigated"
        case["investigated_at"] = now_iso()
        case["investigation_result"] = data.get("result", "pending")
        if "investigation_note" in data:
            case["investigation_note"] = data["investigation_note"]
    return jsonify(case)


@case_bp.route("/<case_id>/calculate", methods=["POST"])
def calculate_case(case_id):
    data = request.get_json() or {}
    err = require_fields(data, ["claim_amount"])
    if err:
        return jsonify({"error": err}), 400

    with CaseLock(case_id):
        case = cases.get(case_id)
        if not case:
            return jsonify({"error": "Case not found"}), 404
        if case["status"] not in ("docs_collected", "investigated"):
            return jsonify({"error": f"Cannot calculate from status: {case['status']}"}), 400
        case["status"] = "calculated"
        case["calculated_at"] = now_iso()
        case["claim_amount"] = float(data["claim_amount"])
        case["approval_level"] = approval_level(case["claim_amount"])
    return jsonify(case)


@case_bp.route("/<case_id>/approve", methods=["POST"])
def approve_case(case_id):
    data = request.get_json() or {}
    err = require_fields(data, ["approver", "approver_role"])
    if err:
        return jsonify({"error": err}), 400

    with CaseLock(case_id):
        case = cases.get(case_id)
        if not case:
            return jsonify({"error": "Case not found"}), 404
        if case["status"] != "calculated":
            return jsonify({"error": f"Cannot approve from status: {case['status']}"}), 400
        required_level = case["approval_level"]
        role = data["approver_role"]
        role_levels = {
            "branch_manager": "branch_manager",
            "branch_gm": "branch_gm",
            "hq_underwriter": "hq_underwriter",
        }
        role_order = ["branch_manager", "branch_gm", "hq_underwriter"]
        if role not in role_levels:
            return jsonify({"error": "Invalid approver_role"}), 400
        if role_order.index(role_levels[role]) < role_order.index(required_level):
            return jsonify({
                "error": f"Insufficient approval level. Required: {required_level}"
            }), 403
        case["status"] = "approved"
        case["approved_at"] = now_iso()
        case["approver"] = data["approver"]
    return jsonify(case)


@case_bp.route("/<case_id>/close", methods=["POST"])
def close_case(case_id):
    with CaseLock(case_id):
        case = cases.get(case_id)
        if not case:
            return jsonify({"error": "Case not found"}), 404
        if case["status"] != "paid":
            return jsonify({"error": f"Cannot close from status: {case['status']}"}), 400
        case["status"] = "closed"
        case["closed_at"] = now_iso()
    return jsonify(case)


@case_bp.route("/<case_id>/complaint", methods=["POST"])
def file_complaint(case_id):
    data = request.get_json() or {}
    case = cases.get(case_id)
    if not case:
        return jsonify({"error": "Case not found"}), 404
    cid = gen_id("CMP")
    complaint = {
        "complaint_id": cid,
        "case_id": case_id,
        "reason": data.get("reason", "timeout"),
        "description": data.get("description", ""),
        "filed_at": now_iso(),
        "status": "open",
    }
    complaint_records[cid] = complaint
    return jsonify(complaint), 201


@case_bp.route("/<case_id>/green-channel", methods=["POST"])
def apply_green_channel(case_id):
    data = request.get_json() or {}
    err = require_fields(data, ["requester", "target_state", "reason"])
    if err:
        return jsonify({"error": err}), 400

    with CaseLock(case_id):
        case = cases.get(case_id)
        if not case:
            return jsonify({"error": "Case not found"}), 404
        if data["target_state"] not in STATES:
            return jsonify({"error": "Invalid target_state"}), 400
        if STATES.index(data["target_state"]) <= STATES.index(case["status"]):
            return jsonify({"error": "target_state must be after current state"}), 400

        appr_id = gen_id("GRN")
        approval = {
            "approval_id": appr_id,
            "case_id": case_id,
            "requester": data["requester"],
            "from_state": case["status"],
            "to_state": data["target_state"],
            "reason": data["reason"],
            "approved": False,
            "approver": None,
            "created_at": now_iso(),
            "approved_at": None,
        }
        green_channel_approvals[appr_id] = approval
    return jsonify({"approval_id": appr_id, "status": "pending"}), 201


@case_bp.route("/green-channel/<approval_id>/approve", methods=["POST"])
def approve_green_channel(approval_id):
    data = request.get_json() or {}
    err = require_fields(data, ["approver"])
    if err:
        return jsonify({"error": err}), 400

    appr = green_channel_approvals.get(approval_id)
    if not appr:
        return jsonify({"error": "Approval not found"}), 404
    if appr["approved"]:
        return jsonify({"error": "Already approved"}), 400

    case_id = appr["case_id"]
    with CaseLock(case_id):
        case = cases.get(case_id)
        if not case:
            return jsonify({"error": "Case not found"}), 404
        appr["approved"] = True
        appr["approver"] = data["approver"]
        appr["approved_at"] = now_iso()
        case["green_channel"] = True

        skip_steps = []
        start_idx = STATES.index(case["status"])
        end_idx = STATES.index(appr["to_state"])
        for i in range(start_idx + 1, end_idx):
            skip_steps.append(STATES[i])
            ts_field = STATE_TIMESTAMP_FIELDS[STATES[i]]
            case[ts_field] = now_iso()
        case["skip_steps"] = skip_steps

        case["status"] = appr["to_state"]
        ts_field = STATE_TIMESTAMP_FIELDS.get(appr["to_state"])
        if ts_field:
            case[ts_field] = now_iso()

    return jsonify({"approved": True, "case_status": case["status"]})


@case_bp.route("/green-channel", methods=["GET"])
def list_green_channel():
    return jsonify({"count": len(green_channel_approvals), "items": list(green_channel_approvals.values())})
