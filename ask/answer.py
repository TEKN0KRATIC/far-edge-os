"""Answer a question from the box's own library with a small local language model.

The model is given numbered passages found by retrieve.py and one fixed set of
rules. It must answer only from those passages, cite them, and say so when the
library does not cover the question. Talks to any Ollama-compatible server.
Standard library only.
"""
import json
import re
import urllib.request

from retrieve import find_passages

# One fixed instruction block for every question. Keeping it identical lets the
# model server reuse its processed form instead of reading it again each time.
RULES = """You answer questions for people using an offline library. You are given numbered passages from that library.

Rules:
1. Answer from the passages. Use only facts stated in them and do not add anything else you know.
2. Put the passage number in square brackets after each fact, like [2].
3. Be brief: one to three sentences, at most 80 words. For how-to questions, give short numbered steps.
4. Never state medical doses or safety limits unless a passage states them.
5. Only if no passage contains the answer, reply with exactly this sentence and nothing else: The library on this box does not cover that.
   If you gave an answer, do not add that sentence."""

NOT_COVERED = "The library on this box does not cover that."


def build_prompt(question, passages):
    blocks = [f"[{i}] ({p['title']}) {p['text']}" for i, p in enumerate(passages, 1)]
    return "Passages:\n" + "\n\n".join(blocks) + f"\n\nQuestion: {question}"


def chat(server, model, system, user, max_tokens=200, think=False, timeout=600):
    """One non-streaming chat call. Returns (text, stats)."""
    body = {"model": model, "stream": False, "think": think,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": 0, "num_ctx": 4096, "num_predict": max_tokens}}
    for attempt in (1, 2):
        req = urllib.request.Request(f"{server}/api/chat", data=json.dumps(body).encode(),   # noqa: S310
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:   # noqa: S310 - the configured model server
                out = json.load(r)
            break
        except urllib.error.HTTPError as err:
            # Models without a thinking mode reject the "think" option: ask again without it.
            if attempt == 1 and "think" in body and err.code == 400:
                body.pop("think")
                continue
            raise
    stats = {"prompt_tokens": out.get("prompt_eval_count", 0), "answer_tokens": out.get("eval_count", 0),
             "read_s": out.get("prompt_eval_duration", 0) / 1e9, "write_s": out.get("eval_duration", 0) / 1e9,
             "total_s": out.get("total_duration", 0) / 1e9}
    return out.get("message", {}).get("content", "").strip(), stats


def ask(library, server, model, question, keep=4):
    """Returns (answer, passages, stats). No passages found means no model call at all."""
    passages = find_passages(library, question, keep=keep)
    if not passages:
        return NOT_COVERED, [], {"prompt_tokens": 0, "answer_tokens": 0, "read_s": 0, "write_s": 0, "total_s": 0}
    text, stats = chat(server, model, RULES, build_prompt(question, passages))
    return (NOT_COVERED if declined(text) else clean(text)), passages, stats


DECLINE = re.compile(
    r"does not cover|do(es)? not (mention|state|contain|provide|include|say)|not (available|mentioned|stated|covered)|no information", re.I)


def declined(answer):
    """True when the answer is a refusal: it opens by saying the passages lack the answer."""
    first = re.split(r"(?<=[.!?])\s", answer.strip(), maxsplit=1)[0]
    return bool(DECLINE.search(first)) or (not cited(answer) and bool(DECLINE.search(answer)))


def clean(answer):
    """Small models sometimes give a cited answer and then add the refusal sentence anyway. Drop it."""
    if cited(answer):
        answer = re.sub(r"\s*The library on this box does not cover that\.?\s*", " ", answer).strip()
    return answer


def cited(answer):
    """Passage numbers the answer cites."""
    return sorted({int(n) for n in re.findall(r"\[(\d+)\]", answer)})


if __name__ == "__main__":
    import sys
    library, server, model = sys.argv[1:4]
    answer, passages, stats = ask(library, server, model, " ".join(sys.argv[4:]))
    print(answer, "\n")
    for i, p in enumerate(passages, 1):
        print(f"  [{i}] {p['title']}")
    print(f"\n  {stats['prompt_tokens']} tokens read in {stats['read_s']:.1f}s, "
          f"{stats['answer_tokens']} written in {stats['write_s']:.1f}s")
