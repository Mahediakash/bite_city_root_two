"""Request validation (Problem Statement §7, §8.4). Raises Invalid with the graded code."""
from __future__ import annotations

from .common import EVENT_TYPES, MONEY, isint, parse_date, parse_ts

SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}
RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY_MODES = {"ONLINE", "POS"}
VERDICTS = {"FRAUD", "LEGIT"}


class Invalid(Exception):
    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status


def _need(obj, key):
    if not isinstance(obj, dict) or key not in obj or obj[key] is None:
        raise Invalid("MISSING_FIELD")
    return obj[key]


def _str(obj, key):
    v = _need(obj, key)
    if not isinstance(v, str):
        raise Invalid("INVALID_FIELD")
    return v


def _int(obj, key, minimum=None):
    v = _need(obj, key)
    if not isint(v) or (minimum is not None and v < minimum):
        raise Invalid("INVALID_FIELD")
    return v


def _bool(obj, key):
    v = _need(obj, key)
    if not isinstance(v, bool):
        raise Invalid("INVALID_FIELD")
    return v


def _enum(obj, key, allowed):
    v = _str(obj, key)
    if v not in allowed:
        raise Invalid("INVALID_FIELD")
    return v


def _obj(obj, key):
    v = _need(obj, key)
    if not isinstance(v, dict):
        raise Invalid("INVALID_FIELD")
    return v


def _list(obj, key):
    v = _need(obj, key)
    if not isinstance(v, list):
        raise Invalid("INVALID_FIELD")
    return v


def _ts(obj, key):
    v = _need(obj, key)
    t = parse_ts(v)
    if t is None:
        raise Invalid("INVALID_FIELD")
    return t


def _optional_str(obj, key):
    if key in obj and obj[key] is not None and not isinstance(obj[key], str):
        raise Invalid("INVALID_FIELD")


def validate_envelope(ev: dict):
    _str(ev, "session_id")
    _int(ev, "seq", 1)
    t = _need(ev, "type")
    if not isinstance(t, str):
        raise Invalid("INVALID_FIELD")
    ts = _ts(ev, "ts")
    rec = _ts(ev, "received_at")
    if rec < ts:
        raise Invalid("INVALID_FIELD")
    if t not in EVENT_TYPES:
        raise Invalid("UNKNOWN_TYPE")


def _customer(ev):
    c = _obj(ev, "customer")
    _str(c, "id")
    _enum(c, "segment", SEGMENTS)
    _enum(c, "age_band", AGE_BANDS)
    _int(c, "account_age_days", 0)
    _int(c, "last_active_days", 0)
    _int(c, "avg_monthly_out", 0)
    _str(c, "home_geo")


def _money(ev):
    _customer(ev)
    _str(ev, "account_id")
    _int(ev, "amount", 1)


def _ruleset(rs):
    if not isinstance(rs.get("default"), dict) or not isinstance(rs.get("rules"), list):
        raise Invalid("INVALID_FIELD")
    for r in rs["rules"]:
        if not isinstance(r, dict):
            raise Invalid("INVALID_FIELD")


def validate_fields(ev: dict, accounts: dict | None):
    t = ev["type"]
    if t == "SESSION_START":
        cfg = _obj(ev, "config")
        _ts(cfg, "night_start")
        _ts(cfg, "night_end")
        _int(cfg, "hold_capacity_per_hour", 0)
        _int(cfg, "gap_timeout_ms", 0)
        for a in _list(cfg, "accounts"):
            if not isinstance(a, dict):
                raise Invalid("INVALID_FIELD")
            _str(a, "account_id")
            _str(a, "customer_id")
            _int(a, "balance")
        _ruleset(_obj(cfg, "rules"))
    elif t == "RULES_UPDATE":
        _ruleset(_obj(ev, "rules"))
    elif t == "SESSION_END":
        pass
    elif t == "ANALYST_VERDICT":
        _int(ev, "ref_seq", 1)
        _enum(ev, "verdict", VERDICTS)
    elif t == "LOGIN":
        _customer(ev)
        _str(ev, "device_id")
        _str(ev, "geo")
        _bool(ev, "success")
    elif t == "SIM_SWAP":
        _customer(ev)
    elif t == "DEVICE_CHANGE":
        _customer(ev)
        _str(ev, "old_device_id")
        _str(ev, "new_device_id")
    elif t == "PASSWORD_RESET":
        _customer(ev)
        _str(ev, "device_id")
        _str(ev, "method")
    elif t == "BENEFICIARY_ADD":
        _customer(ev)
        b = _obj(ev, "beneficiary")
        _str(b, "account_id")
        _str(b, "bank")
        _str(b, "name")
    elif t == "TRANSFER":
        _money(ev)
        _enum(ev, "rail", RAILS)
        _str(ev, "device_id")
        _str(ev, "geo")
        cp = _obj(ev, "counterparty")
        _str(cp, "account_id")
        _str(cp, "bank")
        _str(cp, "name")
        if "first_seen" not in cp:
            raise Invalid("MISSING_FIELD")
        if cp["first_seen"] is not None and parse_date(cp["first_seen"]) is None:
            raise Invalid("INVALID_FIELD")
        _optional_str(ev, "memo")
    elif t == "MFS_CASHOUT":
        _money(ev)
        _str(ev, "agent_id")
        _str(ev, "geo")
        _optional_str(ev, "memo")
    elif t == "CARD_TXN":
        _money(ev)
        _str(ev, "card_id")
        m = _obj(ev, "merchant")
        _str(m, "id")
        _str(m, "category")
        _str(m, "country")
        _enum(ev, "entry_mode", ENTRY_MODES)
    elif t == "BILL_PAY":
        _money(ev)
        _str(ev, "biller_category")
    elif t == "SALARY_CREDIT":
        _money(ev)
        _str(ev, "source")
    elif t == "REMITTANCE_IN":
        _money(ev)
        _str(ev, "source_country")

    if t in MONEY and accounts is not None:
        if ev["account_id"] not in accounts:
            raise Invalid("UNKNOWN_ACCOUNT")
        if t == "TRANSFER" and ev["rail"] == "INTERNAL" and ev["counterparty"]["account_id"] not in accounts:
            raise Invalid("UNKNOWN_ACCOUNT")
