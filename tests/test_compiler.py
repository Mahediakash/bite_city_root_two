"""Compile orchestration: parser first, LLM for refusals, lenient parse when the LLM is unavailable."""
import asyncio

from app import compiler, llm

RISK = "If the customer's risk score is 80 or more, decline it as an account takeover and don't check any further rules."
GOOD = "If the amount is 50000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest."


def ruleset(*texts):
    return {"version": "v", "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": f"R{i}", "priority": i, "enabled": True, "text": t} for i, t in enumerate(texts)]
            + [{"id": "OFF", "priority": 0, "enabled": False, "text": "gibberish"}]}


def test_llm_used_only_when_parser_refuses(monkeypatch):
    calls = []

    async def fake(text):
        calls.append(text)
        return {"when": {"fact": "x.undefined", "op": "gte", "value": 80}, "decision": "DECLINE",
                "reason": "ACCOUNT_TAKEOVER", "freeze": False, "stop": True}
    monkeypatch.setattr(llm, "llm_compile", fake)
    compiler._cache.clear()
    rs = asyncio.run(compiler.compile_ruleset(ruleset(GOOD, RISK)))
    assert [r.source for r in rs.rules] == ["parser", "llm"]
    assert calls == [RISK]
    assert [r.id for r in rs.rules] == ["R0", "R1"]  # disabled rule skipped, never compiled


def test_lenient_when_llm_unavailable(monkeypatch):
    async def none(text):
        return None
    monkeypatch.setattr(llm, "llm_compile", none)
    compiler._cache.clear()
    rs = asyncio.run(compiler.compile_ruleset(ruleset(RISK)))
    r = rs.rules[0]
    assert r.source == "lenient" and r.decision == "DECLINE" and r.stop is True
    assert r.when["fact"] == "x.undefined"   # reads as missing, so the rule never matches


def test_uncompilable_outcome_gives_none(monkeypatch):
    async def none(text):
        return None
    monkeypatch.setattr(llm, "llm_compile", none)
    compiler._cache.clear()
    assert asyncio.run(compiler.compile_ruleset(ruleset("Watch this one closely."))) is None
