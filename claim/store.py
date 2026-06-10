import threading
import uuid
import time
from datetime import datetime, timedelta
from dateutil import parser as date_parser


NUM_LOCKS = 32
_locks = [threading.Lock() for _ in range(NUM_LOCKS)]


def _get_lock(key):
    h = hash(key) % NUM_LOCKS
    return _locks[h]


class CaseLock:
    def __init__(self, case_id):
        self.lock = _get_lock(case_id)

    def __enter__(self):
        self.lock.acquire()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.lock.release()


cases = {}
loss_items = {}
survey_records = {}
doc_records = {}
payout_records = {}
subrogation_records = {}
complaint_records = {}
green_channel_approvals = {}
fraud_flags = {}

hospitals = {}
repair_shops = {}
assessment_agencies = {}

_case_counter = 0
_counter_lock = threading.Lock()


def gen_case_id():
    global _case_counter
    with _counter_lock:
        _case_counter += 1
        n = _case_counter
    return f"CLM{datetime.now().strftime('%Y%m%d')}{n:06d}"


def gen_id(prefix):
    return f"{prefix}{uuid.uuid4().hex[:12].upper()}"


def now_iso():
    return datetime.now().isoformat()


def parse_dt(s):
    if isinstance(s, datetime):
        return s
    return date_parser.isoparse(s)


def days_between(d1, d2):
    if isinstance(d1, str):
        d1 = parse_dt(d1)
    if isinstance(d2, str):
        d2 = parse_dt(d2)
    return abs((d2 - d1).days)


def haversine_km(lat1, lon1, lat2, lon2):
    import math
    R = 6371.0
    lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    c = 2 * math.asin(math.sqrt(a))
    return R * c


def require_fields(data, fields):
    missing = [f for f in fields if f not in data or data[f] is None]
    if missing:
        return f"Missing required fields: {', '.join(missing)}"
    return None


def insurance_type_deadline_days(ins_type):
    m = {
        "auto_both": 10,
        "auto_single": 10,
        "auto_total_loss": 10,
        "auto_theft": 10,
        "property_home": 15,
        "property_enterprise": 15,
        "property_engineering": 15,
        "personal_accident_medical": 30,
        "personal_hospital_allowance": 30,
        "personal_critical_illness": 30,
        "personal_death": 30,
        "liability": 15,
    }
    return m.get(ins_type, 30)


def approval_level(amount):
    if amount <= 100000:
        return "branch_manager"
    elif amount <= 500000:
        return "branch_gm"
    else:
        return "hq_underwriter"


def required_docs_for(ins_type):
    docs = {
        "auto_both": {
            "required": ["accident_verdict", "loss_photos", "repair_invoice", "third_party_loss_list"],
            "optional": ["police_report"],
        },
        "auto_single": {
            "required": ["accident_verdict", "loss_photos", "repair_invoice"],
            "optional": ["shop_quote"],
        },
        "auto_total_loss": {
            "required": ["accident_verdict", "loss_photos", "vehicle_valuation"],
            "optional": ["police_report"],
        },
        "auto_theft": {
            "required": ["police_report", "theft_certificate", "vehicle_docs"],
            "optional": ["gps_track"],
        },
        "property_home": {
            "required": ["site_survey_report", "loss_list", "repair_quote"],
            "optional": ["reset_price_proof"],
        },
        "property_enterprise": {
            "required": ["site_survey_report", "loss_list", "repair_quote", "reset_price_proof"],
            "optional": ["financial_statement"],
        },
        "property_engineering": {
            "required": ["site_survey_report", "loss_list", "repair_quote", "reset_price_proof"],
            "optional": ["engineering_log"],
        },
        "personal_accident_medical": {
            "required": ["medical_record", "diagnosis_proof", "invoice_original", "expense_list", "accident_proof"],
            "optional": ["id_copy"],
        },
        "personal_hospital_allowance": {
            "required": ["hospital_homepage", "admission_discharge", "daily_bed_fee_list"],
            "optional": ["id_copy"],
        },
        "personal_critical_illness": {
            "required": ["pathology_report", "diagnosis_proof"],
            "optional": ["medical_record"],
        },
        "personal_death": {
            "required": ["death_certificate", "household_cancellation", "beneficiary_id", "beneficiary_relation"],
            "optional": ["funeral_invoice"],
        },
        "liability": {
            "required": ["accident_verdict", "liability_verdict", "damage_evidence", "compensation_payment_proof"],
            "optional": ["lawsuit_document"],
        },
    }
    return docs.get(ins_type, {"required": [], "optional": []})


STATES = [
    "reported",
    "filed",
    "surveyed",
    "docs_collected",
    "investigated",
    "calculated",
    "approved",
    "paid",
    "closed",
]

STATE_TIMESTAMP_FIELDS = {
    "reported": "reported_at",
    "filed": "filed_at",
    "surveyed": "surveyed_at",
    "docs_collected": "docs_collected_at",
    "investigated": "investigated_at",
    "calculated": "calculated_at",
    "approved": "approved_at",
    "paid": "paid_at",
    "closed": "closed_at",
}


def next_state(current):
    if current not in STATES:
        return None
    idx = STATES.index(current)
    if idx >= len(STATES) - 1:
        return None
    return STATES[idx + 1]


def can_transition(from_state, to_state):
    if from_state not in STATES or to_state not in STATES:
        return False
    return STATES.index(to_state) == STATES.index(from_state) + 1
