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

**Several matched rules (organizer clarification).** The strictest decision wins (DECLINE > HOLD > APPROVE). `reason_codes` holds the reasons of only those matched rules whose decision is the winning one, in evaluation order, and leaves out `NONE` when there are other reason codes. `matched_rules` still lists every matched rule. See `run_rules` in `app/rules.py`.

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

## Stack & AI credits

**Stack**
- Language: Python 3.12
- Web framework: [FastAPI](https://fastapi.tiangolo.com/), served by [Uvicorn](https://www.uvicorn.org/)
- HTTP client (tests and replay): [httpx](https://www.python-httpx.org/)
- Tests: [pytest](https://pytest.org/)
- Hosting: [Render](https://render.com/), a single web service from `render.yaml`
- Rule-text LLM fallback (optional, runtime): Claude (`claude-opus-5-5`) via the [Anthropic Python SDK](https://github.com/anthropics/anthropic-sdk-python). It runs only when the deterministic parser is unsure and `ANTHROPIC_API_KEY` is set. The deployed service runs without it.

**AI assistant**
- Built with the help of **Claude Code** (Anthropic, Claude Opus 5.5). It was used to read and summarise the problem documents, design the architecture, write the code, tests and replay harness, debug, and prepare the deployment config.
- I, Mahedi (GitHub: Mahediakash), directed the work: I chose the stack and approach, ran and checked every test locally and against the deployed service, deployed it on Render, and applied the organizer clarifications.
