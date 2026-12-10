"""Diagnose the Claude fallback step by step.   python -m tests.check_llm"""
import asyncio
import json
import os

from app import llm

TEXT = ("If the customer's risk score is 80 or more, decline it as an account takeover "
        "and don't check any further rules.")


async def main():
    key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        print("STEP 1 FAIL: ANTHROPIC_API_KEY is not set in this terminal.")
        print('  Fix: export ANTHROPIC_API_KEY="sk-ant-..."   (in this same window), then run again.')
        return
    print(f"STEP 1 OK: key found ({key[:10]}..., {len(key)} chars)")
    if not key.startswith("sk-ant-"):
        print("  Warning: key does not start with sk-ant- ; check you copied the whole key.")
    if not llm.enabled():
        print("STEP 2 FAIL: LLM disabled (NW_LLM=off?)")
        return
    print(f"STEP 2 OK: calling model {llm.MODEL} (timeout {llm.TIMEOUT_S}s) ...")
    try:
        resp = await asyncio.wait_for(llm._get_client().beta.messages.create(
            model=llm.MODEL, max_tokens=4000, system=llm.SYSTEM,
            output_config={"effort": "low"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            messages=[{"role": "user", "content": f"Rule text:\n{TEXT}"}]), 30)
    except Exception as e:
        print(f"STEP 3 FAIL: API call error -> {type(e).__name__}: {e}")
        return
    print(f"STEP 3 OK: stop_reason={resp.stop_reason}")
    text = "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", "") == "text")
    print("  raw model text:", text[:800])
    result = await llm.llm_compile(TEXT)
    if result is None:
        print("STEP 4 FAIL: model answered but the JSON did not pass validation (see raw text above).")
    else:
        print("STEP 4 OK: compiled rule ->", json.dumps(result))


asyncio.run(main())
