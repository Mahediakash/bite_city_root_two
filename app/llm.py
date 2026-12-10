"""LLM fallback for rule texts the deterministic parser is not sure about."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re

log = logging.getLogger("nightwatch.llm")

MODEL = os.environ.get("NW_LLM_MODEL", "claude-opus-5-5")
TIMEOUT_S = float(os.environ.get("NW_LLM_TIMEOUT", "6.0"))

_client = None


def enabled() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY")) and os.environ.get("NW_LLM", "on") != "off"


def _get_client():
    global _client
    if _client is None:
        from anthropic import AsyncAnthropic
        _client = AsyncAnthropic(max_retries=0, timeout=TIMEOUT_S + 1)
    return _client


SYSTEM = r"""You translate one fraud rule, spoken in English by a bank's risk desk, into an exact JSON rule.

OUTPUT: only one JSON object, no prose, no code fence:
{"when": <condition>, "decision": "APPROVE"|"HOLD"|"DECLINE",
 "reason": "ACCOUNT_TAKEOVER"|"MULE_ACTIVITY"|"SOCIAL_ENGINEERING_SCAM"|"CARD_TESTING"|"DORMANT_REACTIVATION"|"NONE",
 "freeze": true|false, "stop": true|false}
condition = {"fact": <keyword>, "op": <op>, "value": <json value>} | {"all": [condition,...]} | {"any": [condition,...]} | {"not": condition}
ops: eq, neq, gt, gte, lt, lte, in, not_in, contains_any, is_missing (value ignored, use null).

SPEAKING CONVENTIONS (always followed by the desk):
- "X or more"/"at least X" = gte; "X or less"/"no more than X" = lte; "more than X" = gt; "less than X" = lt.
- "is not equal to"/"is something other than" = neq. "it is not the case that ..." = not over exactly the group it introduces. "is missing or null" = is_missing.
- "is one of"/"is none of" = in/not_in with every listed element in order. "contains any of these, ignoring case: ..." = contains_any.
- Empty list: "one of an empty list of values, which is never true" = in []. "all of an empty list of conditions ... always true" = {"all": []}; "any ... never true" = {"any": []}.
- Grouping: "both A and B" = all; "either A or B" = any; "all of these: ..." / "N things: ..." = all; "any one of these: ..." = any. Commas then a final and/or make a list.
- Numbers are digits exactly as said. Quoted text is an exact string value (keep case, spaces, Bangla). "the number 1" is the integer 1; "the string "7000"" is the string "7000". Booleans true/false.
- Published enums may be said in words: "sent by RTGS" -> event.rail eq "RTGS"; "elderly customers" -> event.customer.segment eq "ELDERLY"; "aged 60 or more" -> event.customer.age_band eq "60+"; online -> event.entry_mode eq "ONLINE", point of sale -> "POS".
- Outcome words: approve/hold/decline; reason "as an account takeover" etc., "with no fraud reason" = NONE; "freeze the account" = freeze true (else false); "don't check any further rules" = stop true; "keep checking the rest" = stop false.
- "it's a transfer to a payee they have never paid before" = {"fact":"counterparty.is_new","op":"eq","value":true} (no separate event.type leaf).
- Never add conditions that were not said. Never drop one.
- If the text mentions something the keyword table does not define (a risk score, a window the table does not list, a key the feature does not use, counting the current event when the feature does not), use the fact name "x.undefined" for that leaf. Never approximate with a different keyword.

