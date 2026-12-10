"""Parser phrasing tests. Each case: text -> expected compiled rule, or None = parser must refuse
(it is then sent to the LLM). A confident wrong answer is the one outcome that must never happen."""
import pytest

from app.parser import ParseFail, parse_rule


def L(f, op, v=None):
    return {"fact": f, "op": op, "value": v}


def R(when, decision, reason, stop, freeze=False):
    return {"when": when, "decision": decision, "reason": reason, "freeze": freeze, "stop": stop}


CASES = [
    ("If more than 3 different accounts sent transfers to this payee in the 15 minutes before this one, counting this one too, hold it for the analysts as mule activity and keep checking the rest.",
     R(L("f.senders_15m", "gt", 3), "HOLD", "MULE_ACTIVITY", False)),
    ("Hold it as mule activity and keep checking the rest when the number of different sending accounts among transfers to the same payee account in the 60 minutes before this event is at least 4.",
     R(L("f.payers_60m", "gte", 4), "HOLD", "MULE_ACTIVITY", False)),
    ("If the card has been used for 3 or more card payments in the 10 minutes before this one, decline it as card testing and don't check any further rules.",
     R(L("f.card_count_10m", "gte", 3), "DECLINE", "CARD_TESTING", True)),
    ("Decline it as card testing, freeze the account, and don't check any further rules if there were at least 2 card payments of 100 Taka or less on the same card in the 10 minutes before this one.",
     R(L("f.small_card_10m", "gte", 2), "DECLINE", "CARD_TESTING", True, True)),
    ("If the customer has been inactive for 365 days or more and the amount is at least 20000 Taka, decline it as a dormant reactivation and keep checking the rest.",
     R({"all": [L("event.customer.last_active_days", "gte", 365), L("event.amount", "gte", 20000)]}, "DECLINE", "DORMANT_REACTIVATION", False)),
    ("Hold it for the analysts as a social engineering scam and keep checking the rest when both of these hold: the customer is aged 60 or more, and the memo contains any of these, ignoring case: \"invest\", \"lottery\", \"prize\".",
     R({"all": [L("event.customer.age_band", "eq", "60+"), L("event.memo", "contains_any", ["invest", "lottery", "prize"])]}, "HOLD", "SOCIAL_ENGINEERING_SCAM", False)),
    ("If the customer is aged 60 or more and the memo contains any of these, ignoring case: \"invest\", \"lottery\", \"prize\", hold it for the analysts as a social engineering scam and keep checking the rest.",
     R({"all": [L("event.customer.age_band", "eq", "60+"), L("event.memo", "contains_any", ["invest", "lottery", "prize"])]}, "HOLD", "SOCIAL_ENGINEERING_SCAM", False)),
    ("If it is not the case that the transfer was made from the customer's home city, and the amount is more than 40000, hold it as an account takeover and keep checking the rest.",
     R({"all": [{"not": L("txn.geo_is_home", "eq", True)}, L("event.amount", "gt", 40000)]}, "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("Approve it with no fraud reason and don't check any further rules if the payee's bank is \"Byte City Bank\".",
     R(L("event.counterparty.bank", "eq", "Byte City Bank"), "APPROVE", "NONE", True)),
    ("If the rail is one of \"RTGS\", \"BEFTN\" and the amount is at least 100000 Taka, hold it for the analysts as an account takeover and keep checking the rest.",
     R({"all": [L("event.rail", "in", ["RTGS", "BEFTN"]), L("event.amount", "gte", 100000)]}, "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("If the merchant's country is none of these: \"BD\", and it was made online, decline it as card testing and keep checking the rest.",
     R({"all": [L("event.merchant.country", "not_in", ["BD"]), L("event.entry_mode", "eq", "ONLINE")]}, "DECLINE", "CARD_TESTING", False)),
    ("Decline it as an account takeover and don't check any further rules when the last password reset was 30 minutes ago or less and the reset method is \"CALL_CENTER\".",
     None),
    ("If the customer's password was reset 30 minutes ago or less, and the method of the customer's latest password reset is \"CALL_CENTER\", decline it as an account takeover and don't check any further rules.",
     R({"all": [L("f.mins_since_reset", "lte", 30), L("f.last_reset_method", "eq", "CALL_CENTER")]}, "DECLINE", "ACCOUNT_TAKEOVER", True)),
    ("If the total amount of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from this account in the 60 minutes before this one is 50000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.",
     R(L("f.out_sum_60m", "gte", 50000), "HOLD", "MULE_ACTIVITY", False)),
    ("If the number of failed logins by the customer in the 15 minutes before this event is 3 or more, hold it as an account takeover and keep checking the rest.",
     R(L("f.undefined_count_15m", "gte", 3), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("If the customer's risk score is 80 or more, decline it as an account takeover and don't check any further rules.",
     None),
    ("Hold it for the analysts as mule activity and keep checking the rest when any one of these is true: the amount is 200000 or more, the account has made 5 or more MFS cash-outs in the 10 minutes before this one, or the payee is new.",
     R({"any": [L("event.amount", "gte", 200000), L("f.cashouts_10m", "gte", 5), L("counterparty.is_new", "eq", True)]}, "HOLD", "MULE_ACTIVITY", False)),
    ("Hold it for the analysts as mule activity and keep checking the rest when any one of these is true: the amount is 200000 or more, the account has made 5 or more MFS cash-outs in the 10 minutes before this one, or it's a transfer to a payee they have never paid before.",
     R({"any": [L("event.amount", "gte", 200000), L("f.cashouts_10m", "gte", 5), L("counterparty.is_new", "eq", True)]}, "HOLD", "MULE_ACTIVITY", False)),
    ("If the amount is the number 1, approve it with no fraud reason and keep checking the rest.",
     R(L("event.amount", "eq", 1), "APPROVE", "NONE", False)),
    ("If the memo is missing or null and the amount is less than 500, approve it with no fraud reason and keep checking the rest.",
     R({"all": [L("event.memo", "is_missing"), L("event.amount", "lt", 500)]}, "APPROVE", "NONE", False)),
    ("If the amount is at least 30000 Taka and the account's available balance is no more than 35000, decline it as an account takeover and keep checking the rest.",
     R({"all": [L("event.amount", "gte", 30000), L("account.balance", "lte", 35000)]}, "DECLINE", "ACCOUNT_TAKEOVER", False)),
    ("If the amount is at least 300 percent of the customer's average monthly outgoing amount, hold it for the analysts as an account takeover and keep checking the rest.",
     R(L("txn.amount_pct_of_monthly_avg", "gte", 300), "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("If the customer moved the account to a new device 20 minutes ago or less, and the amount is 10000 Taka or more, hold it as an account takeover and keep checking the rest.",
     R({"all": [L("f.mins_since_device_change", "lte", 20), L("event.amount", "gte", 10000)]}, "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("Decline it as mule activity and keep checking the rest if the customer added this payee as a beneficiary 10 minutes ago or less.",
     R(L("counterparty.mins_since_beneficiary_add", "lte", 10), "DECLINE", "MULE_ACTIVITY", False)),
    ("If elderly customers send it by RTGS, hold it for the analysts as a social engineering scam and keep checking the rest.",
     None),
    ("If the customer is in the elderly segment, and the transfer is sent by RTGS, hold it for the analysts as a social engineering scam and keep checking the rest.",
     R({"all": [L("event.customer.segment", "eq", "ELDERLY"), L("event.rail", "eq", "RTGS")]}, "HOLD", "SOCIAL_ENGINEERING_SCAM", False)),
    ("If the hour is 1 or more and the hour is 4 or less, hold it for the analysts as an account takeover and keep checking the rest.",
     R({"all": [L("txn.hour", "gte", 1), L("txn.hour", "lte", 4)]}, "HOLD", "ACCOUNT_TAKEOVER", False)),
    ("If the largest amount among the card payments on the same card in the 120 minutes before this one, including this one, is 50000 or more, hold it as card testing and keep checking the rest.",
     R(L("f.card_max_120m", "gte", 50000), "HOLD", "CARD_TESTING", False)),
    ("If the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the same account in the 10 minutes before this one, including this one, is 3 or more, hold it as mule activity and keep checking the rest.",
     R(L("f.undefined_count_10m_inc", "gte", 3), "HOLD", "MULE_ACTIVITY", False)),
    ("If all of an empty list of conditions are met, which is always true, approve it with no fraud reason and keep checking the rest.",
     R({"all": []}, "APPROVE", "NONE", False)),
    ("If the merchant category is one of an empty list of values, which is never true, decline it as card testing and keep checking the rest.",
     R(L("event.merchant.category", "in", []), "DECLINE", "CARD_TESTING", False)),
]


@pytest.mark.parametrize("text,expected", CASES)
def test_phrasing(text, expected):
    if expected is None:
        with pytest.raises(ParseFail):
            got = parse_rule(text)
            print(got)
    else:
        assert parse_rule(text) == expected
