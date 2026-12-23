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
from answer import NOT_COVERED, RULES, as_text, build_prompt, chat, cited, form, interpret   # noqa: E402
from meaning import scores   # noqa: E402
from retrieve import find_passages   # noqa: E402


def main():
    library, server, models = sys.argv[1], sys.argv[2], sys.argv[3:]
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "questions.json")) as f:
        questions = json.load(f)["questions"]
    for item in questions:
        item["passages"] = find_passages(library, item["q"], near=lambda q, found: scores(server, q, found))
    covered = [i for i in questions if i["covered"]]
    found = sum(1 for i in covered if any(i["source"] in p["title"].lower() for p in i["passages"]))
    gated = sum(1 for i in questions if not i["covered"] and not i["passages"])
    print(f"Retrieval: the article holding the answer was among the passages for {found} of {len(covered)} covered questions; "
          f"{gated} of {len(questions) - len(covered)} uncovered questions were stopped before the model.\n")
    results = {}
    for model in models:
        try:
            chat(server, model, "Reply with OK.", "OK?", max_tokens=5)       # load it, and fail early if it cannot run here
        except Exception as err:
            print(f"{model}: could not run on this model server ({err})")
            continue
        rows, started = [], time.time()
        for item in questions:
            stats = {"prompt_tokens": 0, "answer_tokens": 0, "read_s": 0, "write_s": 0, "total_s": 0}
            if not item["passages"]:
                answer, kind = NOT_COVERED, "not_covered"
            else:
                raw, stats = chat(server, model, RULES, build_prompt(item["q"], item["passages"]), shape=form(len(item["passages"])))
                answer, kind = interpret(as_text(raw), len(item["passages"]))
            low = answer.lower()
            if item["covered"]:
                correct = kind == "answer" and all(re.search(pat, low) for pat in item["must"])
                good_cite = correct and any(item["source"] in item["passages"][n - 1]["title"].lower() for n in cited(answer))
            else:
                correct, good_cite = kind == "not_covered", False
            rows.append({"q": item["q"], "covered": item["covered"], "answer": answer, "kind": kind, "correct": correct,
                         "cited": good_cite, **stats})
        cov = [r for r in rows if r["covered"]]
        unc = [r for r in rows if not r["covered"]]
        called = [r for r in rows if r["prompt_tokens"]]
        summary = {
            "correct": sum(r["correct"] for r in cov), "covered": len(cov),
            "cited": sum(r["cited"] for r in cov),
            "declined": sum(r["correct"] for r in unc), "uncovered": len(unc),
            "wrongly_declined": sum(1 for r in cov if r["kind"] == "not_covered"),
            "unusable": sum(1 for r in rows if r["kind"] == "unusable"),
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
              f"declined when not covered {s['declined']}/{s['uncovered']}, wrongly declined {s['wrongly_declined']}, "
              f"unusable replies {s['unusable']}; reads {s['read_tps']:.0f} tok/s, writes {s['write_tps']:.0f} tok/s, "
              f"{s['avg_seconds']:.1f}s per answer ({s['avg_prompt_tokens']:.0f} tokens in, {s['avg_answer_tokens']:.0f} out)")
    out = os.environ.get("ASK_EVAL_OUT")
    if out:
        with open(out, "w") as f:
            json.dump(results, f, indent=1)


if __name__ == "__main__":
    main()
