"""Compiled rulesets and the condition evaluator (Rule Language §1.1-1.4)."""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field

from .common import SEVERITY, isint, jtype, strict_eq


@dataclass
class Rule:
    id: str
    priority: int
    when: dict
    decision: str
    reason: str
    freeze: bool
    stop: bool
    source: str = "parser"


@dataclass
class Ruleset:
    version: str
    default_decision: str
    default_reason: str
    rules: list[Rule] = field(default_factory=list)   # enabled only, in evaluation order

    @property
    def reads(self) -> list[str]:
        out: list[str] = []
        for r in self.rules:
            for f in condition_facts(r.when):
                if f not in out:
                    out.append(f)
        return out


def sort_key(rule_json: dict):
    return (rule_json.get("priority", 0), str(rule_json.get("id", "")))


def condition_facts(c: dict) -> list[str]:
    if "all" in c:
        return [f for x in c["all"] for f in condition_facts(x)]
    if "any" in c:
        return [f for x in c["any"] for f in condition_facts(x)]
    if "not" in c:
        return condition_facts(c["not"])
    return [c["fact"]]


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


def evaluate(c: dict, get) -> bool:
    if "all" in c:
        return all(evaluate(x, get) for x in c["all"])
    if "any" in c:
        return any(evaluate(x, get) for x in c["any"])
    if "not" in c:
        return not evaluate(c["not"], get)
    op, val = c["op"], c.get("value")
    f = get(c["fact"])
    if op == "is_missing":
        return f is None
    if f is None:
        return False
    if op == "eq":
        return strict_eq(f, val)
    if op == "neq":
        return jtype(f) == jtype(val) and f != val
    if op in ("gt", "gte", "lt", "lte"):
        if jtype(f) != "num" or not isint(val):
            return False
        return {"gt": f > val, "gte": f >= val, "lt": f < val, "lte": f <= val}[op]
    if op == "in":
        return isinstance(val, list) and any(strict_eq(f, x) for x in val)
    if op == "not_in":
        return isinstance(val, list) and not any(strict_eq(f, x) for x in val)
    if op == "contains_any":
        if not isinstance(f, str) or not isinstance(val, list):
            return False
        hay = _norm(f)
        return any(isinstance(x, str) and _norm(x) in hay for x in val)
    return False


def run_rules(rs: Ruleset, get):
    """Evaluate in order; return (decision, reason_codes, matched rules)."""
    matched: list[Rule] = []
    for r in rs.rules:
        if evaluate(r.when, get):
            matched.append(r)
            if r.stop:
                break
    if not matched:
        return rs.default_decision, [rs.default_reason], matched
    # Organizer clarifications: the strictest decision wins (DECLINE > HOLD > APPROVE);
    # reason_codes come only from matched rules whose decision is that winning decision;
    # when there are several reason codes including NONE, NONE is left out.
    decision = max((r.decision for r in matched), key=lambda d: SEVERITY[d])
    reasons: list[str] = []
    for r in matched:
        if r.decision == decision and r.reason not in reasons:
            reasons.append(r.reason)
    if len(reasons) > 1 and "NONE" in reasons:
        reasons.remove("NONE")
    return decision, reasons, matched
