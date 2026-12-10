"""Features (f.*) and built-in facts from the keyword table (Rule Language §1.5, §1.6, §2)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from .common import (DHAKA, MONEY_OUT, get_path, isint, jtype, parse_date,
                     strict_eq, whole_minutes)

OUT4 = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})


def _fs(*a):
    return frozenset(a)


KEY_PATHS = {
    "account": "account_id",
    "customer": "customer.id",
    "card": "card_id",
    "device": "device_id",
    "payee": "counterparty.account_id",
}

FILTERS = {
    "failed": lambda e: e.get("success") is False,
    "success": lambda e: e.get("success") is True,
    "big": lambda e: isint(e.get("amount")) and e["amount"] >= 10000,
    "small": lambda e: isint(e.get("amount")) and e["amount"] <= 100,
    "newpayee": lambda e: get_path(e, "counterparty.first_seen") is None,
}


@dataclass(frozen=True)
class Feat:
    name: str
    measure: str            # count | sum | max | distinct | since | last
    kinds: frozenset
    key: str
    win: int | None = None
    inc: bool = False       # current event also counts if it qualifies
    field: str | None = None
    filt: str | None = None


FEATURES: list[Feat] = [
    Feat("f.agents_90m", "distinct", _fs("MFS_CASHOUT"), "account", 90, True, "agent_id"),
    Feat("f.bills_20m", "count", _fs("BILL_PAY"), "account", 20),
    Feat("f.card_30m", "count", _fs("CARD_TXN"), "card", 30),
    Feat("f.card_cnt_5m", "count", _fs("CARD_TXN"), "card", 5),
    Feat("f.card_count_10m", "count", _fs("CARD_TXN"), "card", 10),
    Feat("f.card_max_120m", "max", _fs("CARD_TXN"), "card", 120, True, "amount"),
    Feat("f.card_max_30m", "max", _fs("CARD_TXN"), "card", 30, False, "amount"),
    Feat("f.card_txn_15m", "count", _fs("CARD_TXN"), "card", 15),
    Feat("f.cash_count_60m", "count", _fs("MFS_CASHOUT"), "customer", 60),
    Feat("f.cash_max_45m", "max", _fs("MFS_CASHOUT"), "account", 45, False, "amount"),
    Feat("f.cashouts_10m", "count", _fs("MFS_CASHOUT"), "account", 10),
    Feat("f.cp_senders_30m", "distinct", _fs("TRANSFER"), "payee", 30, True, "account_id"),
    Feat("f.cust_amt_60m", "sum", _fs("TRANSFER", "LOGIN"), "customer", 60, False, "amount"),
    Feat("f.dev_big_60m", "count", _fs("TRANSFER", "MFS_CASHOUT"), "device", 60, filt="big"),
    Feat("f.dev_fail_30m", "count", _fs("LOGIN"), "device", 30, filt="failed"),
    Feat("f.dev_people_60m", "distinct", _fs("LOGIN", "TRANSFER"), "device", 60, False, "customer.id"),
    Feat("f.devices_60m", "distinct", _fs("LOGIN"), "customer", 60, False, "device_id"),
    Feat("f.failed_25m", "count", _fs("LOGIN"), "customer", 25, filt="failed"),
    *[Feat(f"f.failed_logins_{n}m", "count", _fs("LOGIN"), "customer", n, filt="failed")
      for n in (20, 30, 45, 60)],
    Feat("f.last_memo", "last", _fs("TRANSFER"), "account", field="memo"),
    Feat("f.last_out_memo", "last", _fs("TRANSFER", "MFS_CASHOUT"), "account", field="memo"),
    Feat("f.last_reset_method", "last", _fs("PASSWORD_RESET"), "customer", field="method"),
    Feat("f.mins_since_device_change", "since", _fs("DEVICE_CHANGE"), "customer"),
    Feat("f.mins_since_fail", "since", _fs("LOGIN"), "customer", filt="failed"),
    Feat("f.mins_since_login", "since", _fs("LOGIN"), "customer", filt="success"),
    Feat("f.mins_since_out", "since", OUT4, "account"),
    Feat("f.mins_since_reset", "since", _fs("PASSWORD_RESET"), "customer"),
    Feat("f.mins_since_sim_swap", "since", _fs("SIM_SWAP"), "customer"),
    Feat("f.new_device", "last", _fs("DEVICE_CHANGE"), "customer", field="new_device_id"),
    Feat("f.out_cnt_60m", "count", OUT4, "account", 60),
    *[Feat(f"f.out_count_{n}m", "count", OUT4, "account", n) for n in (10, 15, 20, 25, 30)],
    Feat("f.out_new_sum_90m", "sum", _fs("TRANSFER"), "account", 90, False, "amount", "newpayee"),
    Feat("f.out_sum_30m_inc", "sum", OUT4, "account", 30, True, "amount"),
    *[Feat(f"f.out_sum_{n}m", "sum", OUT4, "account", n, False, "amount") for n in (15, 30, 60, 90)],
    Feat("f.payers_60m", "distinct", _fs("TRANSFER"), "payee", 60, False, "account_id"),
    Feat("f.senders_15m", "distinct", _fs("TRANSFER"), "payee", 15, True, "account_id"),
    Feat("f.senders_to_cp_60m", "distinct", _fs("TRANSFER"), "payee", 60, True, "account_id"),
    Feat("f.small_card_10m", "count", _fs("CARD_TXN"), "card", 10, filt="small"),
    Feat("f.tr_max_60m", "max", _fs("TRANSFER"), "account", 60, False, "amount"),
]
FEATURE_BY_NAME = {f.name: f for f in FEATURES}

BUILTINS = frozenset({
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
})


def is_known_fact(name: str) -> bool:
    return name in FEATURE_BY_NAME or name in BUILTINS or name.startswith("event.")


def compute_feature(f: Feat, ev: dict, t, history: list) -> object:
    kv = get_path(ev, KEY_PATHS[f.key])
    if kv is None:
        return None
    filt = FILTERS[f.filt] if f.filt else None
    lo = t - timedelta(minutes=f.win) if f.win is not None else None
    items = []
    for e in history:
        if e["type"] not in f.kinds:
            continue
        if not strict_eq(get_path(e, KEY_PATHS[f.key]), kv):
            continue
        if filt and not filt(e):
            continue
        if lo is not None and not (lo <= e["_t"] <= t):
            continue
        items.append(e)
    if f.inc and ev["type"] in f.kinds and (filt is None or filt(ev)):
        items.append(ev)

    m = f.measure
    if m == "count":
        return len(items)
    if m == "sum":
        return sum(e["amount"] for e in items if isint(e.get("amount")))
    if m == "max":
        vals = [e["amount"] for e in items if isint(e.get("amount"))]
        return max(vals) if vals else None
    if m == "distinct":
        vals = {(jtype(v), v) for v in (get_path(e, f.field) for e in items) if v is not None}
        return len(vals)
    if m == "since":
        return whole_minutes(t, items[-1]["_t"]) if items else None
    if m == "last":
        return get_path(items[-1], f.field) if items else None
    return None


def compute_builtin(name: str, ev: dict, t, session) -> object:
    typ = ev["type"]
    out = typ in MONEY_OUT
    if name == "account.balance":
        return session.accounts[ev["account_id"]]["available"] if out else None
    if name == "txn.hour":
        return t.astimezone(DHAKA).hour if out else None
    if name == "txn.geo_is_home":
        geo, home = ev.get("geo"), get_path(ev, "customer.home_geo")
        if not out or geo is None or home is None:
            return None
        return geo == home
    if name == "txn.amount_pct_of_monthly_avg":
        avg = get_path(ev, "customer.avg_monthly_out")
        if not out or not isint(ev.get("amount")) or not isint(avg):
            return None
        return (ev["amount"] * 100) // max(1, avg)
    if typ != "TRANSFER":
        return None
    cp = ev.get("counterparty") or {}
    if name == "counterparty.is_new":
        return cp.get("first_seen") is None
    if name == "counterparty.first_seen_days":
        d = parse_date(cp.get("first_seen"))
        return (t.astimezone(DHAKA).date() - d).days if d else None
    if name == "counterparty.confirmed_fraud":
        return cp.get("account_id") in session.confirmed_fraud
    if name == "counterparty.mins_since_beneficiary_add":
        cust, payee = get_path(ev, "customer.id"), cp.get("account_id")
        last = None
        for e in session.history:
            if (e["type"] == "BENEFICIARY_ADD" and strict_eq(get_path(e, "customer.id"), cust)
                    and strict_eq(get_path(e, "beneficiary.account_id"), payee)):
                last = e
        return whole_minutes(t, last["_t"]) if last else None
    return None


def compute_fact(name: str, ev: dict, t, session) -> object:
    if name.startswith("event."):
        v = get_path(ev, name[len("event."):])
        return None if isinstance(v, (list, dict)) else v
    f = FEATURE_BY_NAME.get(name)
    if f is not None:
        return compute_feature(f, ev, t, session.history)
    if name in BUILTINS:
        return compute_builtin(name, ev, t, session)
    return None  # not in the keyword table: missing
