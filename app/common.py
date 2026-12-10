"""Shared constants and small helpers."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

DHAKA = timezone(timedelta(hours=6))

MONEY_IN = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
MONEY_OUT = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
MONEY = MONEY_IN | MONEY_OUT

EVENT_TYPES = frozenset({
    "ANALYST_VERDICT", "BENEFICIARY_ADD", "BILL_PAY", "CARD_TXN", "DEVICE_CHANGE",
    "LOGIN", "MFS_CASHOUT", "PASSWORD_RESET", "REMITTANCE_IN", "RULES_UPDATE",
    "SALARY_CREDIT", "SESSION_END", "SESSION_START", "SIM_SWAP", "TRANSFER",
})

DECISIONS = ("APPROVE", "HOLD", "DECLINE")
SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}
FRAUD_REASONS = frozenset({
    "ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
    "CARD_TESTING", "DORMANT_REACTIVATION", "NONE",
})

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}

_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:[+-]\d{2}:\d{2}|Z)$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_ts(value) -> datetime | None:
    if not isinstance(value, str) or not _TS_RE.match(value):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_date(value):
    if not isinstance(value, str) or not _DATE_RE.match(value):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None


def isint(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def jtype(v) -> str | None:
    """JSON type of a value: booleans are not numbers."""
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "num"
    if isinstance(v, str):
        return "str"
    if isinstance(v, list):
        return "list"
    if isinstance(v, dict):
        return "obj"
    return None


def strict_eq(a, b) -> bool:
    return jtype(a) == jtype(b) and a == b


def get_path(obj, path: str):
    """Dotted-path lookup. Absent or null gives None. Arrays cannot be addressed."""
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def canonical(ev: dict) -> str:
    """Payload identity of an event (received_at is network noise, so it is ignored)."""
    return json.dumps({k: v for k, v in ev.items() if k != "received_at"},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def whole_minutes(later: datetime, earlier: datetime) -> int:
    return int((later - earlier).total_seconds() // 60)
