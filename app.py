import os
from flask import Flask, jsonify
from flask_cors import CORS

from claim.case import case_bp
from claim.loss import loss_bp
from claim.survey import survey_bp
from claim.doc import doc_bp
from claim.payout import payout_bp
from claim.fraud import fraud_bp
from claim.subrogation import subrogation_bp
from claim.stats import stats_bp


def create_app():
    app = Flask(__name__)
    CORS(app)

    app.register_blueprint(case_bp)
    app.register_blueprint(loss_bp)
    app.register_blueprint(survey_bp)
    app.register_blueprint(doc_bp)
    app.register_blueprint(payout_bp)
    app.register_blueprint(fraud_bp)
    app.register_blueprint(subrogation_bp)
    app.register_blueprint(stats_bp)

    @app.route("/health")
    def health():
        return jsonify({"status": "ok", "service": "claim-mvp"})

    @app.errorhandler(404)
    def not_found(e):
        return jsonify({"error": "Not found"}), 404

    @app.errorhandler(500)
    def server_error(e):
        return jsonify({"error": "Internal server error"}), 500

    return app


if __name__ == "__main__":
    port = int(os.environ.get("CLAIM_HTTP_PORT", 5000))
    app = create_app()
    app.run(host="0.0.0.0", port=port, debug=False)
