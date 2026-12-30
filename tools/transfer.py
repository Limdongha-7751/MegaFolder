"""A new offline benchmark, with optional read-only accounting for live receipts.

No model can be dispatched by this module. Scoring labels are opened only after inference.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from statistics import median
from time import perf_counter_ns

from megafolder.safety import BASE, local_dir, now, strict_json
from tools.measure_local import material

FIX=BASE/"tests/fixtures"
GROUPS={"known":"DE","new":"FGH","unseen":"IJK"}
ALL="".join(GROUPS.values())
NAMES={"search":"A · 문자열 검색","old":"B · 기존 로컬","local":"B2 · 1차 개선","app":"B3 · 앱 적용",
       "codex":"C · GPT 단독","claude":"D · Claude 단독","hybrid":"E · GPT와 조건부 Claude"}


def verify_seals():
    for seal in ("transfer","unseen"):
        manifest=strict_json((FIX/(seal+".lock.json")).read_bytes())
        for name,expected in manifest["sha256"].items():
            path=(BASE/name).resolve()
            if not path.is_relative_to(BASE) or hashlib.sha256(path.read_text("utf8").encode()).hexdigest()!=expected:
                raise ValueError("고정한 입력·채점 기준·분석기와 달라 재현 실험을 구분해야 합니다. "+name)


def run_local(source,reps):
    raw=subprocess.check_output([sys.executable,"-I","-B","-X","utf8",str(BASE/"tools/measure_local.py"),
                                 str(source),ALL,str(reps)],cwd=BASE,timeout=120)
    return strict_json(raw)


def search(files,change):
    """Literal retrieval only. Search the first old scalar if given, otherwise the new scalar."""
    first=re.search(r"\d{1,2}\s*시\s*\d{1,2}분|\d[\d,]*(?:\.\d+)?\s*(?:도|분|세|살|명|초|원|회|개|점)",change)
    term=first[0].strip() if first else change.split()[0]
    return [dict(id=f["id"],state="수정" if term in f["text"] else "유지",
                 suggestion="",term=term,evidence=[]) for f in files]


def target_in_proposal(text, alternatives):
    """Check the proposed value, not the old side or a substring of a longer number."""
    text = re.split(r"→|->|⇒|에서", text)[-1].strip()
    text = re.sub(r"(?<=\d),(?=\d{3}(?:[^\d]|$))","",text)
    text = re.sub(r"\s+","",text)
    for expected in alternatives.split("|"):
        expected = re.sub(r"\s+|,","",expected)
        if not expected:
            continue
        pattern = re.escape(expected)
        if expected[0].isdigit():
            pattern = r"(?<![.\d])" + pattern
        if expected[-1].isdigit():
            pattern += r"(?!\d|\.\d)"
        if re.search(pattern,text):
            return True
    return False


def score(files,rows,answers):
    source={f["id"]:f for f in files}
    counted={r["id"]:r for r in rows}
    if set(source)!=set(counted) or len(rows)!=len(source) or {f["name"] for f in files}!=set(answers):
        raise ValueError("범위·파일 수 불일치")
    out=[]
    for fid,f in source.items():
        row=counted[fid]
        label=answers[f["name"]]
        refs=[row,*row["evidence"]] if row.get("quote") else []
        correct=sum(1 for e in refs if e["id"] in source and source[e["id"]]["versionId"]==e["versionId"]
                    and e["quote"].strip() and e["quote"] in source[e["id"]]["text"])
        edit=row["state"]=="수정"
        gold=label[0]=="수정"
        right=bool(edit and gold and target_in_proposal(row["suggestion"],label[1]))
        out.append(dict(name=f["name"], expected=label[0], predicted=row["state"], indirect="간접" in label,
                        correctValue=right, referenceCount=len(refs), validReferences=correct,
                        matched=row["state"]==label[0], evidence=[source[e["id"]]["name"] for e in row["evidence"]],
                        suggestion=row["suggestion"]))
    return out


def summarize(details):
    data=[m for item in details for m in item.get("decisions",[])]
    def rate(x,n):
        return None if not n else round(100*x/n,2)
    def count(test):
        return sum(1 for d in data if test(d))
    n=len(data)
    need=count(lambda d:d["expected"]=="수정")
    pos=count(lambda d:d["predicted"]=="수정")
    tp=count(lambda d:d["expected"]==d["predicted"]=="수정")
    missed=need-tp
    mismatch=count(lambda d:not d["matched"])
    review=count(lambda d:d["predicted"]=="검토")
    cites=sum(d["referenceCount"] for d in data)
    valid=sum(d["validReferences"] for d in data)
    chain=count(lambda d:d["indirect"])
    hit=count(lambda d:d["indirect"] and d["predicted"]=="수정")
    values=count(lambda d:d["correctValue"])
    good_chain=count(lambda d:d["indirect"] and d["correctValue"] and d["evidence"])
    observed=[d["ms"] for d in details if d.get("ms") is not None]
    return dict(files=n,matched=n-mismatch,expectedEdits=need,edits=pos,trueEdits=tp,missed=missed,
                wrong=mismatch,review=review,validQuotes=valid,quotes=cites,indirect=chain,
                detectedIndirect=hit,groundedValues=good_chain,correctValues=values,
                recall=rate(tp,need),precision=rate(tp,pos),missRate=rate(missed,need),
                errorRate=rate(mismatch,n),reviewRate=rate(review,n),quoteRate=rate(valid,cites),
                indirectRecall=rate(hit,chain),medianMs=round(median(observed),4) if observed else None,
                requests=sum(d.get("requests",0) for d in details),
                inheritedRequests=sum(d.get("inheritedRequests",0) for d in details),
                casesMeasured=[d["group"] for d in details if d.get("decisions")],
                status="미측정" if not data else "부분 측정" if any(not d.get("decisions") for d in details) else "측정")


def inspect_receipts(groups, ledger):
    from megafolder.trials import saved_trials,compare_trial
    out={t:{} for t in ("codex","claude","hybrid")}
    records=saved_trials(local_dir(ledger)) if ledger else []
    for group in groups:
        if group not in "DE":
            continue
        current=compare_trial(group,records)
        for tool in ("codex","claude"):
            row=next((x for x in records if x["tool"]==tool and x["scenario"]==group),None)
            if not row:
                continue
            item=dict(requests=row["requests"],received=bool(row["received"]),ms=row["elapsed"],
                      state=row["state"],problem=row["code"],balance=row["balance"],
                      before_pct=row["before_pct"],after_pct=row["after_pct"])
            if tool in current["measured"]:
                item["rows"]=[q["opinions"][tool] for q in current["items"]]
            out[tool][group]=item
        if "codex" not in current["measured"]:
            continue
        extra=current["needsSecond"]
        if extra and "claude" not in current["measured"]:
            continue
        used=[r for r in records if r["scenario"]==group and (r["tool"]=="codex" or extra)]
        comparison=compare_trial(group,used)
        out["hybrid"][group]=dict(rows=[q["opinions"]["final"] for q in comparison["items"]],
            inheritedRequests=len(used),requests=0,ms=None,state="posthoc",secondary=extra)
    return out


def run_application(groups, read, reps):
    """Use the same two local passes and validation contracts as the application, without SQLite."""
    from megafolder import contracts, scoped
    runs={}
    for group in groups:
        files,change=read(group)
        samples=[]
        for _ in range(reps):
            start=perf_counter_ns()
            req=contracts.make_request("discovery",files[0]["projectId"],files,live=False)
            links=scoped.discover(files)
            contracts.verify("discovery",req,contracts.envelope(req,"discovery",links),files)
            req=contracts.make_request("impact",files[0]["projectId"],files,change=change,links=links,live=False)
            rows=scoped.impact(files,change,links)
            contracts.verify("impact",req,contracts.envelope(req,"impact",rows),files)
            samples.append(round((perf_counter_ns()-start)/1_000_000,4))
        runs[group]=dict(rows=rows,ms=median(samples),times=samples)
    return runs


def study(source,reps,ledger=None):
    verify_seals()
    collection={}
    for k in ALL:
        files,change=material(BASE,k)
        samples=[]
        for rep in range(reps):
            started=perf_counter_ns()
            rows=search(files,change)
            samples.append(round((perf_counter_ns()-started)/1_000_000,5))
        collection[k]=dict(rows=rows,ms=median(samples),times=samples)
    previous=run_local(local_dir(source),reps) if source else strict_json((FIX/"legacy.local.json").read_bytes())
    improved=run_local(BASE,reps)
    app=run_application(ALL, lambda group:material(BASE,group),reps)
    methods={"search":collection,"old":previous["runs"],"local":improved["runs"],"app":app,
             **inspect_receipts(ALL,ledger)}
    answers={**strict_json((FIX/"transfer.json").read_bytes()),**strict_json((FIX/"unseen.answers.json").read_bytes())}
    measurements={}
    for method,runs in methods.items():
        entries=[]
        for k in ALL:
            files,change=material(BASE,k)
            result=runs.get(k,{})
            decisions=score(files,result["rows"],answers[k]) if result.get("rows") else []
            entries.append({"group":k,"decisions":decisions,
                            **{name:v for name,v in result.items() if name not in ("rows","links")}})
        measurements[method]=dict(detail=entries,summary={
            key:summarize([d for d in entries if d["group"] in groups]) for key,groups in GROUPS.items()})
    return (dict(when=now(),repetitions=reps,groups=GROUPS,methods=measurements,
                 source=improved["source"],baseline=previous["source"],freshBaseline=bool(source)),previous)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline",type=Path,help="신뢰하는 구버전 MegaFolder 소스 경로")
    parser.add_argument("--ledger",type=Path,help="내 기기의 독립 실험 DB를 읽기 전용으로 집계")
    parser.add_argument("--repetitions",type=int,default=7)
    parser.add_argument("--save",type=Path)
    parser.add_argument("--save-baseline",type=Path)
    args=parser.parse_args()
    if not 1<=args.repetitions<=100:
        parser.error("반복 수는 1~100회입니다.")
    results,previous=study(args.baseline,args.repetitions,args.ledger)
    for path,data in ((args.save,results),(args.save_baseline,previous)):
        if path:
            with local_dir(path).open("x",encoding="utf-8") as f:
                json.dump(data,f,indent=2,ensure_ascii=False)
    for key in GROUPS:
        print(key)
        for method,value in results["methods"].items():
            m=value["summary"][key]
            print(NAMES[method],m["status"],"판정",str(m["matched"])+"/"+str(m["files"]) if m["files"] else "—",
                  "탐지율",m["recall"] if m["files"] else "—","정밀도",m["precision"] if m["precision"] is not None else "—",
                  "간접",m["indirectRecall"] if m["files"] else "—","요청",m["requests"])


if __name__=="__main__":
    main()
