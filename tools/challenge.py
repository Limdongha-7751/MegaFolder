"""Fresh evaluation of a frozen release. No external transport and no imported model output."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
from time import perf_counter_ns

BASE = Path(__file__).resolve().parents[1]
FIX = BASE/"tests"/"fixtures"


def read_examples():
    return json.loads((FIX/"fresh.inputs.json").read_bytes())


def material(k):
    spec = read_examples()[k]
    docs=[dict(id=f"f{i}",versionId=f"v{i}",name=name,text=txt,projectId="study-"+k)
          for i,(name,txt) in enumerate(sorted(spec["files"].items()),1)]
    return docs,spec["change"]


def old_study(directory, reps):
    # An explicitly selected distribution is executed in a separate interpreter.
    sys.path.insert(0,str(directory))
    from megafolder import engine, graph, contracts
    assert Path(engine.__file__).resolve().parent == (directory/"megafolder").resolve()
    result={}
    for key in read_examples():
        docs,change=material(key)
        times=[]
        for _ in range(reps):
            begin=perf_counter_ns()
            req=contracts.make_request("discovery","study-"+key,docs,live=False)
            links=graph.discover(docs)
            contracts.verify("discovery",req,contracts.envelope(req,"discovery",links),docs)
            req=contracts.make_request("impact","study-"+key,docs,change=change,links=links,live=False)
            rows=engine.impact(docs,change,links)
            contracts.verify("impact",req,contracts.envelope(req,"impact",rows),docs)
            times.append(round((perf_counter_ns()-begin)/1_000_000,4))
        result[key]=dict(rows=rows,ms=median(times),times=times)
    return result


def verify():
    for label in ("app","fresh"):
        seal=json.loads((FIX/(label+".lock.json")).read_bytes())
        for name,checksum in seal["sha256"].items():
            p=(BASE/name).resolve()
            if not p.is_relative_to(BASE) or sha256(p.read_text("utf8").encode()).hexdigest()!=checksum:
                raise ValueError("This run differs from the frozen study. "+name)


def isolated(directory,reps):
    raw = subprocess.check_output([sys.executable,"-I","-B","-X","utf8",str(Path(__file__).resolve()),
                                   "--isolated", str(directory),"--repetitions", str(reps)],cwd=BASE,timeout=120)
    return json.loads(raw)


def study(source,reps):
    from tools.transfer import score, summarize, search, run_application
    from megafolder.safety import local_dir,now
    verify()
    examples=read_examples()
    literal={}
    for k in examples:
        files,change=material(k)
        times=[]
        for _ in range(reps):
            start=perf_counter_ns()
            out=search(files,change)
            times.append(round((perf_counter_ns()-start)/1_000_000,5))
        literal[k]=dict(rows=out,ms=median(times),times=times)
    baseline=(isolated(local_dir(source),reps) if source else json.loads((FIX/"fresh.legacy.json").read_bytes()))
    runs=dict(search=literal, old=baseline, local=isolated(BASE,reps),
              app=run_application(examples,material,reps),codex={},claude={},hybrid={})
    # Answers are never in a transport input. They are read here after all passes finish.
    gold=json.loads((FIX/"fresh.answers.json").read_bytes())
    if set(examples)!=set(gold):
        raise ValueError("case mismatch")
    results=dict(when=now(),repetitions=reps,freshBaseline=bool(source),methods={})
    for key,method in runs.items():
        detail=[]
        for k in examples:
            files,_=material(k)
            sample=method.get(k,{})
            decisions=score(files,sample["rows"],gold[k]) if sample else []
            detail.append(dict(group=k,decisions=decisions,ms=sample.get("ms"),times=sample.get("times",[])))
        results["methods"][key]=dict(summary=summarize(detail),detail=detail)
    return results,baseline


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--isolated",type=Path,help=argparse.SUPPRESS)
    p.add_argument("--repetitions",type=int,default=7)
    p.add_argument("--baseline",type=Path,help="실행을 신뢰하는 1.0 배포본의 루트 폴더")
    p.add_argument("--save",type=Path)
    p.add_argument("--save-baseline",type=Path)
    args=p.parse_args()
    if not 1<=args.repetitions<=100:
        p.error("반복 수는 1~100회입니다.")
    if args.isolated:
        print(json.dumps(old_study(args.isolated.resolve(),args.repetitions),ensure_ascii=False))
        return
    from megafolder.safety import local_dir
    from tools.transfer import NAMES
    results,baseline=study(args.baseline,args.repetitions)
    for dest,value in [(args.save,results),(args.save_baseline,baseline)]:
        if dest:
            with local_dir(dest).open("x",encoding="utf8") as f:
                json.dump(value,f,indent=2,ensure_ascii=False)
    for key,method in results["methods"].items():
        m=method["summary"]
        print(NAMES[key],m["status"],f"{m['matched']}/{m['files']}" if m["files"] else "—",
              "간접",m["indirectRecall"] if m["files"] else "—","모델 요청 0회")


if __name__=="__main__":
    main()
