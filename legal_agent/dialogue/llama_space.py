"""Qwen4-35B on a ZeroGPU Space, through llama.cpp.

The same weights in transformers write 7 tokens a second there; llama-server
writes 119, and starts inside the GPU call in 4.5 s because the file already
lies in the host's memory (measured 2026-12-27, evals/RESULTS.md §18). So the
server is started by the first question a worker gets and kept while the worker
lives. Its 20 GB word table stays in ordinary memory, which leaves 25 GB for
the 48 GB card a visitor's normal quota buys.

Nothing here is needed anywhere but on the Space: `ready()` says whether it can run.
"""
from __future__ import annotations

import ctypes
import glob
import json
import os
import signal
import socket
import subprocess
import tarfile
import threading
import time
import urllib.request
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from legal_agent.dialogue import written

try:            # must be imported before torch on a ZeroGPU host
    import spaces
except ImportError:
    spaces = None

BUILD = "b13723"
REPO = "unsloth/Qwen4-35B-A3B-GGUF"
FILES = tuple(f"UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-0000{i}-of-00002.gguf" for i in (1, 2))
MODEL_ID = "Qwen4-35B-A3B (Q4_K_XL)"
# ZeroGPU admits a call against 1.5 times this, 60 s, and charges the seconds used,
# about 27, so three a day without an account. The longest of 274 answers needs 32.
GPU_SECONDS = 40
STOP_AFTER = GPU_SECONDS - 1.5      # what is written by then counts
MAX_TOKENS = 1500                   # thinking and answer together, of one turn
THINK_TOKENS = 1000                 # then it has to answer
READ_AGAIN = 120                    # seconds between two readings that keep the weights in memory
THINK_END = "\n\nEnough. Now the lines asked for."

_paths: dict[str, str] = {}
_server: list = [None, 0]           # process, port; one pair per ZeroGPU worker


def ready() -> bool:
    return spaces is not None and bool(os.environ.get("SPACE_ID"))


def prepare(folder: str = "/tmp/llama") -> None:
    """Program and weights on disk, the weights read once so that they are in memory. About a minute."""
    from huggingface_hub import hf_hub_download

    Path(folder).mkdir(parents=True, exist_ok=True)
    for name in (f"llama-{BUILD}-bin-ubuntu-cuda-12.8-x64", f"cudart-llama-{BUILD}-bin-ubuntu-cuda-12.8-x64"):
        url = f"https://github.com/ggml-org/llama.cpp/releases/download/{BUILD}/{name}.tar.gz"
        with urllib.request.urlopen(url, timeout=120) as r, tarfile.open(fileobj=r, mode="r|gz") as tar:
            tar.extractall(folder, filter="data")
    files = [hf_hub_download(REPO, name) for name in FILES]
    print(f"qwen4: weights read in {_read(files):.0f}s", flush=True)
    threading.Thread(target=_keep, args=(files,), daemon=True).start()
    program = glob.glob(folder + "/**/llama-server", recursive=True)[0]
    libraries = {os.path.dirname(p) for p in glob.glob(folder + "/**/*.so*", recursive=True)}
    _paths.update(program=program, libraries=":".join(sorted(libraries)), model=files[0])


def _read(files: list[str]) -> float:
    start = time.monotonic()
    for path in files:
        with open(path, "rb", buffering=0) as f:
            while f.read(1 << 26):
                pass
    return time.monotonic() - start


def _keep(files: list[str]) -> None:
    """Hold the weights in the host's memory. After five idle hours they had fallen out of it, and the
    first two visitors waited in vain (2026-12-28). Locked when the host allows it, else read again and again."""
    libc = ctypes.CDLL("libc.so.6", use_errno=True)
    libc.mmap.restype = ctypes.c_void_p
    libc.mmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_long]
    libc.mlock.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
    locked = 0
    for path in files:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            place = libc.mmap(None, size, 1, 1, f.fileno(), 0)      # PROT_READ, MAP_SHARED
        locked += place not in (None, ctypes.c_void_p(-1).value) and libc.mlock(place, size) == 0
    print(f"qwen4: {locked} of {len(files)} files locked in memory", flush=True)
    while locked < len(files):
        time.sleep(READ_AGAIN)
        seconds = _read(files)
        if seconds > 15:
            print(f"qwen4: weights had left the memory, read again in {seconds:.0f}s", flush=True)


def _die_with_parent() -> None:     # an orphan would hold the card's memory
    ctypes.CDLL("libc.so.6").prctl(1, signal.SIGKILL)


def _port(deadline: float) -> int:
    process, port = _server
    if process is not None and process.poll() is None:
        return port
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    process = subprocess.Popen(
        [_paths["program"], "-m", _paths["model"], "--host", "127.0.0.1", "--port", str(port), "-ngl", "all", "-c", "24576",
         "-np", str(written.READERS), "--kv-unified", "-t", "8", "--jinja", "--no-warmup", "--no-webui", "--reasoning-budget", str(THINK_TOKENS),
         "--reasoning-budget-message", THINK_END],
        env={**os.environ, "LD_LIBRARY_PATH": _paths["libraries"]}, preexec_fn=_die_with_parent,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _server[:] = [process, port]
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"llama-server ended with {process.returncode}")
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1)
            return port
        except OSError:
            time.sleep(.05)
    raise TimeoutError("llama-server was not up in time")


def _lines(port: int, messages: list[dict], deadline: float) -> Iterator[tuple[str, str]]:
    """(thinking, answer) so far."""
    body = {"messages": messages, "stream": True, "max_tokens": MAX_TOKENS,
            "temperature": .6, "top_p": .95, "top_k": 20, "chat_template_kwargs": {"reasoning_effort": "low"}}
    request = urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions", json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
    thought = text = ""
    with urllib.request.urlopen(request, timeout=15) as reply:
        for line in reply:
            if line.startswith(b"data: {"):
                for choice in json.loads(line[6:]).get("choices") or []:
                    delta = choice.get("delta") or {}
                    thought += delta.get("reasoning_content") or ""
                    text += delta.get("content") or ""
                yield thought, text
            if time.monotonic() > deadline:
                return


def _stream(question: str, choice: dict, articles: list) -> Iterator[tuple[str, str]]:
    """See `written.talk`: the first turn so far, and the sentence that may be shown."""
    start = time.monotonic()
    port = _port(start + STOP_AFTER)
    log = [f"up {time.monotonic() - start:.1f}s"]

    def chat(messages: list[dict]) -> Iterator[str]:
        thought = text = ""
        shown = 0.0
        for thought, text in _lines(port, messages, start + STOP_AFTER):  # noqa: B007 - both are used below
            if text and time.monotonic() - shown > .2:
                shown = time.monotonic()
                yield text
        log.append(f"{time.monotonic() - start:.1f}s, thought {len(thought)}, wrote {len(text)} characters")
        yield text

    def chats(many: list[list[dict]]) -> list[str]:
        with ThreadPoolExecutor(len(many)) as pool:
            return list(pool.map(lambda messages: list(chat(messages))[-1], many))

    yield from written.talk(chat, chats, question, choice, articles,
                            lambda: start + STOP_AFTER - time.monotonic())
    print("qwen4: " + "; ".join(log), flush=True)


if spaces is not None:
    _stream = spaces.GPU(duration=GPU_SECONDS)(_stream)


class Model:
    model_id = MODEL_ID

    def __init__(self) -> None:
        prepare()

    @staticmethod
    def answer(question: str, choice: dict, articles: list) -> Iterator[tuple[str, str]]:
        return _stream(question, choice, articles)
