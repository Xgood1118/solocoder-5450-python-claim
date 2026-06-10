from flask import Blueprint, request, jsonify
from .store import (
    cases, doc_records, CaseLock, gen_id, now_iso,
    require_fields, required_docs_for,
)


doc_bp = Blueprint("doc", __name__, url_prefix="/api/cases/<case_id>/docs")


@doc_bp.route("/requirements", methods=["GET"])
def get_doc_requirements(case_id):
    case = cases.get(case_id)
    if not case:
        return jsonify({"error": "Case not found"}), 404
    reqs = required_docs_for(case["insurance_type"])
    existing = list(doc_records.get(case_id, {}).values())
    uploaded_types = set(d["doc_type"] for d in existing if d["status"] != "revoked")

    missing_required = [d for d in reqs["required"] if d not in uploaded_types]
    return jsonify({
        "insurance_type": case["insurance_type"],
        "required": reqs["required"],
        "optional": reqs["optional"],
        "uploaded": list(uploaded_types),
        "missing_required": missing_required,
        "all_required_uploaded": len(missing_required) == 0,
    })


@doc_bp.route("", methods=["POST"])
def upload_doc(case_id):
    data = request.get_json() or {}
    err = require_fields(data, ["doc_type", "file_path", "uploaded_by"])
    if err:
        return jsonify({"error": err}), 400

    with CaseLock(case_id):
        case = cases.get(case_id)
        if not case:
            return jsonify({"error": "Case not found"}), 404

        reqs = required_docs_for(case["insurance_type"])
        all_types = reqs["required"] + reqs["optional"]
        is_required = data["doc_type"] in reqs["required"]
        is_optional = data["doc_type"] in reqs["optional"]

        if not is_required and not is_optional:
            return jsonify({
                "error": f"Unknown doc_type: {data['doc_type']}. "
                         f"Allowed: {', '.join(all_types)}"
            }), 400

        did = gen_id("DOC")
        record = {
            "doc_id": did,
            "case_id": case_id,
            "doc_type": data["doc_type"],
            "file_path": data["file_path"],
            "file_name": data.get("file_name", ""),
            "file_size": int(data.get("file_size", 0)),
            "uploaded_by": data["uploaded_by"],
            "uploaded_at": now_iso(),
            "is_required": is_required,
            "status": "uploaded",
            "revoked_at": None,
            "revoked_by": None,
            "revoke_reason": None,
            "invoice_no": data.get("invoice_no"),
            "exif_gps_lat": data.get("exif_gps_lat"),
            "exif_gps_lng": data.get("exif_gps_lng"),
        }
        doc_records.setdefault(case_id, {})[did] = record
    return jsonify(record), 201


@doc_bp.route("", methods=["GET"])
def list_docs(case_id):
    items = list(doc_records.get(case_id, {}).values())
    return jsonify({"count": len(items), "items": items})


@doc_bp.route("/<doc_id>", methods=["GET"])
def get_doc(case_id, doc_id):
    rec = doc_records.get(case_id, {}).get(doc_id)
    if not rec:
        return jsonify({"error": "Document not found"}), 404
    return jsonify(rec)


@doc_bp.route("/<doc_id>/revoke", methods=["POST"])
def revoke_doc(case_id, doc_id):
    data = request.get_json() or {}
    err = require_fields(data, ["revoked_by", "reason"])
    if err:
        return jsonify({"error": err}), 400

    with CaseLock(case_id):
        rec = doc_records.get(case_id, {}).get(doc_id)
        if not rec:
            return jsonify({"error": "Document not found"}), 404
        if rec["status"] == "revoked":
            return jsonify({"error": "Document already revoked"}), 400
        rec["status"] = "revoked"
        rec["revoked_at"] = now_iso()
        rec["revoked_by"] = data["revoked_by"]
        rec["revoke_reason"] = data["reason"]
    return jsonify({"revoked": True, "doc_id": doc_id})
