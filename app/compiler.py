"""Turns a ruleset (JSON + English texts) into a Ruleset: parser first, LLM second, lenient parser last."""
from __future__ import annotations

import asyncio
import json
import logging

from . import llm
from .parser import ParseFail, parse_rule
from .rules import Rule, Ruleset, sort_key

log = logging.getLogger("nightwatch.compiler")

_cache: dict[str, asyncio.Future] = {}


async def _compile_text(text: str) -> tuple[dict, str] | None:
    try:
        return parse_rule(text), "parser"
    except ParseFail as e:
        log.info("parser unsure (%s): %s", e, text)
    res = await llm.llm_compile(text)
    if res is not None:
        return res, "llm"
    try:
        return parse_rule(text, lenient=True), "lenient"
    except ParseFail as e:
        log.warning("cannot compile rule (%s): %s", e, text)
        return None


async def compile_text(text: str):
    fut = _cache.get(text)
    if fut is None:
        fut = asyncio.ensure_future(_compile_text(text))
        _cache[text] = fut
    res = await fut
    if res is None or res[1] == "lenient":
        _cache.pop(text, None)  # let a later ruleset retry the LLM
    return res


async def compile_ruleset(rs: dict) -> Ruleset | None:
    """None means COMPILATION_FAILED."""
    try:
        default = rs["default"]
        enabled = sorted((r for r in rs["rules"] if r.get("enabled") is not False), key=sort_key)
        texts = [r.get("text") for r in enabled]
        if any(not isinstance(t, str) for t in texts):
            return None
        results = await asyncio.gather(*(compile_text(t) for t in texts))
        if any(r is None for r in results):
            return None
        rules = []
        for rj, (c, source) in zip(enabled, results):
            rules.append(Rule(id=str(rj["id"]), priority=rj.get("priority", 0), when=c["when"],
                              decision=c["decision"], reason=c["reason"], freeze=bool(c["freeze"]),
                              stop=bool(c["stop"]), source=source))
            log.info("compiled %s via %s: %s", rj["id"], source, json.dumps(c, ensure_ascii=False))
        return Ruleset(str(rs.get("version")), default.get("decision", "APPROVE"),
                       default.get("reason", "NONE"), rules)
    except Exception:
        log.exception("ruleset compile crashed")
        return None
