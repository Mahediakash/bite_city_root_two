"""Edge-case tests: ordering, idempotency, validation, ledger, concurrency, pipeline."""
import asyncio
import json
import time
import uuid

import httpx

from app.main import app

CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "avg_monthly_out": 30000,
        "home_geo": "Rajshahi", "account_age_days": 1000, "last_active_days": 1}
CUST2 = dict(CUST, id="C-2")


def ts(minute, sec=0):
    from datetime import datetime, timedelta
    t = datetime(2026, 12, 10, 22, 0) + timedelta(minutes=minute, seconds=sec)
    return t.strftime("%Y-%m-%dT%H:%M:%S") + "+06:00"


class Night:
    def __init__(self, rules, balance=100000, cap=5, gap=1500):
        self.sid = "T-" + uuid.uuid4().hex[:8]
        self.rules = rules
        self.cfg = {"night_start": ts(0), "night_end": ts(300), "hold_capacity_per_hour": cap,
                    "gap_timeout_ms": gap,
                    "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": balance},
                                 {"account_id": "A-2", "customer_id": "C-2", "balance": 1000}],
                    "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"},
                              "rules": rules}}

    def ev(self, seq, typ, minute, **kw):
        e = {"session_id": self.sid, "seq": seq, "type": typ, "ts": ts(minute), "received_at": ts(minute, 1)}
        e.update(kw)
        return e

    def start(self):
        return self.ev(1, "SESSION_START", 0, config=self.cfg)

    def transfer(self, seq, minute, amount, payee="X-9", rail="NPSB", first_seen=None, cust=CUST, acct="A-1", **kw):
        return self.ev(seq, "TRANSFER", minute, customer=cust, account_id=acct, amount=amount, rail=rail,
                       device_id="D-1", geo="Dhaka",
                       counterparty={"account_id": payee, "bank": "B", "name": "N", "first_seen": first_seen}, **kw)


def run(coro):
    return asyncio.run(coro)


async def client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=15)


async def post(c, ev):
    r = await c.post("/decide", content=ev if isinstance(ev, str) else json.dumps(ev))
    return r.status_code, r.json()


HOLD_BIG = {"id": "R-H", "priority": 10, "enabled": True,
            "text": "If the amount is 20000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest."}
DECLINE_FREEZE = {"id": "R-D", "priority": 5, "enabled": True,
                  "text": "Decline it as an account takeover, freeze the account and don't check any further rules when the amount is 90000 or more."}


def test_duplicates_and_mismatch():
    async def go():
        n = Night([HOLD_BIG])
        c = await client()
        assert (await post(c, n.start()))[0] == 200
        t = n.transfer(2, 5, 25000)
        s1, b1 = await post(c, t)
        assert b1["decision"] == "HOLD" and b1["balance_after"] == 75000
        # rules change, duplicate must still repeat the first answer
        upd = n.ev(3, "RULES_UPDATE", 6, rules={"version": "R-2", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []})
        assert (await post(c, upd))[0] == 200
        assert await post(c, t) == (s1, b1)
        assert await post(c, dict(t, received_at=ts(9))) == (s1, b1)
        assert (await post(c, dict(t, amount=1)))[1] == {"error": "PAYLOAD_MISMATCH"}
    run(go())


def test_gap_timeout_and_stale():
    async def go():
        n = Night([], gap=300)
        c = await client()
        await post(c, n.start())
        t0 = time.monotonic()
        s, b = await post(c, n.transfer(3, 5, 100))   # seq 2 is lost
        assert s == 200 and b["decision"] == "APPROVE" and b["balance_after"] == 99900
        assert time.monotonic() - t0 >= 0.29
        assert await post(c, n.ev(2, "SIM_SWAP", 4, customer=CUST)) == (409, {"error": "STALE_SEQ"})
    run(go())