KEYWORD TABLE
Event fields (current event): event.type, event.amount, event.account_id, event.customer.id, event.customer.segment (STUDENT|SALARIED|BUSINESS|ELDERLY|EXPAT_FAMILY|GENERAL), event.customer.age_band (18-25|26-35|36-45|46-59|60+), event.customer.account_age_days, event.customer.last_active_days, event.customer.avg_monthly_out, event.customer.home_geo, event.geo, event.device_id, event.rail (NPSB|BEFTN|RTGS|INTERNAL), event.memo, event.counterparty.account_id, event.counterparty.bank, event.counterparty.name, event.counterparty.first_seen, event.agent_id, event.card_id, event.merchant.id, event.merchant.category, event.merchant.country, event.entry_mode (ONLINE|POS), event.biller_category, event.source, event.source_country, event.success, event.old_device_id, event.new_device_id, event.method, event.beneficiary.account_id, event.beneficiary.bank, event.beneficiary.name, event.ref_seq, event.verdict (FRAUD|LEGIT).
Built-in facts: account.balance (what the customer could still spend before this event), txn.hour (Dhaka hour 0-23), txn.geo_is_home (geo equals customer's home geo, boolean), txn.amount_pct_of_monthly_avg (floor(amount*100/max(1,avg_monthly_out))), counterparty.is_new (payee never paid before, boolean), counterparty.first_seen_days (days since customer first paid this payee), counterparty.confirmed_fraud (analysts confirmed payee as fraudster, boolean), counterparty.mins_since_beneficiary_add (minutes since customer added this payee as beneficiary).
Features. "outgoing payments" always means transfers, MFS cash-outs, card payments or bill payments. Windows are "in the N minutes before this event". "excl" = current event does not count; "incl" = current event also counts.
f.agents_90m: distinct agent_id among MFS cash-outs of same account, 90 min, incl.
f.bills_20m: count bill payments same account, 20 min, excl.
f.card_30m / f.card_cnt_5m / f.card_count_10m / f.card_txn_15m: count card payments same card, 30/5/10/15 min, excl.
f.card_max_120m: largest amount among card payments same card, 120 min, incl. f.card_max_30m: same, 30 min, excl.
f.cash_count_60m: count MFS cash-outs same customer, 60 min, excl.
f.cash_max_45m: largest amount among MFS cash-outs same account, 45 min, excl.
f.cashouts_10m: count MFS cash-outs same account, 10 min, excl.
f.cp_senders_30m: distinct sending account_id among transfers to same payee account, 30 min, incl.
f.cust_amt_60m: sum of amount over transfers or logins of same customer, 60 min, excl.
f.dev_big_60m: count transfers or MFS cash-outs of same device with amount at least 10000, 60 min, excl.
f.dev_fail_30m: count failed logins of same device, 30 min, excl.
f.dev_people_60m: distinct customer ids among logins or transfers of same device, 60 min, excl.
f.devices_60m: distinct device ids among logins of same customer, 60 min, excl.
f.failed_25m: count failed logins of same customer, 25 min, excl.
f.failed_logins_20m / _30m / _45m / _60m: count failed logins of same customer in 20/30/45/60 min, excl (no other windows).
f.last_memo: memo of the latest earlier transfer of same account. f.last_out_memo: memo of latest earlier transfer or MFS cash-out of same account.
f.last_reset_method: method of latest earlier password reset of same customer.
f.mins_since_device_change, f.mins_since_fail (failed login), f.mins_since_login (successful login), f.mins_since_out (outgoing payment of same account), f.mins_since_reset (password reset), f.mins_since_sim_swap (SIM swap): whole minutes since the latest earlier such event of same customer (account for _out).
f.new_device: new_device_id of the latest earlier device change of same customer.
f.out_cnt_60m: count outgoing payments same account, 60 min, excl. f.out_count_10m/_15m/_20m/_25m/_30m: same for 10/15/20/25/30 min.
f.out_new_sum_90m: sum of amount over transfers of same account to never-paid-before payees, 90 min, excl.
f.out_sum_30m_inc: sum of amount over outgoing payments same account, 30 min, incl. f.out_sum_15m/_30m/_60m/_90m: same, excl.
f.payers_60m: distinct sending account_id among transfers to same payee account, 60 min, excl.
f.senders_15m: same, 15 min, incl. f.senders_to_cp_60m: same, 60 min, incl.
f.small_card_10m: count card payments same card with amount at most 100, 10 min, excl.
f.tr_max_60m: largest amount among transfers same account, 60 min, excl.
"""

_OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}
_REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING",
            "DORMANT_REACTIVATION", "NONE"}


def _valid_cond(c, depth=0) -> bool:
    if not isinstance(c, dict) or depth > 8:
        return False
    if "all" in c or "any" in c:
        k = "all" if "all" in c else "any"
        return isinstance(c[k], list) and all(_valid_cond(x, depth + 1) for x in c[k])
    if "not" in c:
        return _valid_cond(c["not"], depth + 1)
    return isinstance(c.get("fact"), str) and c.get("op") in _OPS


def _validate(obj) -> dict | None:
    if not isinstance(obj, dict):
        return None
    if obj.get("decision") not in ("APPROVE", "HOLD", "DECLINE") or obj.get("reason") not in _REASONS:
        return None
    if not isinstance(obj.get("stop"), bool) or not _valid_cond(obj.get("when")):
        return None
    freeze = obj.get("freeze") is True and obj["decision"] == "DECLINE"
    return {"when": obj["when"], "decision": obj["decision"], "reason": obj["reason"],
            "freeze": freeze, "stop": obj["stop"]}


async def llm_compile(text: str) -> dict | None:
    if not enabled():
        return None
    try:
        client = _get_client()
        resp = await asyncio.wait_for(client.beta.messages.create(
            model=MODEL,
            max_tokens=4000,
            system=SYSTEM,
            output_config={"effort": "low"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": f"Rule text:\n{text}"}],
        ), TIMEOUT_S)
    except Exception as e:  # timeout, network, API error: the caller degrades gracefully
        log.warning("LLM compile failed: %r", e)
        return None
    if resp.stop_reason == "refusal":
        log.warning("LLM refused rule text")
        return None
    out = "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", "") == "text")
    m = re.search(r"\{.*\}", out, re.S)
    if not m:
        return None
    try:
        return _validate(json.loads(m.group(0)))
    except json.JSONDecodeError:
        return None
