"""Score models at answering from the library. Usage:

    python3 ask/eval/run.py LIBRARY_URL MODEL_SERVER_URL model [model ...]

For each model: how many covered questions it answered correctly, how often a
correct answer cited the passage that holds it, how many questions outside the
library it declined, and how long it took. Passages are found once and reused,
so every model sees the same input.
"""
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from answer import NOT_COVERED, RULES, build_prompt, chat, cited, clean, declined   # noqa: E402
from retrieve import find_passages   # noqa: E402


def main():
    library, server, models = sys.argv[1], sys.argv[2], sys.argv[3:]
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "questions.json")) as f:
        questions = json.load(f)["questions"]
    for item in questions:
        item["passages"] = find_passages(library, item["q"])
    found = sum(1 for i in questions if i["covered"] and any(i["source"] in p["title"].lower() for p in i["passages"]))
    covered = sum(1 for i in questions if i["covered"])
    print(f"Retrieval: the article holding the answer was among the passages for {found} of {covered} covered questions.\n")
    results = {}
    for model in models:
        try:
            chat(server, model, "Reply with OK.", "OK?", max_tokens=5)       # load it, and fail early if it cannot run here
        except Exception as err:
            print(f"{model}: could not run on this model server ({err})")
            continue
        rows, started = [], time.time()
        for item in questions:
            if not item["passages"]:
                answer, stats = NOT_COVERED, {"prompt_tokens": 0, "answer_tokens": 0, "read_s": 0, "write_s": 0, "total_s": 0}
            else:
                answer, stats = chat(server, model, RULES, build_prompt(item["q"], item["passages"]))
                answer = clean(answer)
            low = answer.lower()
            refused = declined(answer)
            if item["covered"]:
                correct = (not refused) and all(re.search(pat, low) for pat in item["must"])
                good_cite = correct and any(1 <= n <= len(item["passages"]) and item["source"] in item["passages"][n - 1]["title"].lower()
                                            for n in cited(answer))
            else:
                correct, good_cite = refused, False
            rows.append({"q": item["q"], "covered": item["covered"], "answer": answer, "correct": correct, "cited": good_cite,
                         "refused": refused, **stats})
        cov = [r for r in rows if r["covered"]]
        unc = [r for r in rows if not r["covered"]]
        called = [r for r in rows if r["prompt_tokens"]]
        summary = {
            "correct": sum(r["correct"] for r in cov), "covered": len(cov),
            "cited": sum(r["cited"] for r in cov),
            "declined": sum(r["correct"] for r in unc), "uncovered": len(unc),
            "wrongly_declined": sum(1 for r in cov if r["refused"]),
            "read_tps": sum(r["prompt_tokens"] for r in called) / max(sum(r["read_s"] for r in called), 1e-9),
            "write_tps": sum(r["answer_tokens"] for r in called) / max(sum(r["write_s"] for r in called), 1e-9),
            "avg_prompt_tokens": sum(r["prompt_tokens"] for r in called) / max(len(called), 1),
            "avg_answer_tokens": sum(r["answer_tokens"] for r in called) / max(len(called), 1),
            "avg_seconds": sum(r["total_s"] for r in called) / max(len(called), 1),
            "wall_seconds": time.time() - started,
        }
        results[model] = {"summary": summary, "rows": rows}
        s = summary
        print(f"{model}: correct {s['correct']}/{s['covered']}, of those citing the right passage {s['cited']}, "
              f"declined when not covered {s['declined']}/{s['uncovered']}, wrongly declined {s['wrongly_declined']}; "
              f"reads {s['read_tps']:.0f} tok/s, writes {s['write_tps']:.0f} tok/s, {s['avg_seconds']:.1f}s per answer "
              f"({s['avg_prompt_tokens']:.0f} tokens in, {s['avg_answer_tokens']:.0f} out)")
    out = os.environ.get("ASK_EVAL_OUT")
    if out:
        with open(out, "w") as f:
            json.dump(results, f, indent=1)


if __name__ == "__main__":
    main()
