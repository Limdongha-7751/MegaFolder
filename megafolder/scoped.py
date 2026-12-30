"""Extra local checks, evaluated separately from the frozen first-pass engine.

Two deliberately narrow relations are supported. A named group may be tied to a
per-person quantity. Named, numbered durations may be added only for an explicitly
sequential process. Neither operation uses a corpus, project name or filename.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import re

from . import engine, graph
from .meaning import NCOUNT, UNRELATED, count, native, review
from .reading import Doc, fmt
from .units import parse_request, quantities, show

UNCERTAIN = re.compile(r"모름|불명|미정|가정|예시|확인\s*필요|알 수 없|어느\s*\S+인지|바뀔 수|기준 미확정")
PARALLEL = re.compile(r"동시에|병행|병렬|겹쳐|겹치|포함하지|제외|중복|간격|대기 시간|쉬는 시간")
TOTAL = re.compile(r"합계|총(?:합|량|수|계|\s)|전체\s*(?:수량|소요|시간)|걸리는\s*시간|완료까지|소요\s*시간")
UNIT = r"(?:벌|개|권|장|세트|쌍|켤레|상자|봉지|팩|병|매|통|묶음|대|조|자루|송이)"
ITEM = re.compile(rf"(?<![가-힣A-Za-z0-9])(?P<n>{NCOUNT})\s*(?P<u>{UNIT})(?![A-Za-z])")
EACH = re.compile(r"1\s*인당|한\s*명당|사람당|각각|[가-힣]{2,12}(?:마다|별로)")
ALIAS = re.compile(r"([가-힣A-Za-z]{2,18})(?:이다|입니다|라고 한다|라고 부른다)(?:[.!?\n]|$)")
STAGE = re.compile(r"(?<!\d)(\d{1,2})\s*(차|단계)\s*([가-힣]{1,14}?)(?:은|는|이|가|을|를|만|의)?\s*[:=]?\s*(?=\d)")
OWNER = re.compile(r"([A-Za-z가-힣0-9-]{2,18}(?:[ \t]+[A-Za-z가-힣0-9-]{1,18}){0,2}?)의\s*$")
SERIES = re.compile(r"직후|곧바로|이어서|순차|차례로|연속으로|즉시")
ACTIVE = re.compile(r"과거|초연\s*당시|예전|종전|지난해|옛날|지난\s*시즌|회상|이전\s*기록")


def active(d):
    return not (d.archive or d.csv or d.data or ACTIVE.search(d.text) or UNCERTAIN.search(d.text)
                or UNRELATED.search(d.text) or len(d.text)>4000)


@dataclass(frozen=True)
class Chain:
    root: Doc
    via: Doc
    end: Doc
    root_term: str
    via_term: str
    end_term: str
    rule: str
    factor: int = 0
    unit: str = ""


def per_person(docs):
    """Require a named group, a shared explicit reference and the same item and unit."""
    for src in docs:
        people = [q for q in quantities(src.text) if q.unit=="명"]
        if len(people)!=1 or len(src.titles)!=1:
            continue
        aliases = set(ALIAS.findall(src.text)) | src.titles
        for rule in docs:
            if src.id==rule.id or not EACH.search(rule.text):
                continue
            if not any(word in rule.text for word in aliases):
                continue
            rates=list(ITEM.finditer(rule.text))
            if not rates or len(rates)>2:
                continue
            rate=rates[0]
            if len(rates)>1:
                # A component of the allocation is only explanatory when explicitly labelled.
                part=rates[1]
                if (part["u"]!=rate["u"] or count(part["n"])>=count(rate["n"])
                    or not re.match(r"(?:은|는|을|를)?\s*(?:예비|여분|포함)",rule.text[part.end():])):
                    continue
            if not count(rate["n"]):
                continue
            item=re.search(r"([가-힣A-Za-z][가-힣A-Za-z0-9]{1,17}?)(?:을|를|은|는)?\s*$",rule.text[:rate.start()])
            if not item or EACH.search(item[1]) or item[1] in {"각각","인당","사람","모두","한번"}:
                continue
            for target in docs:
                if (target.id in (src.id,rule.id) or not TOTAL.search(target.text)
                        or item[1] not in target.text or PARALLEL.search(target.text)):
                    continue
                totals=list(ITEM.finditer(target.text))
                if len(totals)!=1 or totals[0]["u"]!=rate["u"]:
                    continue
                yield Chain(src,rule,target,people[0].raw,rate[0],totals[0][0],
                            "같은 대상의 인원과 한 사람당 수량을 총수량에 연결합니다.",count(rate["n"]),rate["u"])


def indexed(text):
    """Return only consecutive numeric stage facts with an explicit owner in the first phrase."""
    values={v.start:v for v in quantities(text) if v.unit in ("분","초","시간","일")}
    heads=list(STAGE.finditer(text))
    if not heads:
        return None
    label=OWNER.search(text[:heads[0].start()])
    if not label or any(m.end() not in values for m in heads):
        return None
    points=[values[m.end()] for m in heads]
    if (len(points)!=len(values) or len({(m[2],m[3]) for m in heads})>1
            or len({p.unit for p in points})!=1):
        return None
    return label[1],heads,points


def serial(docs):
    for src in docs:
        stages=indexed(src.text)
        if not stages or PARALLEL.search(src.text):
            continue
        owner,heads,points=stages
        if len(points)<2 or [int(m[1]) for m in heads]!=list(range(1,len(points)+1)):
            continue
        if any(OWNER.search(src.text[:m.start()]) for m in heads[1:]):
            continue
        topic=heads[0][3]
        stem=owner.split()[0]
        # A shortened name must be unique across named processes.
        if any(other[0]!=owner and other[0].split()[0]==stem for d in docs if d.id!=src.id
               and (other:=indexed(d.text))):
            continue
        for rule in docs:
            if (src.id==rule.id or owner not in rule.text or rule.text.count(topic)<2 or
                    not SERIES.search(rule.text) or PARALLEL.search(rule.text)):
                continue
            extra=quantities(rule.text)
            if len(extra)!=1 or extra[0].unit!=points[0].unit:
                continue
            prior=re.search(r"([가-힣]{2,14}?)(?:에|은|는|이|가|만|을|를)?\s*$",rule.text[:extra[0].start])
            if not prior:
                continue
            for target in docs:
                if (target.id in (rule.id,src.id) or not TOTAL.search(target.text)
                        or topic not in target.text or prior[1] not in target.text
                        or not re.search(r"(?<![가-힣A-Za-z0-9])"+re.escape(stem)+r"(?=\s|[의을를이가은는])",target.text)
                        or PARALLEL.search(target.text)):
                    continue
                totals=quantities(target.text)
                if len(totals)!=1 or totals[0].unit!=points[0].unit:
                    continue
                yield Chain(src,rule,target,points[0].raw,extra[0].raw,totals[0].raw,
                            "같은 대상에서 앞 공정과 번호를 매긴 단계가 연속되는지 대조합니다.")


def chains(docs):
    present=[d for d in docs if active(d)]
    # Bound pair enumeration for large collections. Leave the original pass in place.
    if len(present)>24:
        return []
    return [*per_person(present),*serial(present)]


def discover(files):
    previous=graph.discover(files)
    if not any(EACH.search(f["text"]) or STAGE.search(f["text"]) for f in files if len(f["text"])<=4000):
        return previous
    added=chains([Doc(f) for f in files])
    index={frozenset((e["fromId"],e["toId"])): e for e in previous}
    for c in added:
        for a,b,x,y in ((c.root,c.via,c.root_term,c.via_term),(c.via,c.end,c.via_term,c.end_term)):
            key=frozenset((a.id,b.id))
            if key not in index or index[key]["uncertain"]:
                index[key]=dict(fromId=a.id,toId=b.id,type="계산",reason=c.rule,
                                fromQuote=a.quote(x),toQuote=b.quote(y),uncertain=False)
    return list(index.values())

def impact(files, change, links):
    rows=engine.impact(files,change,links)
    request=parse_request(change)
    if not request or request[0].unit not in ("명","초","분","시간","일"):
        return rows
    old,new,_=request
    if old.value!=int(old.value) or new.value!=int(new.value):
        return rows
    docs=[Doc(f) for f in files]
    row={r["id"]:r for r in rows}
    anchors=[]
    scope=STAGE.search(change)
    owner=OWNER.search(change[:scope.start()]) if scope else None
    for d in docs:
        if d.archive or d.csv or d.data:
            continue
        if old.unit=="명":
            title=next(iter(d.titles)) if len(d.titles)==1 else None
            if not title or not re.search(r"(?<![가-힣A-Za-z0-9])"+re.escape(title)+r"(?=$|[ ’”'〉》을를의이가는은에])",change):
                continue
            facts=[p for p in quantities(d.text) if p.unit==old.unit]
            if len(facts)!=1 or not active(d):
                continue
            value=facts[0]
        elif owner:
            stage=indexed(d.text)
            if not stage:
                continue
            who,heads,points=stage
            matched=[p for head,p in zip(heads,points) if head.groups()==scope.groups() and p.unit==old.unit]
            if len(matched)!=1:
                continue
            if who!=owner[1]:
                # Same stage and number are not a sufficient identity match.
                if UNRELATED.search(d.text) and owner[1] not in d.text:
                    row[d.id]=d.row("유지","원문이 다른 대상의 독립된 기준이라고 명시합니다.",needle=who)
                elif row[d.id]["state"]=="수정":
                    row[d.id]=review(d,"단계 이름은 같지만 적용 대상이 다릅니다.",
                                     "이 기준도 변경에 포함되나요?",who)
                continue
            if not active(d):
                continue
            value=matched[0]
        else:
            continue
        anchors.append((d,value))
    if not anchors:
        return [row[d.id] for d in docs]
    candidates=chains(docs)
    all_totals=[c.end.id for c in candidates]
    relations=graph.Graph(docs,links)
    for src,value in anchors:
        valid=len(anchors)==1 and value.value in (old.value,new.value)
        if not valid:
            row[src.id]=review(src,"기준 자료가 여러 개이거나 현재 값이 변경 요청과 다릅니다.",
                               "어느 자료와 값을 기준으로 할까요?",value.raw)
        elif value.value==new.value:
            row[src.id]=src.row("유지","대상과 단위가 같고 새 값이 이미 반영됐습니다.",needle=value.raw)
        else:
            row[src.id]=src.row("수정","원문에서 지정한 대상과 기존 수치를 함께 확인했습니다.",
                                needle=value.raw,suggestion=f"{value.raw} → {show(new.value,value)}")
        for c in candidates:
            if c.root.id!=src.id or bool(c.factor)!=(old.unit=="명"):
                continue
            via,end=c.via,c.end
            path=[(src,value.raw),(via,c.via_term)]
            trusted=(valid and all_totals.count(end.id)==1 and via.id in relations.edges[src.id]
                     and end.id in relations.edges[via.id] and relations.allows(src,end))
            if not trusted:
                row[end.id]=review(end,"수량과 합계를 잇는 근거가 부족하거나 충돌합니다.",
                                   "산식에 쓸 원문과 대상은 무엇인가요?",c.end_term)
                continue
            if c.factor:
                total=next(ITEM.finditer(end.text))
                before,after=old.value*c.factor,new.value*c.factor
                stored=Decimal(count(total["n"]))
                shown=(str(int(after)) if total["n"].isdigit() else native(int(after))+" ")+c.unit
                expr=f"{fmt(new.value)} × {c.factor} = {fmt(after)}{c.unit}"
                same="한 사람당 지급 수량은 바뀌지 않습니다."
            else:
                _,_,steps=indexed(src.text)
                extra=quantities(via.text)[0]
                fixed=extra.value+sum(p.value for p in steps)-value.value
                before,after=fixed+old.value,fixed+new.value
                total=quantities(end.text)[0]
                stored=total.value
                shown=show(after,total)
                operands=[extra.value,*[new.value if p==value else p.value for p in steps]]
                expr=" + ".join(map(fmt,operands))+" = "+shown
                same="작업 순서와 앞 단계의 소요 시간은 바뀌지 않습니다."
            if stored not in (before,after):
                row[end.id]=review(end,"기존 합계를 원문 수치로 재현하지 못했습니다.",
                                   "합계에 포함되는 다른 항목이 있나요?",c.end_term,path)
                continue
            row[via.id]=via.row("유지",same,needle=c.via_term,path=path[:1])
            detail=f"변경 전 합계 {fmt(before)}와 변경 후 합계를 대조했습니다. {expr}."
            if stored==after:
                row[end.id]=end.row("유지",detail+" 이미 반영됐습니다.",needle=c.end_term,path=path)
            else:
                row[end.id]=end.row("수정",detail,needle=c.end_term,path=path,
                                    suggestion=f"{c.end_term} → {shown}")
    return [row[d.id] for d in docs]
