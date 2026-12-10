"""Replay a night file against the service and diff every graded field.

    python -m tests.replay tests/fixtures/night0.json            # in-process
    python -m tests.replay tests/fixtures/night0.json --url https://your-service.onrender.com

Deliveries are sent in file order. Consecutive deliveries of an "ooo" wave that share a block
are sent concurrently with a small stagger, as the grader does; everything else is sequential.
A fresh session_id is used per run so you can replay against a live server repeatedly.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid

import httpx

GRADED = ("decision", "reason_codes", "matched_rules", "actions", "balance_after")


def diff(expected_status, expected, status, got) -> list[str]:
    errs = []
    if status != expected_status:
        errs.append(f"status {status} != {expected_status}")
    if "error" in expected or "error" in (got or {}):
        if (got or {}).get("error") != expected.get("error"):
            errs.append(f"error {got.get('error')!r} != {expected.get('error')!r}")
        return errs
    for k in GRADED:
        if k in expected and expected.get(k) != got.get(k):
            errs.append(f"{k}: {got.get(k)!r} != {expected.get(k)!r}")
    for k, v in (expected.get("facts") or {}).items():
        gv = (got.get("facts") or {}).get(k, "<absent>")
        if gv != v or type(gv) is not type(v):
            errs.append(f"facts.{k}: {gv!r} != {v!r}")
    return errs


async def replay(path: str, url: str | None, verbose: bool) -> int:
    night = json.load(open(path))
    sid = f"{night['deliveries'][0]['event']['session_id']}-{uuid.uuid4().hex[:8]}"
    if url:
        client = httpx.AsyncClient(base_url=url, timeout=10)
    else:
        from app.main import app
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=10)

    async def send(d, delay):
        await asyncio.sleep(delay)
        ev = dict(d["event"], session_id=sid)
        r = await client.post("/decide", content=json.dumps(ev))
        return d, r.status_code, r.json()

    groups, cur = [], []
    for d in night["deliveries"]:
        key = (d.get("wave"), d.get("block")) if d.get("wave") == "ooo" else None
        if cur and key is not None and key == cur[0][0]:
            cur.append((key, d))
        else:
            if cur:
                groups.append(cur)
            cur = [(key, d)]
    if cur:
        groups.append(cur)

    failures = 0
    for g in groups:
        results = await asyncio.gather(*(send(d, i * 0.05) for i, (_, d) in enumerate(g)))
        for d, status, body in results:
            ev = d["event"]
            errs = diff(d["status"], d["body"], status, body)
            tag = "OK " if not errs else "BAD"
            failures += bool(errs)
            print(f"{tag} seq={ev['seq']:<3} {ev['type']:<16} -> {status} {body.get('decision', body.get('error'))}")
            for e in errs:
                print(f"      {e}")
            if verbose and body.get("explanation"):
                print(f"      {body['explanation']}")
    await client.aclose()
    print(f"\n{len(night['deliveries']) - failures}/{len(night['deliveries'])} deliveries match")
    return 1 if failures else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("night")
    ap.add_argument("--url")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    try:
        sys.exit(asyncio.run(replay(a.night, a.url, a.verbose)))
    except httpx.ConnectError:
        print(f"\nCannot reach {a.url}. Is the server running?\n"
              "Start it in another terminal:  .venv/bin/uvicorn app.main:app --port 8000 --workers 1")
        sys.exit(2)
