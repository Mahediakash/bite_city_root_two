"""Night Watch: real-time rule engine for Byte City Bank.  GET /health, POST /decide."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .session import Store

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")

store = Store()


async def _janitor():
    while True:
        await asyncio.sleep(600)
        store.evict_idle()


@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(_janitor())
    yield
    task.cancel()


app = FastAPI(title="Night Watch", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/decide")
async def decide(request: Request):
    raw = await request.body()
    try:
        ev = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return JSONResponse({"error": "MALFORMED_JSON"}, status_code=400)
    if not isinstance(ev, dict):
        return JSONResponse({"error": "MALFORMED_JSON"}, status_code=400)
    status, body = await store.handle(ev)
    return JSONResponse(body, status_code=status)
