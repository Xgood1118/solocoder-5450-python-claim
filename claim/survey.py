from flask import Blueprint, request, jsonify
from .store import cases, survey_records, CaseLock, gen_id, now_iso, require_fields


survey_bp = Blueprint("survey", __name__, url_prefix="/api/cases/<case_id>/survey")


@survey_bp.route("", methods=["POST"])
def add_survey_record(case_id):
    data = request.get_json() or {}
    err = require_fields(data, ["surveyor", "survey_time"])
    if err:
        return jsonify({"error": err}), 400

    with CaseLock(case_id):
        case = cases.get(case_id)
        if not case:
            return jsonify({"error": "Case not found"}), 404

        sid = gen_id("SRV")
        photos = data.get("photos", [])
        record = {
            "survey_id": sid,
            "case_id": case_id,
            "surveyor": data["surveyor"],
            "survey_time": data["survey_time"],
            "survey_type": data.get("survey_type", "on_site"),
            "location": data.get("location", ""),
            "gps_lat": data.get("gps_lat"),
            "gps_lng": data.get("gps_lng"),
            "weather": data.get("weather", ""),
            "description": data.get("description", ""),
            "photos": photos,
            "damage_assessment": data.get("damage_assessment", ""),
            "initial_estimate": float(data.get("initial_estimate", 0)),
            "created_at": now_iso(),
        }
        survey_records.setdefault(case_id, {})[sid] = record
    return jsonify(record), 201


@survey_bp.route("", methods=["GET"])
def list_survey_records(case_id):
    items = list(survey_records.get(case_id, {}).values())
    return jsonify({"count": len(items), "items": items})


@survey_bp.route("/<survey_id>", methods=["GET"])
def get_survey_record(case_id, survey_id):
    rec = survey_records.get(case_id, {}).get(survey_id)
    if not rec:
        return jsonify({"error": "Survey record not found"}), 404
    return jsonify(rec)


@survey_bp.route("/<survey_id>/photos", methods=["POST"])
def add_photos(case_id, survey_id):
    data = request.get_json() or {}
    if "photos" not in data or not isinstance(data["photos"], list):
        return jsonify({"error": "photos list required"}), 400
    with CaseLock(case_id):
        rec = survey_records.get(case_id, {}).get(survey_id)
        if not rec:
            return jsonify({"error": "Survey record not found"}), 404
        rec["photos"].extend(data["photos"])
    return jsonify({"added": len(data["photos"]), "total": len(rec["photos"])})
