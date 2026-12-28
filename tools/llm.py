#!/usr/bin/env python3
"""Minimal DashScope chat helper shared by the incremental section updaters."""

from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path

ENV = Path("/Users/shanfu/cc/.baoyu-skills/.env")
URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"


def load_key() -> str:
    for line in ENV.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("DASHSCOPE_API_KEY="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise RuntimeError("DASHSCOPE_API_KEY not found")


def complete(key: str, prompt: str, *, model: str = "qwen-plus",
             temperature: float = 0, max_tokens: int = 4096,
             retries: int = 3, timeout: int = 120) -> str:
    """Send one chat completion and return the message text."""
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        request = urllib.request.Request(
            URL,
            data=json.dumps(payload).encode(),
            headers={"Authorization": f"Bearer {key}",
                     "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                data = json.load(response)
            return (data["choices"][0]["message"]["content"] or "").strip()
        except Exception as error:  # noqa: BLE001 - retry any transport/API error
            last_error = error
            time.sleep(2 * attempt)
    raise RuntimeError(f"DashScope request failed: {last_error}")
