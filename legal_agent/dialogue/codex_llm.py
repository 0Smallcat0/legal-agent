"""OpenAI Codex CLI backend (config.LLM_PROVIDER = "codex").

For someone who already pays for ChatGPT: `codex` runs on that plan, with no
API key and no per-question charge. evals/realq is why it exists: the answers
are only as good as the model that writes them, and a 7B or 35B open model lost
to ChatGPT there. The question is sent to OpenAI, as typing it into ChatGPT is;
the Ollama backend keeps it on this machine.

A plain str->str `llm`, like every backend. The call runs in an empty folder,
read-only, without web search: it can use the prompt and nothing else.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from legal_agent import config


def codex_path() -> str | None:
    return shutil.which("codex.cmd") or shutil.which("codex")


def codex_llm(model: str | None = None, effort: str = "medium", timeout: int = 240) -> Callable[[str], str]:
    model = model or config.CODEX_MODEL

    def llm(prompt: str) -> str:
        exe = codex_path()
        if exe is None:
            raise RuntimeError("找不到 codex 指令,請先安裝 Codex CLI 並登入")
        with tempfile.TemporaryDirectory(prefix="legal-codex-", ignore_cleanup_errors=True) as folder:
            out = Path(folder) / "answer.txt"
            work = Path(folder) / "empty"
            work.mkdir()
            command = [
                exe, "exec", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config",
                "-m", model, "-s", "read-only", "-c", 'web_search="disabled"',
                "-c", f'model_reasoning_effort="{effort}"', "-C", str(work), "-o", str(out), "-",
            ]
            hidden = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
            for _ in range(2):      # the CLI sometimes hangs or returns nothing
                process = subprocess.Popen(
                    command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **hidden)
                try:
                    process.communicate(prompt.encode("utf-8"), timeout=timeout)
                except subprocess.TimeoutExpired:
                    _kill(process)
                    continue
                text = out.read_text(encoding="utf-8").strip() if out.exists() else ""
                if text:
                    return text
        raise RuntimeError("Codex 沒有回覆")

    llm.review = True
    return llm


def _kill(process: subprocess.Popen) -> None:
    if sys.platform == "win32":     # codex.cmd is a wrapper; its child must go too
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
    else:
        process.kill()
    process.wait()
