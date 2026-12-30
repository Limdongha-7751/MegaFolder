"""Offline evaluation runner. This process imports only a user-selected local release."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from statistics import median
import sys
from time import perf_counter_ns


def material(src, group):
    if group in "IJK":
        raw=json.loads((src/"tests/fixtures/unseen.inputs.json").read_bytes())[group]
        return ([dict(projectId="study-"+group, id=f"f{i}", versionId=f"v{i}", name=n, text=t)
                 for i,(n,t) in enumerate(sorted(raw["files"].items()),1)], raw["change"])
    directory = src / "examples/cases/base" / group
    files = [{"projectId": "study-"+group, "id": "f"+str(i), "versionId": "v"+str(i),
              "name": f.name, "text": f.read_text("utf-8").rstrip("\r\n")}
             for i, f in enumerate(sorted(directory.glob("*.txt")), 1)]
    return files, json.loads((src / "examples/changes.json").read_bytes())[group]


def analysis(root, groups, n):
    sys.path.insert(0, str(root))
    from megafolder import engine, graph, contracts
    assert Path(engine.__file__).resolve().parent == (root / "megafolder").resolve()
    source = Path(__file__).resolve().parents[1]
    data = {}
    checksums = {f.name: hashlib.sha256(f.read_text("utf-8").encode()).hexdigest()
                 for f in (root / "megafolder").glob("*.py")}
    for k in groups:
        docs, change = material(source, k)
        timings = []
        for _ in range(n):
            start = perf_counter_ns()
            req = contracts.make_request("discovery", docs[0]["projectId"], docs, live=False)
            links = graph.discover(docs)
            contracts.verify("discovery", req, contracts.envelope(req, "discovery", links), docs)
            req = contracts.make_request("impact", docs[0]["projectId"], docs,
                                         change=change, links=links, live=False)
            rows = engine.impact(docs, change, links)
            contracts.verify("impact", req, contracts.envelope(req, "impact", rows), docs)
            timings.append(round((perf_counter_ns()-start)/1_000_000, 4))
        data[k] = {"rows": rows, "links": links, "ms": median(timings), "times": timings}
    return {"source":checksums, "runs":data}


if __name__ == "__main__":
    print(json.dumps(analysis(Path(sys.argv[1]).resolve(),sys.argv[2],int(sys.argv[3])),
                     ensure_ascii=False))
