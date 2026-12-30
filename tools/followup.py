"""Deterministic audits of the released engines. This module does not dispatch models or open user data."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from megafolder import contracts, reserve, scoped, engine, graph
from megafolder.safety import BASE, now, local_dir
from tools import challenge
from tools.measure_local import material
from tools.transfer import verify_seals, score, summarize, search

FIX=BASE/"tests/fixtures"
SETS={"known":"DE","earlier":"FGH","rechecked":"IJK","followup":"LMN","additional":"OPQ"}
ENGINES=("search","legacy","local","scoped","current","codex","claude","hybrid")


def load(name):
    return json.loads((FIX/(name+".json")).read_bytes())


def verify():
    verify_seals()
    challenge.verify()
    for name in ("reserve","additional","comparator"):
        seal=load(name+".lock")
        for filename,expected in seal["sha256"].items():
            p=(BASE/filename).resolve()
            if (not p.is_relative_to(BASE) or hashlib.sha256(p.read_text("utf8").encode()).hexdigest()!=expected):
                raise ValueError("고정한 코드 또는 평가 자료와 다릅니다. "+filename)


def files_for(key):
    if key in SETS["additional"]:
        spec=load("additional.inputs")[key]
        return ([dict(id=f"f{i}",versionId=f"v{i}",name=n,text=t,projectId="study-"+key)
                 for i,(n,t) in enumerate(sorted(spec["files"].items()),1)],spec["change"])
    if key in SETS["followup"]:
        return challenge.material(key)
    return material(BASE,key)


def simulate(files,change,kind):
    if kind=="search":
        return search(files,change)
    first,second={"current":(reserve,reserve),"scoped":(scoped,scoped),"local":(graph,engine)}[kind]
    pid=files[0]["projectId"]
    req=contracts.make_request("discovery",pid,files,live=False)
    rels=first.discover(files)
    links=contracts.verify("discovery",req,contracts.envelope(req,"discovery",rels),files)
    req=contracts.make_request("impact",pid,files,change=change,links=links,live=False)
    rows=second.impact(files,change,links)
    return contracts.verify("impact",req,contracts.envelope(req,"impact",rows),files)


def run(groups,reps):
    raw={m:{} for m in ENGINES}
    for group in groups:
        docs,change=files_for(group)
        for name in ("search","local","scoped","current"):
            times=[]
            for _ in range(reps):
                start=perf_counter_ns()
                rows=simulate(docs,change,name)
                times.append(round((perf_counter_ns()-start)/1000000,4))
            raw[name][group]=dict(rows=rows,ms=median(times),times=times)
    return raw


def study(reps=7):
    verify()
    groups="".join(SETS.values())
    response=run(groups,reps)
    # Open the grading data and historical results only after all new inferences have finished.
    gold={}
    for label in ("transfer","unseen.answers","fresh.answers","additional.answers"):
        gold.update(load(label))
    if set(gold)!=set(groups):
        raise ValueError("채점 자료 불일치")
    for key in ("transfer","fresh"):
        old=json.loads((BASE/"docs"/(key+".json")).read_bytes())
        for item in old["methods"]["old"]["detail"]:
            response["legacy"][item["group"]]=item
    response["legacy"].update(load("additional.legacy"))
    result=dict(when=now(),repetitions=reps,modelRequests=0,accountChange=None,
                legacy="1.0 saved results, 7 repetitions",methods={})
    for kind in ENGINES:
        totals={}
        detail=[]
        for label,keys in SETS.items():
            entries=[]
            for group in keys:
                doc,_=files_for(group)
                item=response[kind].get(group,{})
                observed=item.get("decisions",[])
                if "rows" in item:
                    observed=score(doc,item["rows"],gold[group])
                entries.append(dict(group=group,decisions=observed,ms=item.get("ms"),
                                    times=item.get("times",[]),requests=0))
            totals[label]=summarize(entries)
            detail.extend(entries)
        result["methods"][kind]=dict(summary=totals,detail=detail)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repetitions",type=int,default=7,choices=range(1,51))
    parser.add_argument("--save",type=Path)
    args=parser.parse_args()
    result=study(args.repetitions)
    for name,v in result["methods"].items():
        rows=v["summary"].values()
        print(name,*(f"{r['matched']}/{r['files']}" if r["files"] else "미측정" for r in rows),"모델 요청 0회")
    if args.save:
        with local_dir(args.save).open("x",encoding="utf8") as out:
            json.dump(result,out,ensure_ascii=False,indent=2)
            out.write("\n")


if __name__=="__main__":
    main()
