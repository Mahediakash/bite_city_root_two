# Night Watch

Real-time fraud rule engine for Byte City Bank (BYTE CITY AI Hackathon, Mission 01).
`GET /health` and `POST /decide`, one JSON event in, one decision out.

## How it works

| Concern | Where | Approach |
|---|---|---|
| Validation | `app/validate.py` | Envelope first, then type fields, then accounts. Invalid events (400) change nothing and don't take their seq's turn. |
| Ordering | `app/session.py` | Per-night reorder buffer. Events are processed strictly in `seq` order. An early event waits; a missing seq is given up after `gap_timeout_ms`; a late copy gets `409 STALE_SEQ`. |
| Idempotency | `app/session.py` | Every response is stored by seq. A duplicate (same payload, `received_at` ignored) gets the stored answer, even after a rules change. A different payload gets `409 PAYLOAD_MISMATCH`. |
| Concurrency | `app/session.py` | One asyncio lock per night. All money moves happen under it, so a 30-request rush can never overdraw. Nights are independent. |
| Ledger and pipeline | `app/session.py` | §10.2 steps 1–7: money in, frozen, funds, rules, hold capacity (per Dhaka hour of `ts`), freeze, apply. Analyst verdicts release or capture holds and mark confirmed-fraud payees. |
| Features | `app/features.py` | Every keyword in the table, computed from the night's full history (including events before the rule existed). |
| Rules | `app/rules.py` | Strict JSON typing: missing or mismatched types make a leaf false, booleans are not numbers, NFC + lower-case for `contains_any`. Priority, then id; `stop` honoured. |
| English → rules | `app/parser.py`, `app/compiler.py`, `app/llm.py` | 1) A deterministic parser that succeeds only when sure. 2) If it refuses, Claude (`claude-opus-5-5`) is given the full keyword table, and its output is schema-checked. 3) If the LLM is unavailable, a lenient parse turns unlinkable leaves into undefined (always missing) facts instead of failing the whole ruleset. Compilation starts as soon as a `RULES_UPDATE` arrives and is cached by rule text. |

**Assumption.** Neither PDF says how decisions combine when several rules match without `stop`. The engine uses the most severe decision (DECLINE > HOLD > APPROVE). `reason_codes` are the matched rules' reasons in evaluation order, deduplicated, with `NONE` dropped when a real reason exists. This is the `run_rules` function in `app/rules.py`.

## Run and test

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest
.venv/bin/uvicorn app.main:app --port 8000 --workers 1
.venv/bin/python -m pytest tests/ -q
.venv/bin/python -m tests.replay tests/fixtures/night0.json -v                 # in-process
.venv/bin/python -m tests.replay tests/fixtures/night0.json --url https://YOUR.onrender.com
.venv/bin/python -m tests.check_llm      # diagnose the Claude fallback (key, credits, model)
```

## Deploy (Render)

New → Blueprint → pick this repo (`render.yaml`). Then set `ANTHROPIC_API_KEY` in the service's Environment tab. Without it, the service still runs on the parser alone. Keep it at **one worker, one instance**.

Optional env vars: `NW_LLM=off`, `NW_LLM_MODEL`, `NW_LLM_TIMEOUT` (seconds, default 6), `LOG_LEVEL`.
