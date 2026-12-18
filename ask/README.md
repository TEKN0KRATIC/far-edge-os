# Ask the library (prototype)

A small local language model answers questions from the collections stored on the box, and cites the articles it used. Not installed by the installer yet; this folder is the working prototype and its test set.

- `retrieve.py`: finds passages. Kiwix's full-text search picks candidate articles, articles named in the question are fetched directly, pages are reduced to text and cut into passages of about 110 words, and the best four are kept (BM25). If the passages share too few of the question's words, nothing is sent to the model.
- `answer.py`: one fixed set of rules plus the numbered passages go to the model through an Ollama-compatible API. The model must answer only from the passages, cite them, and say "The library on this box does not cover that." otherwise.
- `eval/`: 32 questions about the sample collections (24 the library can answer, 8 it cannot) and a script that scores models on them.

## Try it

With a box running sample content and an Ollama-compatible server:

```bash
python3 ask/answer.py http://localhost:8480 http://127.0.0.1:11434 lfm3 "What is a bowline used for?"
python3 ask/eval/run.py http://localhost:8480 http://127.0.0.1:11434 lfm3 qwen3.5:2b
```

## First results (2026-12-18)

Run on a laptop (Apple M4, models in a container, CPU only), 4-bit quantised models, thinking off, 4,096-token context. Speeds on a Raspberry Pi 5 will be several times slower and have not been measured here.

| Model | Download | Correct (of 24) | Cited the right article | Declined when not covered (of 8) | Wrongly declined |
|---|---|---|---|---|---|
| `lfm3` | 1.1 GB | 24 | 24 | 6 | 0 |
| `qwen3.5:2b` | 2.7 GB | 23 | 23 | 8 | 1 |
| `gemma4:e2b` | 4.6 GB | not run | | | |

- Retrieval put the article holding the answer among the four passages for 24 of 24 answerable questions.
- Prompts averaged about 960 tokens; answers about 85 tokens (`lfm3`) and 37 (`qwen3.5:2b`).
- `lfm3`'s two failures were on questions the library does not cover: one rambling non-answer and one muddled sentence built from unrelated passages. `qwen3.5:2b` never answered when it should not have, and once declined a question it could have answered.
- `gemma4:e2b` failed to load in the test container (an error from the model server while fitting it into 8 GB), so it is untested.

**Read these numbers with care.** The test set is small, it only covers the sample collections, and the rules and retrieval were adjusted while looking at these same questions, so the scores are optimistic. A separate set of questions that was not used for tuning is needed before choosing a default.
