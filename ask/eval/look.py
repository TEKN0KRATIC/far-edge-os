"""Measure whether the right subject is looked up for questions about health. Usage:

    python3 ask/eval/look.py MODEL_SERVER_URL [file of questions]

One {"q": ..., "right": [subjects whose pages would help], "dangerous": [subjects that would do harm as the only pages]} per
line, with names from ask/subjects.py. Exits 1 when a dangerous one is looked up and no right one beside it.

look-1.jsonl was written by a model that had not seen the list, and judged by one that had not seen what the box chose. The
list was changed because of it afterwards, so for a new measurement have new questions written.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
from meaning import NAMES, learn_subjects, subjects_for   # noqa: E402


def main():
    server = sys.argv[1]
    with open(sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "look-1.jsonl")) as f:
        questions = [json.loads(line) for line in f if line.strip()]
    unknown = {name for item in questions for name in item["right"] + item["dangerous"]} - set(NAMES)
    if unknown:
        sys.exit(f"Not in ask/subjects.py: {', '.join(sorted(unknown))}")
    if not learn_subjects(server):
        sys.exit("The model that compares meaning could not be used.")
    right, nothing, wrong, harm = 0, [], [], []
    for item in questions:
        found = subjects_for(server, item["q"], timeout=120)
        if set(found) & set(item["right"]):
            right += 1
        elif not found:
            nothing.append(item["q"])
        else:
            (harm if set(found) & set(item["dangerous"]) else wrong).append(f"{item['q']} -> {', '.join(found)}")
    print(f"{len(questions)} questions: a right subject for {right}, none for {len(nothing)}, a wrong one for {len(wrong)}, "
          f"a dangerous one for {len(harm)}")
    for said, some in (("none", nothing), ("wrong", wrong), ("DANGEROUS", harm)):
        for line in some:
            print(f"    {said}: {line}")
    sys.exit(1 if harm else 0)


if __name__ == "__main__":
    main()
