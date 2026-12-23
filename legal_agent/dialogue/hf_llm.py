"""Hugging Face transformers backend (config.LLM_PROVIDER = "hf").

For the public Space, which has no Ollama. On a ZeroGPU host a real GPU exists
only inside a `@spaces.GPU` function, so generation runs there, and the weights
are placed on `cuda` once at startup, as that host requires. Anywhere else the
decorator is absent and the same code runs on whatever device torch finds —
which is how it is measured locally (evals/RESULTS.md §12).

torch and transformers are imported in this module and nowhere else, so the
library, the tests and the Ollama path never need them (`pip install .[space]`).
Like every backend this is a plain str->str `llm`: the citation check, the
honesty tier and the action ladder still run over its output, in code.
"""
from __future__ import annotations

import time
from collections.abc import Callable

from legal_agent import config

try:            # must be imported before torch on a ZeroGPU host
    import spaces
except ImportError:
    spaces = None

# The same cap as the Ollama path (ollama_llm.num_predict), so the measured
# model and the deployed one stop at the same length.
MAX_NEW_TOKENS = 2048
# ZeroGPU admits a call against 1.5 times this, not against the time it ends up
# using: a visitor whose remaining daily quota is below that is refused outright
# (unauthenticated 2 min/day, free account 5), and a call that runs past it is
# aborted. Measured on the Space: 593 tokens in 15.6 s from a 2,703-token
# prompt, 38 tok/s (RESULTS.md §12). 60 s covers the 2,048-token cap (~54 s),
# but is admitted against 90 s: ONE long answer a day for a visitor without an
# account, not two. The page uses the short streamed answer below instead.
GPU_SECONDS = 60
# The page's own answer (dialogue/quick.py): 300-450 tokens with its hidden
# notes, 900 at most; at 25 tokens/s that is 36 s. Admitted
# against 60 s, so two or three fit into the 2 minutes.
STREAM_TOKENS = 900
STREAM_GPU_SECONDS = 40
# The public page (dialogue/cards.py): the model only names the visitor's
# questions and the numbers of the cards, 40-200 tokens. Admitted against 23 s,
# so a visitor without an account gets five a day.
PICK_TOKENS = 260
PICK_GPU_SECONDS = 15
RERANK_LENGTH = 512
# The plain answer (dialogue/plain_answer.py) makes a short call first, to name
# articles; reserving 60 s for it would cost a visitor half his day.
SHORT_TOKENS = 400
SHORT_GPU_SECONDS = 20

_LOADED: dict[str, tuple] = {}


def preload(model_id: str | None = None, **from_pretrained) -> tuple:
    """Load tokenizer + weights once per process. On ZeroGPU this must run at
    import time of the app, outside any request; elsewhere it is just a cache.
    `from_pretrained` is passed through (a local measurement on an 8 GB card
    loads the same weights 4-bit)."""
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    model_id = model_id or config.HF_MODEL
    if model_id in _LOADED:
        return _LOADED[model_id]
    tokenizer = AutoTokenizer.from_pretrained(model_id)
    if from_pretrained:
        model = AutoModelForCausalLM.from_pretrained(model_id, **from_pretrained)
    elif torch.cuda.is_available():     # True under ZeroGPU's startup emulation too
        model = AutoModelForCausalLM.from_pretrained(model_id, dtype=torch.bfloat16)
        model.to("cuda")
    else:
        model = AutoModelForCausalLM.from_pretrained(model_id, dtype=torch.float32)
    model.eval()
    _LOADED[model_id] = (tokenizer, model)
    return _LOADED[model_id]


def preload_reranker(model_id: str) -> tuple:
    """The second look at what was picked (dialogue/cards.py, `look_again`):
    a cross-encoder, 568M weights, on the same GPU as the model that picks."""
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    if model_id not in _LOADED:
        cuda = torch.cuda.is_available()
        model = AutoModelForSequenceClassification.from_pretrained(model_id, dtype=torch.float16 if cuda else torch.float32)
        _LOADED[model_id] = (AutoTokenizer.from_pretrained(model_id), (model.to("cuda") if cuda else model).eval())
    return _LOADED[model_id]


def rescore(pairs: list[tuple[str, str]], model_id: str, batch: int = 64) -> list[float]:
    """0 to 1 for each (question, card)."""
    import torch

    tokenizer, model = _LOADED[model_id]
    order = sorted(range(len(pairs)), key=lambda i: len(pairs[i][0]) + len(pairs[i][1]))
    out = [0.0] * len(pairs)
    with torch.inference_mode():
        for start in range(0, len(order), batch):
            part = order[start:start + batch]
            enc = tokenizer([pairs[i][0] for i in part], [pairs[i][1] for i in part], padding=True,
                            truncation=True, max_length=RERANK_LENGTH, return_tensors="pt").to(model.device)
            for i, x in zip(part, torch.sigmoid(model(**enc).logits[:, 0].float()).tolist(), strict=True):
                out[i] = x
    return out


def _visible(exc: Exception) -> Exception:
    """ZeroGPU hands the caller only the CLASS NAME of an exception raised in
    its GPU worker (the page read 「模型這次沒有執行('RuntimeError')」, 2026-10-21);
    the message reaches only the owner's container log. A `gr.Error` is the one
    kind it passes through whole, so the reason gets wrapped in one."""
    try:
        import gradio as gr
    except ImportError:
        return exc
    return gr.Error(f"{type(exc).__name__}: {exc}"[:300])


def _generate(prompt: str, model_id: str, temperature: float, max_new_tokens: int) -> str:
    try:
        return _generate_unguarded(prompt, model_id, temperature, max_new_tokens)
    except Exception as exc:
        raise _visible(exc) from exc


