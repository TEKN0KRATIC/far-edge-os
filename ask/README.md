# Ask the library

A page on the box where a small local language model answers questions from the collections stored there, shows the passages it used, and takes follow-up questions. Off unless you turn it on with `ASK=1`.

## How an answer is made

1. **Find passages** (`retrieve.py`). Kiwix's full-text search picks candidate articles; articles named in the question are fetched directly; pages are reduced to text and cut into passages of about 110 words; the best five are kept (`ASK_PASSAGES`). Which five is decided by meaning (`meaning.py`): a second, very small model (`all-minilm`, 45 MB) says how close each candidate is to the question. If none is close, the language model is not called and the answer is "The library on this box does not cover that." Without the small model, passages are ranked by the words they share with the question.
   On question-and-answer sites, the best answers are read, not the question.
   For a dose, the pages of the medicine that is named come first (`medicines.py`), whole, when NHS Medicines A to Z is on the box.
2. **Answer from them** (`answer.py`). One fixed set of rules plus the numbered passages go to the model. It replies in a fixed form: which passages answer the question, then the answer, or an empty list. A reply that names no passage is not shown as an answer. When the pages used are only loosely about the question, the page says so; when they are close but the model found no answer in them, they are shown for you to read.
   A number may stay only when it is plainly a count, a length or a date, and the passages have it; a sentence with any other is left out and marked. Steps with one left out, or from pages only loosely about the question, are not shown at all: the pages are. For that reason steps are not shown while they are being written.
3. **Conversations** (`conversations.py`). Each conversation is kept on the box, so it can be reopened from any device by its address (`/ask/#c=<id>`) or from the list of earlier conversations on the page, and deleted there. A follow-up is first rewritten by the model into a question that stands on its own (from the last three exchanges), the library is searched again for it, and the page shows what was searched for. The answer is then written with as much of the conversation as fits beside the passages: the most recent answered exchanges in full (without their passage numbers), older questions listed by name. Questions the library did not cover, and faults, are kept in the conversation but not fed back to the model. The page lists the 50 most recently used conversations; the box keeps 200, and older ones are deleted. If a conversation cannot be saved (a full drive, for example), the page says so.
4. **Show the evidence** (`server.py`, `index.html`). The answer streams as it is written. Every answer comes with its passages, the ones it cited opened, each with a link to the full article.

A fault is never reported as "not covered": if the library or the model server cannot be reached, the page says so.

## Run it

It needs an Ollama-compatible model server. The installer does not install one.

```bash
# in containers: the whole stack, with a model server alongside and the Ask page on
docker compose up --build
# on a machine where you run a model server yourself
sudo ASK=1 ASK_SERVER=http://127.0.0.1:11434 ASK_MODEL=lfm3 bash ./install.sh
```

Then open `/ask/` on the box. The first start downloads the model named by `ASK_MODEL`.

From the command line, against a running box:

```bash
python3 ask/answer.py http://localhost:8480 http://127.0.0.1:11434 lfm3 "What is a bowline used for?"
python3 ask/retrieve.py http://localhost:8480 "how do you tie a bowline"       # passages only, no model
python3 ask/eval/run.py http://localhost:8480 http://127.0.0.1:11434 lfm3 qwen3.5:2b
```

## What has been measured, and what has not

`eval/` (in the repository, not in the release archive) holds 32 questions about the sample collections: 24 the library can answer and 8 it cannot. One run, on a laptop CPU with the models in a container, 4-bit quantised, thinking off:

| Model | Download | Correct (of 24) | Cited the right article | Declined when not covered (of 8) | Wrongly declined | Unusable replies |
|---|---|---|---|---|---|---|
| `lfm3` | 1.1 GB | 22 | 22 | 8 | 0 | 1 |
| `qwen3.5:2b` | 2.7 GB | 23 | 23 | 8 | 1 | 0 |

Retrieval put the right article among the passages for 24 of 24 answerable questions and stopped 6 of the 8 others before the model.

**Do not choose a model from this table.** The questions were used to tune the rules and the retrieval, so the scores are optimistic. The set is small and covers only the sample collections, not full Wikipedia. The scoring is by pattern and can pass a wrong answer. Answers differ in wording between runs even at temperature 0, so only the counts are stable. `gemma4:e2b` failed to load in the test container and is untested.

On a Raspberry Pi 5 with 16 GB, 30 everyday questions put to `lfm3` on a box with 24 collections took 18 seconds on average and 37 at most: 16 got a written answer, the others the library's pages or "not covered". The rules were tuned on those questions too. Another program that keeps the processor busy makes answers several times slower.

Still to do before this can be relied on: a separate question set written without looking at model output, including questions that are on-topic but not answered by the library and medical or safety questions; and measurements on a board with 8 GB.

## Sizes, for a Raspberry Pi 5

The defaults fit a Pi 5 with 8 GB alongside everything else on the box. Measured on a stand-in limited to 4 cores and 8 GB (not yet on a Pi), each model's server memory at three context sizes:

| Model | 4,096 tokens | 8,192 tokens | 16,384 tokens |
|---|---|---|---|
| `lfm3` (1.1 GB) | 1.4 GB | 1.6 GB | 1.7 GB |
| `qwen3.5:2b` (2.7 GB) | 5.0 GB | 5.1 GB | 5.2 GB |

Memory is not the limit for `lfm3`; time is. `qwen3.5:2b` at about 5 GB is tight on an 8 GB Pi 5 beside the library, the console and the system; prefer it on a 16 GB board. Answers were written at about 10 to 14 tokens a second there, slower on a Pi. The settings, read by `ask/server.py` from its environment (the installer leaves them at their defaults for now):

- `ASK_CONTEXT` (default 8192): tokens the model reads at once.
- `ASK_ANSWER_TOKENS` (default 400): the longest answer, about 300 words.
- `ASK_PASSAGES` (default 5): passages from the library per question.
- `ASK_MEANING` (default `all-minilm`): the small model that sorts passages, downloaded like the other. Empty turns it off.
- `ASK_KEEP_LOADED` (default `30m`): how long a model stays in memory after its last use. Empty leaves it to the model server.

The model is loaded when the page is opened. The compose file keeps two models in memory (`OLLAMA_MAX_LOADED_MODELS=2`): the one that writes and the small one that sorts passages. A model server of your own needs the same setting: with 1, a model is loaded again for every question. Ask unloads a writer when another is chosen, so models tried one after another do not add up.

## Limits to know about

- It answers only from what is stored on the box. It does not work in proxy mode.
- Small models make mistakes, including reading a passage wrongly. The passages are shown so the answer can be checked.
- One question is answered at a time; others wait in line and see how many are ahead of them (six at most). **Stop**, or closing the page, frees the model at once.
- Conversations are kept on the box, in `/var/lib/faredge-ask/conversations`, and there are no passwords: anyone on the box's network can read and delete them.
- Tables in articles are not read, so figures that appear only in tables are missed.
- A long, loosely worded question can be declined even when the library has related material: the box only answers when a passage is close enough in meaning. Shorter, more specific questions work better.
- Anyone on the network can use it, and it answers one question at a time, so one person can still hold it up. There is no per-person limit yet.
