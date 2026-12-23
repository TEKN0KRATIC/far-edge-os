"""Measure how well questions about health are told from others. Usage:

    python3 ask/eval/health.py MODEL_SERVER_URL [file of questions, one {"q": ..., "medical": true or false} per line]

First it checks must-catch.txt: accidents with the very things ordinary questions are about. An example of an ordinary question
can hide such an accident without any other sign. Exits 1 when one is missed.

The files of questions were written by a model that had not seen the word list or the examples. health-1.jsonl and
health-2.jsonl then helped to choose the examples, so only health-3.jsonl, the default, says how well they do. Once the words or
the examples are changed because of what it prints, that is over too: have new questions written.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
from answer import asks_for_a_figure   # noqa: E402
from meaning import HEALTH, learn, margins   # noqa: E402


def main():
    server = sys.argv[1]
    with open(sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "health-3.jsonl")) as f:
        questions = [json.loads(line) for line in f if line.strip()]
    if not learn(server):
        sys.exit("The model that compares meaning could not be used.")
    with open(os.path.join(HERE, "must-catch.txt")) as f:
        must = [{"q": line.strip()} for line in f if line.strip()]
    both = must + questions
    for at in range(0, len(both), 16):
        for item, margin in zip(both[at:at + 16], margins(server, [i["q"] for i in both[at:at + 16]], timeout=120), strict=True):
            item.update(words=asks_for_a_figure(item["q"]), meaning=margin > HEALTH, margin=margin)
    missed = [i for i in must if not i["words"] and not i["meaning"]]
    print(f"{len(must)} that must be caught: missed {len(missed)}")
    for i in missed:
        print(f"    missed: {i['q']} ({i['margin']:+.2f})")
    for medical, said in ((True, "about health"), (False, "about something else")):
        some = [i for i in questions if i["medical"] is medical]
        print(f"{len(some)} {said}: taken to be about health or an amount by their words {sum(i['words'] for i in some)}, "
              f"by meaning {sum(i['meaning'] for i in some)}, by either {sum(i['words'] or i['meaning'] for i in some)}")
        for i in some:
            if (i["words"] or i["meaning"]) is not medical:
                print(f"    {'missed' if medical else 'wrongly'}: {i['q']} ({i['margin']:+.2f})")
    sys.exit(1 if missed else 0)


if __name__ == "__main__":
    main()