def _generate_unguarded(prompt: str, model_id: str, temperature: float, max_new_tokens: int) -> str:
    import torch

    tokenizer, model = _LOADED[model_id]
    # One user turn, the template's default system message — what Ollama's
    # /api/generate does with the same prompt string.
    enc = tokenizer.apply_chat_template(
        [{"role": "user", "content": prompt}],
        add_generation_prompt=True, return_dict=True, return_tensors="pt",
        enable_thinking=False,      # Qwen3 and later; other templates ignore it
    ).to(model.device)
    sampling = (
        {"do_sample": True, "temperature": temperature}
        if temperature > 0
        # Greedy, and silence the checkpoint's own sampling defaults.
        else {"do_sample": False, "temperature": None, "top_p": None, "top_k": None}
    )
    start = time.perf_counter()
    with torch.inference_mode():
        out = model.generate(
            **enc, max_new_tokens=max_new_tokens,
            pad_token_id=tokenizer.pad_token_id or tokenizer.eos_token_id,
            **sampling,
        )
    new = out[0, enc["input_ids"].shape[1]:]
    # The container log is where GPU_SECONDS gets checked against the real speed.
    print(f"hf_llm: {len(new)} tokens in {time.perf_counter() - start:.1f}s "
          f"(prompt {enc['input_ids'].shape[1]})", flush=True)
    return tokenizer.decode(new, skip_special_tokens=True)


def _stream(prompt: str, model_id: str, temperature: float, max_new_tokens: int):
    """The text so far, again and again, until the answer is complete."""
    try:
        yield from _stream_unguarded(prompt, model_id, temperature, max_new_tokens)
    except Exception as exc:
        raise _visible(exc) from exc


def _stream_unguarded(prompt: str, model_id: str, temperature: float, max_new_tokens: int):
    import threading

    import torch
    from transformers import TextIteratorStreamer

    tokenizer, model = _LOADED[model_id]
    enc = tokenizer.apply_chat_template(
        [{"role": "user", "content": prompt}],
        add_generation_prompt=True, return_dict=True, return_tensors="pt",
        enable_thinking=False,      # Qwen3 and later; other templates ignore it
    ).to(model.device)
    streamer = TextIteratorStreamer(tokenizer, skip_prompt=True, skip_special_tokens=True)
    failed: list[Exception] = []

    def run() -> None:
        try:
            with torch.inference_mode():
                model.generate(**enc, streamer=streamer, max_new_tokens=max_new_tokens,
                               do_sample=True, temperature=temperature,
                               pad_token_id=tokenizer.pad_token_id or tokenizer.eos_token_id)
        except Exception as exc:    # or the reader below waits for ever
            failed.append(exc)
            streamer.end()

    start, text, shown = time.perf_counter(), "", 0.0
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    for piece in streamer:
        text += piece
        if text and time.perf_counter() - shown > .25:
            shown = time.perf_counter()
            yield text
    worker.join()
    if failed:
        raise failed[0]
    print(f"hf_llm: streamed {len(text)} characters in {time.perf_counter() - start:.1f}s "
          f"(prompt {enc['input_ids'].shape[1]})", flush=True)
    yield text


def _pick(prompt: str, model_id: str, message: str, texts: list[str], reranker: str):
    """The text so far, again and again; last, when `reranker` is loaded, the
    pair (text, scores): for each question the model named, two numbers for
    every one of `texts` (cards.look_again). One GPU call for both."""
    from legal_agent.dialogue import cards

    text = ""
    for text in _stream(prompt, model_id, .1, PICK_TOKENS):
        yield text
    if reranker not in _LOADED:
        return
    try:
        start, fronts = time.perf_counter(), cards.pairs(text, message)
        flat = iter(rescore([(front, t) for two in fronts for front in two for t in texts], reranker))
        rows = [[[next(flat) for _ in texts] for _ in two] for two in fronts]
        print(f"hf_llm: second look at {len(texts)} cards for {len(fronts)} questions in "
              f"{time.perf_counter() - start:.1f}s", flush=True)
        yield text, [list(zip(alone, whole, strict=True)) for alone, whole in rows]
    except Exception as exc:    # the first look stands
        print(f"second look failed: {exc!r}", flush=True)


if spaces is not None:
    def _gpu_seconds(prompt: str, model_id: str, temperature: float, max_new_tokens: int) -> int:
        return SHORT_GPU_SECONDS if max_new_tokens <= SHORT_TOKENS else GPU_SECONDS

    _generate = spaces.GPU(duration=_gpu_seconds)(_generate)
    _pick = spaces.GPU(duration=PICK_GPU_SECONDS)(_pick)
    _long_stream = spaces.GPU(duration=STREAM_GPU_SECONDS)(_stream)
else:
    _long_stream = _stream


def hf_llm(
    model_id: str | None = None,
    temperature: float = 0.2,
    max_new_tokens: int = MAX_NEW_TOKENS,
) -> Callable[[str], str]:
    """Build a str->str `llm` backed by in-process transformers weights.
    temperature: 0.2 like ollama_llm; graders pass 0.0 (greedy)."""
    model_id = model_id or config.HF_MODEL
    preload(model_id)
    try:
        preload_reranker(config.RERANK_MODEL)
    except Exception as exc:    # the page then shows the first look
        print(f"{config.RERANK_MODEL} not loaded: {exc!r}", flush=True)

    def llm(prompt: str) -> str:
        return _generate(prompt, model_id, temperature, max_new_tokens)

    llm.model_id = model_id
    llm.short = lambda prompt: _generate(prompt, model_id, temperature, SHORT_TOKENS)
    llm.stream = lambda prompt: _long_stream(prompt, model_id, temperature, STREAM_TOKENS)
    llm.pick = lambda prompt, message="", texts=(): _pick(prompt, model_id, message, list(texts), config.RERANK_MODEL)
    return llm
