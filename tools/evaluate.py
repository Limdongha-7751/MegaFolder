"""Independent fresh SQLite runs. Sealed observations first, test-only scoring afterwards."""
from __future__ import annotations

import argparse
import itertools
import json
import re
import statistics
import time
from contextlib import contextmanager
from pathlib import Path

from megafolder import contracts
from megafolder.handoff import build
from megafolder.safety import BASE, digest, dumps, local_dir, now, strict_json, uid
from megafolder.workspace import EXAMPLES, Workspace

CONDITIONS = ("base", "missing", "swapped", "masked")
GROUPS = ("A", "B")
FIXTURES = BASE / "tests" / "fixtures"


@contextmanager
def trial():
    root = BASE / "_local" / "scoring" / uid()
    try:
        yield Workspace(root)
    finally:
        if root.parent != BASE / "_local" / "scoring" or root.resolve() != root:
            raise RuntimeError("unexpected test path")
        for suffix in ("", "-journal", "-wal", "-shm"):
            (root / ("workspace.sqlite3" + suffix)).unlink(missing_ok=True)
        root.rmdir()


def inputs(group, variant):
    path = EXAMPLES / "cases" / variant / group
    return [{"name": f.name, "text": f.read_bytes().decode("utf-8")} for f in sorted(path.iterdir())
            if f.is_file() and not f.is_symlink()]


def simple_search(items, budget):
    """Untrained reference using only character bigram Jaccard, at the same pair budget."""
    def grams(item):
        x = re.sub(r"\s+", "", item["text"].casefold())
        return {x[i:i+2] for i in range(len(x)-1)}

    sets = [grams(item) for item in items]
    pairs = [(len(a & b) / (len(a | b) or 1), i, j)
             for i, j in itertools.combinations(range(len(items)), 2)
             for a, b in [(sets[i], sets[j])]]
    pairs.sort(key=lambda p: (-p[0], p[1], p[2]))
    return [[items[i]["name"], items[j]["name"]] for _, i, j in pairs[:budget]]


def run_condition(group, variant):
    items = inputs(group, variant)
    with trial() as ws:
        pid = ws.create("분리 실행")
        result = ws.save(pid, items)
        assert len(result["added"]) == len(items) and not result["duplicates"]
        s = ws.snapshot(pid)
        assert not s["change"] and not s["project"]["draft"]
        names = {f["id"]: f["name"] for f in s["files"]}
        edges = [[names[x["fromId"]], names[x["toId"]]] for x in s["links"]]
        simple = simple_search(items, len(edges))
        # Open the request only after discovery, without its evaluation metadata.
        change = strict_json((EXAMPLES / "changes.json").read_bytes())[group]
        ws.change(pid, change, s["project"]["rev"])
        snap = ws.snapshot(pid)
        assert all(job["requests"] == 0 for job in snap["jobs"])
        rows = {}
        for f in snap["files"]:
            r = f["impact"]
            assert r is not None, "missing local judgment"
            rows[f["name"]] = dict(state=r["state"], quote=r["quote"], reason=r["reason"],
                suggestion=r["suggestion"], question=r["question"],
                evidence=[names[e["id"]] for e in r["evidence"]])
        return dict(group=group, variant=variant, inputs=digest(dumps(items)), rows=rows, edges=edges, simple=simple)


def score(observations):
    # No imported starter predictions. These files are opened only after run_condition returns.
    truth, required, mask = [strict_json((FIXTURES / f).read_bytes())
                             for f in ("answers.json", "checklist.json", "filenames.json")]
    scores = []
    for record in observations:
        variant, group = record["variant"], record["group"]
        aliases = mask[group] if variant == "masked" else {}
        def name(k):
            return aliases.get(k, k)
        expected = truth["base" if variant == "masked" else variant][group]
        actual = {name(k): v for k, v in record["rows"].items()}
        if len(actual) != len(record["rows"]) or {r[0] for r in expected} != actual.keys():
            raise ValueError("File set mismatch")
        missed, incomplete = [], []
        applicable = 0
        for k, state, _, needed in expected:
            row = actual[k]
            if state != row["state"]:
                missed.append(k)
            if needed:
                applicable += 1
                if not set(needed) <= {name(n) for n in row["evidence"]}:
                    incomplete.append(k)
        pairs = {frozenset(r) for r in required[group] if set(r) <= actual.keys()}
        def hits(which):
            observed = {frozenset(name(n) for n in edge) for edge in record[which]}
            return len(pairs & observed)
        scores.append(dict(variant=variant, group=group, judgments=len(actual), matched=len(actual)-len(missed),
            requiredEvidence=applicable, evidenceIncluded=applicable-len(incomplete), requiredLinks=len(pairs),
            localLinks=hits("edges"), simpleLinks=hits("simple"), candidates=len(record["edges"]),
            mismatches=missed, incompleteEvidence=incomplete))
    return scores


def handoff_trial():
    """Time the software only. No one is presumed to have reviewed a suggestion."""
    start = time.perf_counter()
    with trial() as ws:
        pid = ws.demo("B", "base")
        before = ws.snapshot(pid)
        stored = time.perf_counter()
        ws.change(pid, before["project"]["draft"], before["project"]["rev"])
        after = ws.snapshot(pid)
        judged = time.perf_counter()
        assert before["links"] == after["links"]
        rev = after["project"]["rev"]
        samples = []
        for _ in range(3):
            t = time.perf_counter()
            preview = build(ws, pid, rev)
            assert preview["remaining"] and not preview["finalOK"]
            build(ws, pid, rev, token=preview["token"], archive=True)
            end = time.perf_counter()
            samples.append((end - t) * 1000)
        return dict(setupAndDiscovery=(stored-start)*1000, changeWithReuse=(judged-stored)*1000,
                    firstReviewPackage=(judged-start)*1000+samples[0], repeatedPreviewAndZip=statistics.mean(samples[1:]))


def evaluate(repetitions=5):
    observed = [run_condition(g, v) for v in CONDITIONS for g in GROUPS]
    scored = score(observed)
    samples = [handoff_trial() for _ in range(repetitions)]
    totals = {k: sum(row[k] for row in scored) for k in
              ("judgments", "matched", "requiredEvidence", "evidenceIncluded", "requiredLinks",
               "localLinks", "simpleLinks", "candidates")}
    return dict(at=now(), source="local", blind=False, modelRequests=0, fullModelComparison=None,
                policy=contracts.policy_digest(), total=totals, cases=scored, repetitions=len(samples),
                medianSoftwareMs={k: round(statistics.median(x[k] for x in samples), 2) for k in samples[0]},
                humanReviewTime=None, fullHandoffTime=None, observations=observed)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--save", type=Path, help="새 파일에만 실측 JSON 저장")
    p.add_argument("--repetitions", type=int, choices=range(1, 21), default=5)
    a = p.parse_args()
    result = evaluate(a.repetitions)
    if a.save:
        out = local_dir(a.save)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
            f.write("\n")
    for case in result["cases"]:
        print(case["variant"], case["group"], "판정", case["matched"], "/", case["judgments"],
              "추가 근거", case["evidenceIncluded"], "/", case["requiredEvidence"],
              "연결", case["localLinks"], "/", case["requiredLinks"], "검색", case["simpleLinks"])
    print(dumps(result["total"]))
    print("소프트웨어 중앙값(ms)", dumps(result["medianSoftwareMs"]))
    print("사람의 검토 시간, 전체 인계 시간, 실 모델 비교는 미측정")


if __name__ == "__main__":
    main()
