# Retrieval component ablation (decay check)

168 sessions, 356 expected articles. Free, deterministic.

| Component removed | hit@k | rate | delta hit | unexpected/session | decision |
| --- | --- | --- | --- | --- | --- |
| none (baseline) | 321 | 90.2% | - | 6.09 | - |
| expansion | 54 | 15.2% | -267 | 7.68 | KEEP (recall drops) |
| promote | 192 | 53.9% | -129 | 6.86 | KEEP (recall drops) |
| dense | 321 | 90.2% | +0 | 6.09 | NOT MEASURED: dense already absent in baseline (Ollama/bge-m3 off or unreachable) |
| filters | 317 | 89.0% | -4 | 6.11 | KEEP (recall drops) |

dense was switched off for this run (--no-dense): hybrid = BM25 + lexicon only.

Baseline 321/356 equals the published BM25-only figure (AGENTS.md trap 2).
