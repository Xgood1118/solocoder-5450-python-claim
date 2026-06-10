from flask import Blueprint, request, jsonify
import requests as http_requests
from .store import (
    cases, payout_records, CaseLock, gen_id, now_iso,
    require_fields, STATE_TIMESTAMP_FIELDS,
)


payout_bp = Blueprint("payout", __name__, url_prefix="/api")

_seen_serial_numbers = {}


@payout_bp.route("/cases/<case_id>/payout", methods=["POST"])
def initiate_payout(case_id):
    data = request.get_json() or {}
    err = require_fields(data, ["amount", "bank_account", "account_name", "bank_name"])
    if err:
        return jsonify({"error": err}), 400

    with CaseLock(case_id):
        case = cases.get(case_id)
        if not case:
            return jsonify({"error": "Case not found"}), 404
        if case["status"] != "approved":
            return jsonify({"error": f"Cannot payout from status: {case['status']}"}), 400

        pid = gen_id("PAY")
        payout = {
            "payout_id": pid,
            "case_id": case_id,
            "amount": float(data["amount"]),
            "bank_account": data["bank_account"],
            "account_name": data["account_name"],
            "bank_name": data["bank_name"],
            "serial_number": data.get("serial_number", ""),
            "status": "pending",
            "initiated_at": now_iso(),
            "paid_at": None,
            "failed_at": None,
            "fail_reason": None,
            "callback_received": False,
        }
        payout_records.setdefault(case_id, {})[pid] = payout

    return jsonify(payout), 201


@payout_bp.route("/payout/callback", methods=["POST"])
def payout_callback():
    data = request.get_json() or {}
    err = require_fields(data, ["serial_number", "payout_id", "status"])
    if err:
        return jsonify({"error": err}), 400

    serial = data["serial_number"]
    payout_id = data["payout_id"]

    if serial in _seen_serial_numbers:
        payout_id_prev = _seen_serial_numbers[serial]
        for case_id, pays in payout_records.items():
            if payout_id_prev in pays:
                return jsonify({
                    "duplicate": True,
                    "payout_id": payout_id_prev,
                    "status": pays[payout_id_prev]["status"],
                    "message": "Duplicate callback ignored (idempotent)",
                })
        return jsonify({"duplicate": True, "message": "Duplicate callback ignored"}), 200

    case_id = None
    for cid, pays in payout_records.items():
        if payout_id in pays:
            case_id = cid
            break
    if not case_id:
        return jsonify({"error": "Payout not found"}), 404

    with CaseLock(case_id):
        payout = payout_records[case_id][payout_id]
        if payout["callback_received"]:
            return jsonify({
                "duplicate": True,
                "payout_id": payout_id,
                "status": payout["status"],
                "message": "Callback already processed",
            })

        _seen_serial_numbers[serial] = payout_id
        payout["callback_received"] = True
        payout["serial_number"] = serial

        if data["status"] == "success":
            payout["status"] = "paid"
            payout["paid_at"] = now_iso()

            case = cases[case_id]
            case["status"] = "paid"
            case["paid_at"] = now_iso()

        elif data["status"] == "failed":
            payout["status"] = "failed"
            payout["failed_at"] = now_iso()
            payout["fail_reason"] = data.get("reason", "unknown")

        else:
            payout["status"] = data["status"]

    return jsonify({
        "payout_id": payout_id,
        "status": payout["status"],
        "processed": True,
    })


@payout_bp.route("/cases/<case_id>/payout/reconcile", methods=["POST"])
def reconcile_payout(case_id):
    data = request.get_json() or {}
    err = require_fields(data, ["payout_id", "reconcile_result"])
    if err:
        return jsonify({"error": err}), 400

    payout_id = data["payout_id"]
    with CaseLock(case_id):
        if payout_id not in payout_records.get(case_id, {}):
            return jsonify({"error": "Payout not found"}), 404
        payout = payout_records[case_id][payout_id]

        if payout["status"] not in ("pending", "timeout"):
            return jsonify({"error": f"Cannot reconcile status: {payout['status']}"}), 400

        result = data["reconcile_result"]
        if result == "success":
            payout["status"] = "paid"
            payout["paid_at"] = now_iso()
            case = cases[case_id]
            case["status"] = "paid"
            case["paid_at"] = now_iso()
        elif result == "failed":
            payout["status"] = "failed"
            payout["failed_at"] = now_iso()
            payout["fail_reason"] = data.get("reason", "reconcile_failed")
        else:
            return jsonify({"error": "Invalid reconcile_result, must be 'success' or 'failed'"}), 400

    return jsonify({
        "payout_id": payout_id,
        "status": payout["status"],
        "reconciled": True,
    })


@payout_bp.route("/cases/<case_id>/payout", methods=["GET"])
def list_payouts(case_id):
    items = list(payout_records.get(case_id, {}).values())
    return jsonify({"count": len(items), "items": items})


@payout_bp.route("/payout/<payout_id>", methods=["GET"])
def get_payout(payout_id):
    for cid, pays in payout_records.items():
        if payout_id in pays:
            return jsonify(pays[payout_id])
    return jsonify({"error": "Payout not found"}), 404


@payout_bp.route("/cases/<case_id>/payout/external-call", methods=["POST"])
def call_external_payment_api(case_id):
    data = request.get_json() or {}
    err = require_fields(data, ["payout_id", "api_url"])
    if err:
        return jsonify({"error": err}), 400

    payout_id = data["payout_id"]
    with CaseLock(case_id):
        if payout_id not in payout_records.get(case_id, {}):
            return jsonify({"error": "Payout not found"}), 404
        payout = payout_records[case_id][payout_id]

        try:
            resp = http_requests.post(
                data["api_url"],
                json={
                    "serial_number": payout_id,
                    "amount": payout["amount"],
                    "bank_account": payout["bank_account"],
                    "account_name": payout["account_name"],
                    "bank_name": payout["bank_name"],
                },
                timeout=5,
            )
            result = resp.json()
            if result.get("status") == "success":
                payout["status"] = "paid"
                payout["paid_at"] = now_iso()
                case = cases[case_id]
                case["status"] = "paid"
                case["paid_at"] = now_iso()
            else:
                payout["status"] = "failed"
                payout["fail_reason"] = result.get("message", "unknown")
        except http_requests.exceptions.Timeout:
            payout["status"] = "timeout"
            return jsonify({
                "status": "timeout",
                "message": "Payment API timed out, please use reconcile to verify",
                "action": "call /cases/<case_id>/payout/reconcile after checking with bank",
            }), 202
        except Exception as e:
            payout["status"] = "failed"
            payout["fail_reason"] = str(e)

    return jsonify({"payout_id": payout_id, "status": payout["status"]})
