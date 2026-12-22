"""Blind comparison of two sets of answers to the same questions.

    python judge.py build questions.json ours.json baseline.json OUTDIR [--swap N]
    python judge.py score questions.json OUTDIR judge1.json [judge2.json ...]

`build` writes pairs.json (question, governing statutes, two unnamed answers in
a seeded random order) and key.json (which one is ours; never given to a judge).
--swap N repeats the first N of a seeded sample with the sides exchanged.
`score` needs no model: it recomputes every number from the raw verdicts.
"""
from __future__ import annotations

import collections
import json
import random
import sys
from pathlib import Path

FIELDS = ("law", "direction", "next_step", "clear")


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def dump(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def build(questions, ours, baseline, outdir, swap):
    rng = random.Random(1222)
    ours = {r["n"]: r["page"] for r in load(ours)}
    base = {r["n"]: r["page"] for r in load(baseline)}
    qs = [q for q in load(questions) if q["n"] in ours and q["n"] in base]
    items = [(q, rng.random() < 0.5, False) for q in qs]
    items += [(q, not first, True) for q, first, _ in rng.sample(items, min(swap, len(items)))]
    rng.shuffle(items)
    pairs, key = [], []
    for i, (q, ours_first, swapped) in enumerate(items, 1):
        a, b = (ours, base) if ours_first else (base, ours)
        pairs.append({"id": i, "question": q["question"], "governing": q["governing"],
                      "reference": q["key"], "甲": a[q["n"]], "乙": b[q["n"]]})
        key.append({"id": i, "n": q["n"], "ours": "甲" if ours_first else "乙", "swapped": swapped})
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    dump(out / "pairs.json", pairs)
    dump(out / "key.json", key)
    print(len(pairs), "pairs")


def score(questions, outdir, judges):
    qs = {q["n"]: q for q in load(questions)}
    key = {k["id"]: k for k in load(Path(outdir) / "key.json")}
    votes = collections.defaultdict(dict)
    for path in judges:
        name = Path(path).stem
        rows = {v["id"]: v for v in load(path)}
        missing = sorted(set(key) - set(rows))
        wins, means, bad, by_cat = collections.Counter(), collections.defaultdict(list), collections.Counter(), collections.Counter()
        first, again, loses = {}, {}, collections.Counter()
        for i, v in rows.items():
            k = key[i]
            other = "乙" if k["ours"] == "甲" else "甲"
            who = {k["ours"]: "ours", other: "base"}.get(v["winner"], "tie")
            (again if k["swapped"] else first)[k["n"]] = who
            if k["swapped"]:
                continue
            wins[who] += 1
            by_cat[qs[k["n"]]["cat"], who] += 1
            votes[k["n"]][name] = who
            for side, label in ((k["ours"], "ours"), (other, "base")):
                for f in FIELDS:
                    means[label, f].append(v[side][f])
                bad[label, "invented"] += bool(v[side]["invented_law"])
                bad[label, "reversed"] += bool(v[side]["reversed"])
            if who == "base":
                loses[v["why_loser_lost"]] += 1
        print(f"\n[{name}] n={sum(wins.values())} {dict(wins)} missing={missing}")
        for label in ("ours", "base"):
            print(" ", label, {f: round(sum(x) / len(x), 2) for (la, f), x in means.items() if la == label},
                  "invented", bad[label, "invented"], "reversed", bad[label, "reversed"])
        print("  why ours lost:", loses.most_common())
        print("  by kind:", dict(by_cat))
        if again:
            print(f"  sides exchanged: same winner {sum(first[n] == w for n, w in again.items())}/{len(again)}")
    if len(judges) > 1:
        both = sum(all(w == "ours" for w in v.values()) and len(v) == len(judges) for v in votes.values())
        agree = sum(len(set(v.values())) == 1 for v in votes.values())
        print(f"\nchosen by every judge: {both}/{len(votes)}; judges agree on {agree}/{len(votes)}")


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[0] == "build":
        n = int(args[args.index("--swap") + 1]) if "--swap" in args else 0
        build(*args[1:5], n)
    else:
        score(args[1], args[2], args[3:])