def test_out_of_order_wave_processes_in_seq_order():
    async def go():
        rule = {"id": "R-1", "priority": 1, "enabled": True,
                "text": "If the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 10 minutes before this one is at least 1, decline it as mule activity and don't check any further rules."}
        n = Night([rule])
        c = await client()
        await post(c, n.start())

        async def later(ev, d):
            await asyncio.sleep(d)
            return await post(c, ev)
        r3, r2 = await asyncio.gather(later(n.transfer(3, 6, 100), 0), later(n.transfer(2, 5, 100), 0.05))
        assert r2[1]["decision"] == "APPROVE" and r2[1]["facts"] == {"f.out_count_10m": 0}
        assert r3[1]["decision"] == "DECLINE" and r3[1]["facts"] == {"f.out_count_10m": 1}
    run(go())


def test_validation():
    async def go():
        n = Night([])
        c = await client()
        assert await post(c, "{not json") == (400, {"error": "MALFORMED_JSON"})
        assert await post(c, "[1,2]") == (400, {"error": "MALFORMED_JSON"})
        assert await post(c, n.ev(2, "LOGIN", 1, customer=CUST, device_id="D", geo="G", success=False)) == (400, {"error": "UNKNOWN_SESSION"})
        await post(c, n.start())
        bad = n.transfer(2, 5, 100)
        assert await post(c, dict(bad, amount=0)) == (400, {"error": "INVALID_FIELD"})
        assert await post(c, dict(bad, amount="100")) == (400, {"error": "INVALID_FIELD"})
        assert await post(c, dict(bad, rail="SWIFT")) == (400, {"error": "INVALID_FIELD"})
        assert await post(c, dict(bad, ts="2026-12-10 22:05")) == (400, {"error": "INVALID_FIELD"})
        assert await post(c, dict(bad, account_id=None)) == (400, {"error": "MISSING_FIELD"})
        assert await post(c, {k: v for k, v in bad.items() if k != "geo"}) == (400, {"error": "MISSING_FIELD"})
        assert await post(c, dict(bad, type="WIRE")) == (400, {"error": "UNKNOWN_TYPE"})
        assert await post(c, dict(bad, account_id="A-404")) == (400, {"error": "UNKNOWN_ACCOUNT"})
        assert await post(c, n.transfer(2, 5, 100, rail="INTERNAL", payee="A-404")) == (400, {"error": "UNKNOWN_ACCOUNT"})
        # invalid events did not take seq 2's turn
        s, b = await post(c, bad)
        assert s == 200 and b["decision"] == "APPROVE"
    run(go())


def test_rush_never_overdraws():
    async def go():
        n = Night([], balance=10000)
        c = await client()
        await post(c, n.start())
        res = await asyncio.gather(*(post(c, n.transfer(i, 5 + i, 1000)) for i in range(2, 32)))
        approved = [b for _, b in res if b["decision"] == "APPROVE"]
        declined = [b for _, b in res if b["reason_codes"] == ["INSUFFICIENT_FUNDS"]]
        assert len(approved) == 10 and len(declined) == 20
        assert min(b["balance_after"] for _, b in res) == 0
    run(go())


