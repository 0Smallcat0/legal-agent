"""An outside free model that writes the page's answer, with the Space's own as backup.

It is 60 times the size of the Space's own model and better in 19 of 21 blind
comparisons (evals/RESULTS.md §16); it also costs no visitor any GPU time.

Off unless the owner sets the secret OPENROUTER_API_KEY: with it a visitor's
question leaves the Space for OpenRouter and the company that runs the model,
which may keep it. So the page says so above the input box (`NOTICE`), and
numbers that identify a person are taken out before anything is sent.

Same shape as hf_llm.stream: a generator of the text so far. The same check of
citations runs over the result.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import threading
import time
import urllib.request

URL = "https://openrouter.ai/api/v1/chat/completions"
# Answered 25 of 25 test questions (2026-12-23: first word after 0.6-1.7 s, done in 7-32 s).
MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"
SECONDS = 45            # then what is there gets checked and shown, or the own model writes
DAILY = 600             # the account's free limit is 1,000 requests a day
NOTICE = ("說明由外面的免費 AI(OpenRouter 上的 NVIDIA 模型)寫,你的問題會傳給這兩家公司,"
          "可能被留存或拿去訓練模型。身分證字號、電話、信箱會先遮掉;請不要寫真實姓名和地址。")

_PRIVATE = [
    (re.compile(r"(?<![A-Za-z0-9])[A-Za-z][1289]\d{8}(?!\d)"), "(證號)"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "(信箱)"),
    (re.compile(r"(?<!\d)(?:\+?886[- ]?|0)\d{1,3}[- ]?\d{3,4}[- ]?\d{3,4}(?!\d)"), "(電話)"),
    (re.compile(r"(?<!\d)\d{10,16}(?!\d)"), "(號碼)"),
]
_lock = threading.Lock()
_used = {"day": "", "n": 0}


def ready() -> bool:
    return bool(os.environ.get("OPENROUTER_API_KEY", "").strip())


def masked(text: str) -> str:
    for pattern, word in _PRIVATE:
        text = pattern.sub(word, text)
    return text


def _take() -> bool:
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    with _lock:
        if _used["day"] != today:
            _used.update(day=today, n=0)
        if _used["n"] >= DAILY:
            return False
        _used["n"] += 1
        return True


def stream(prompt: str):
    if not _take():
        raise RuntimeError("outside model: daily limit reached")
    body = {"model": MODEL, "messages": [{"role": "user", "content": masked(prompt)}],
            "max_tokens": 1500, "temperature": .2, "stream": True, "reasoning": {"enabled": False}}
    request = urllib.request.Request(URL, data=json.dumps(body).encode(), headers={
        "Authorization": "Bearer " + os.environ["OPENROUTER_API_KEY"].strip(),
        "Content-Type": "application/json"})
    start, text, shown = time.monotonic(), "", 0.0
    with urllib.request.urlopen(request, timeout=20) as reply:
        for line in reply:
            if time.monotonic() - start > SECONDS:
                raise TimeoutError("outside model: too slow")
            line = line.decode("utf-8").strip()
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            data = json.loads(line[6:])
            if data.get("error"):
                raise RuntimeError(f"outside model: {str(data['error'])[:200]}")
            for choice in data.get("choices", []):
                text += (choice.get("delta") or {}).get("content") or ""
            if text and time.monotonic() - shown > .25:
                shown = time.monotonic()
                yield text
    if not text:
        raise RuntimeError("outside model: empty answer")
    yield text
