# Ask the library

A page on the box where a small local language model answers questions from the collections stored there, shows the passages it used, and takes follow-up questions. Off unless you turn it on with `ASK=1`.

## How an answer is made

1. **Find passages** (`retrieve.py`). Kiwix's full-text search picks candidate articles; articles named in the question are fetched directly; pages are reduced to text and cut into passages of about 110 words; the best three are kept. If even the best passage shares few of the question's words, the model is not called and the answer is "The library on this box does not cover that."
2. **Answer from them** (`answer.py`). One fixed set of rules plus the numbered passages go to the model. It must start with `ANSWER:` and cite passage numbers, or reply `NOT_COVERED`. A reply that cites nothing it was given is not shown as an answer.
3. **Follow-ups.** The page sends the last few turns with each question. The model first rewrites the follow-up into a question that stands on its own, the library is searched again for it, and the page shows what was searched for.
4. **Show the evidence** (`server.py`, `index.html`). The answer streams as it is written. Every answer comes with its passages, the ones it cited opened, each with a link to the full article.

A fault is never reported as "not covered": if the library or the model server cannot be reached, the page says so.

## Run it

It needs an Ollama-compatible model server. The installer does not install one.

```bash
# in a container, with a model server alongside
ASK=1 docker compose -f docker-compose.server.yml --profile ask up --build
# on a machine where you run a model server yourself
sudo ASK=1 ASK_SERVER=http://127.0.0.1:11434 ASK_MODEL=lfm3 bash ./build-prepper-box.sh
```

Then open `/ask/` on the box. The first start downloads the model named by `ASK_MODEL`.

From the command line, against a running box:

```bash
python3 ask/answer.py http://localhost:8480 http://127.0.0.1:11434 lfm3 "What is a bowline used for?"
python3 ask/retrieve.py http://localhost:8480 "how do you tie a bowline"       # passages only, no model
python3 ask/eval/run.py http://localhost:8480 http://127.0.0.1:11434 lfm3 qwen3.5:2b
```

## What has been measured, and what has not

`eval/` holds 32 questions about the sample collections: 24 the library can answer and 8 it cannot. One run, on a laptop CPU with the models in a container, 4-bit quantised, thinking off:

| Model | Download | Correct (of 24) | Cited the right article | Declined when not covered (of 8) | Wrongly declined | Unusable replies |
|---|---|---|---|---|---|---|
| `lfm3` | 1.1 GB | 22 | 22 | 8 | 0 | 1 |
| `qwen3.5:2b` | 2.7 GB | 23 | 23 | 8 | 1 | 0 |

Retrieval put the right article among the passages for 24 of 24 answerable questions and stopped 6 of the 8 others before the model.

**Do not choose a model from this table.** The questions were used to tune the rules and the retrieval, so the scores are optimistic. The set is small and covers only the sample collections, not full Wikipedia. The scoring is by pattern and can pass a wrong answer. Answers differ in wording between runs even at temperature 0, so only the counts are stable. Nothing has been measured on a Raspberry Pi; expect answers there to take tens of seconds. `gemma4:e2b` failed to load in the test container and is untested.

Still to do before this can be relied on: a separate question set written without looking at model output, including questions that are on-topic but not answered by the library and medical or safety questions; checking numbers in an answer against the cited passage; a caution on medical content; and measurements on a Pi.

## Limits to know about

- It answers only from what is stored on the box. It does not work in proxy mode.
- Small models make mistakes, including reading a passage wrongly. The passages are shown so the answer can be checked.
- One question is answered at a time; a second person is told the box is busy.
- Conversations are kept in the browser, not on the box.
- Tables in articles are not read, so figures that appear only in tables are missed.
- A long, loosely worded question can be declined even when the library has related material: the box only answers when a passage shares enough of the question's words. Shorter, more specific questions work better.
- Anyone on the network can use it, and it answers one question at a time, so one person can keep it busy. There is no per-person limit yet.