def test_freeze_capacity_verdicts_internal():
    async def go():
        n = Night([DECLINE_FREEZE, HOLD_BIG], balance=200000, cap=1)
        c = await client()
        await post(c, n.start())
        _, h1 = await post(c, n.transfer(2, 5, 30000, rail="INTERNAL", payee="A-2"))
        assert h1["decision"] == "HOLD" and h1["balance_after"] == 170000
        _, h2 = await post(c, n.transfer(3, 6, 30000))
        assert h2["decision"] == "APPROVE" and h2["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
        assert h2["matched_rules"] == ["R-H"] and h2["balance_after"] == 140000
        # LEGIT on the internal hold credits A-2
        await post(c, n.ev(4, "ANALYST_VERDICT", 7, ref_seq=2, verdict="LEGIT"))
        _, b = await post(c, n.ev(5, "SALARY_CREDIT", 8, customer=CUST2, account_id="A-2", amount=1, source="X"))
        assert b["balance_after"] == 31001
        # FRAUD on an approved transfer: no money effect, but payee becomes confirmed fraud
        await post(c, n.ev(6, "ANALYST_VERDICT", 9, ref_seq=3, verdict="FRAUD"))
        _, d = await post(c, n.transfer(7, 70, 95000))
        assert d["decision"] == "DECLINE" and d["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
        assert d["matched_rules"] == ["R-D"] and d["balance_after"] == 140000
        _, f = await post(c, n.transfer(8, 71, 10))
        assert f["reason_codes"] == ["ACCOUNT_FROZEN"] and f["matched_rules"] == []
        _, m = await post(c, n.ev(9, "REMITTANCE_IN", 72, customer=CUST, account_id="A-1", amount=5, source_country="UAE"))
        assert m["decision"] == "APPROVE" and m["balance_after"] == 140005
    run(go())


def test_confirmed_fraud_fact():
    async def go():
        rule = {"id": "R-CF", "priority": 1, "enabled": True,
                "text": "Decline it as mule activity and keep checking the rest when the bank's analysts have confirmed the payee as a fraudster."}
        n = Night([rule])
        c = await client()
        await post(c, n.start())
        _, a = await post(c, n.transfer(2, 5, 100, payee="X-BAD"))
        assert a["decision"] == "APPROVE" and a["facts"] == {"counterparty.confirmed_fraud": False}
        await post(c, n.ev(3, "ANALYST_VERDICT", 6, ref_seq=2, verdict="FRAUD"))
        _, b = await post(c, n.transfer(4, 7, 100, payee="X-BAD"))
        assert b["decision"] == "DECLINE" and b["actions"] == []
    run(go())


def test_several_matched_rules_reason_codes():
    """Organizer clarification: strictest decision wins; reason_codes only from rules with that decision."""
    rules = [
        {"id": "R-1", "priority": 10, "enabled": True,
         "text": "If the amount is 10000 Taka or more, approve it with no fraud reason and keep checking the rest."},
        {"id": "R-2", "priority": 20, "enabled": True,
         "text": "If the amount is 20000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest."},
        {"id": "R-3", "priority": 30, "enabled": True,
         "text": "If the amount is 30000 Taka or more, decline it as an account takeover and keep checking the rest."},
        {"id": "R-4", "priority": 40, "enabled": True,
         "text": "If the amount is 20000 Taka or more, hold it for the analysts as a social engineering scam, and keep checking the rest."},
    ]

    async def go():
        n = Night(rules, balance=200000)
        c = await client()
        await post(c, n.start())
        _, d = await post(c, n.transfer(2, 5, 35000))
        assert d["decision"] == "DECLINE"
        assert d["matched_rules"] == ["R-1", "R-2", "R-3", "R-4"]
        assert d["reason_codes"] == ["ACCOUNT_TAKEOVER"]
        _, h = await post(c, n.transfer(3, 6, 25000))
        assert h["decision"] == "HOLD"
        assert h["matched_rules"] == ["R-1", "R-2", "R-4"]
        assert h["reason_codes"] == ["MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM"]
        _, a = await post(c, n.transfer(4, 7, 15000))
        assert a["decision"] == "APPROVE" and a["matched_rules"] == ["R-1"] and a["reason_codes"] == ["NONE"]
        _, z = await post(c, n.transfer(5, 8, 500))
        assert z["decision"] == "APPROVE" and z["matched_rules"] == [] and z["reason_codes"] == ["NONE"]
    run(go())


def test_none_dropped_when_other_reasons():
    """Organizer clarification: with several reason codes including NONE, NONE is left out."""
    rules = [
        {"id": "R-N", "priority": 10, "enabled": True,
         "text": "If the amount is 20000 Taka or more, hold it for the analysts with no fraud reason, and keep checking the rest."},
        {"id": "R-M", "priority": 20, "enabled": True,
         "text": "If the amount is 30000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest."},
    ]

    async def go():
        n = Night(rules, balance=200000)
        c = await client()
        await post(c, n.start())
        _, both = await post(c, n.transfer(2, 5, 35000))
        assert both["decision"] == "HOLD" and both["matched_rules"] == ["R-N", "R-M"]
        assert both["reason_codes"] == ["MULE_ACTIVITY"]
        _, only_none = await post(c, n.transfer(3, 6, 25000))
        assert only_none["decision"] == "HOLD" and only_none["matched_rules"] == ["R-N"]
        assert only_none["reason_codes"] == ["NONE"]
    run(go())
