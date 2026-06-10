from flask import Blueprint, request, jsonify
from .store import cases, loss_items, CaseLock, gen_id, now_iso, require_fields


loss_bp = Blueprint("loss", __name__, url_prefix="/api/cases/<case_id>/loss")


@loss_bp.route("", methods=["POST"])
def add_loss_item(case_id):
    data = request.get_json() or {}
    err = require_fields(data, ["item_name", "loss_type", "estimated_amount"])
    if err:
        return jsonify({"error": err}), 400

    with CaseLock(case_id):
        case = cases.get(case_id)
        if not case:
            return jsonify({"error": "Case not found"}), 404

        lid = gen_id("LOS")
        item = {
            "loss_id": lid,
            "case_id": case_id,
            "item_name": data["item_name"],
            "loss_type": data["loss_type"],
            "description": data.get("description", ""),
            "estimated_amount": float(data["estimated_amount"]),
            "actual_amount": float(data.get("actual_amount", 0)),
            "quantity": int(data.get("quantity", 1)),
            "unit": data.get("unit", "piece"),
            "created_at": now_iso(),
            "updated_at": now_iso(),
        }
        loss_items.setdefault(case_id, {})[lid] = item
    return jsonify(item), 201


@loss_bp.route("", methods=["GET"])
def list_loss_items(case_id):
    items = list(loss_items.get(case_id, {}).values())
    total_est = sum(i["estimated_amount"] * i["quantity"] for i in items)
    total_act = sum(i["actual_amount"] * i["quantity"] for i in items)
    return jsonify({
        "count": len(items),
        "total_estimated": total_est,
        "total_actual": total_act,
        "items": items,
    })


@loss_bp.route("/<loss_id>", methods=["GET"])
def get_loss_item(case_id, loss_id):
    item = loss_items.get(case_id, {}).get(loss_id)
    if not item:
        return jsonify({"error": "Loss item not found"}), 404
    return jsonify(item)


@loss_bp.route("/<loss_id>", methods=["PUT"])
def update_loss_item(case_id, loss_id):
    data = request.get_json() or {}
    with CaseLock(case_id):
        item = loss_items.get(case_id, {}).get(loss_id)
        if not item:
            return jsonify({"error": "Loss item not found"}), 404
        for f in ["item_name", "loss_type", "description", "unit"]:
            if f in data:
                item[f] = data[f]
        for f in ["estimated_amount", "actual_amount"]:
            if f in data:
                item[f] = float(data[f])
        if "quantity" in data:
            item["quantity"] = int(data["quantity"])
        item["updated_at"] = now_iso()
    return jsonify(item)


@loss_bp.route("/<loss_id>", methods=["DELETE"])
def delete_loss_item(case_id, loss_id):
    with CaseLock(case_id):
        if loss_id not in loss_items.get(case_id, {}):
            return jsonify({"error": "Loss item not found"}), 404
        del loss_items[case_id][loss_id]
    return jsonify({"deleted": True})
