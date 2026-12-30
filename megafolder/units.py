"""Unit-safe forward checks for records of the form <identifier> <field> <quantity>.

Only follow one unambiguous binding. A dependent example must reproduce the old result
(or the already-updated value) before we propose a new one. No execution or evaluation
of source expressions is involved.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import re

from .meaning import UNRELATED, review
from .reading import CODE, fmt, number, words

CLOCK = re.compile(r"(?<!\d)([01]?\d|2[0-3])(?:시[ \t]*([0-5]?\d)분|:([0-5]\d))(?!\d)")
SCALAR = re.compile(r"(?<![\dA-Za-z.])(\d{1,3}(?:,\d{3}){1,3}|\d{1,12}(?:\.\d{1,6})?)"
                    r"[ \t]*(℃|°C|kg|cm|mm|ml|km|초|분|시간|일|원|도|점|개|명|회|g|L|m|%)(?![a-zA-Z])")
LINE = re.compile(r"(?m)^[ \t]*([A-Za-z][A-Za-z0-9_-]{0,34})[ \t=:|]+([^\n]{1,100})$")
AFTER = re.compile(r"^[ \t]*(이전|이후|늦|앞|전|후|뒤|높|낮|많|적|더|빨|증가|감소|가산|차감|빼|더하|빠르)")
SUBTRACT = ("이전","앞","전","낮","적","빨","감소","차감","빼","빠르")
INCOMPLETE = re.compile(r"미정|불명|식별\s*불가|모름|분실|지워[졌진]|누락|확인\s*필요|확정\s*전")
DISCOUNT = re.compile(r"할인|감면|차감|인하|공제|감소")
PREMIUM = re.compile(r"할증|가산|인상|증가|추가\s*부과")
CHANGE = re.compile(r"\s*(?:에서|->|→|⇒|부터)\s*")
GENERIC = set("평균 적용 고정 표준 금액 시간 변경 현행 예정 비율 시각 날짜 공통 가격 최초 일반 당일 단위 편차".split())


@dataclass(frozen=True)
class Quantity:
    value: Decimal
    unit: str
    raw: str
    start: int
    end: int


def quantities(text):
    spans = []
    for t in CLOCK.finditer(text):
        value = Decimal(int(t[1])*60+int(t[2] or t[3]))
        spans.append(Quantity(value,"시각",t[0],t.start(),t.end()))
    taken = {i for q in spans for i in range(q.start,q.end)}
    for m in SCALAR.finditer(text):
        if m.start() not in taken and (v:=number(m[1])) is not None:
            spans.append(Quantity(v,m[2],m[0],m.start(),m.end()))
    return sorted(spans,key=lambda q:q.start)


def show(value, template):
    if template.unit=="시각":
        hours, minutes=divmod(int(value),60)
        return f"{hours:02}:{minutes:02}" if ":" in template.raw else f"{hours:02}시 {minutes:02}분"
    qty=f"{int(value):,}" if "," in template.raw and value==int(value) else fmt(value)
    return qty+template.unit


def parse_request(text):
    pairs=[]
    values=quantities(text)
    for x,y in zip(values,values[1:]):
        if x.unit==y.unit and x.value!=y.value and CHANGE.fullmatch(text[x.end:y.start]):
            pairs.append((x,y,words(text[:x.start])-GENERIC))
    return pairs[0] if len(pairs)==1 else None


def extract(docs):
    for d in docs:
        if d.archive or d.csv or d.data:
            continue
        for line in LINE.finditer(d.text):
            if not CODE.fullmatch(line[1]):
                continue
            numbers=quantities(line[2])
            if len(numbers)==1:
                yield d,line[1],line[0].strip(),numbers[0]


def binding(docs, values, terms):
    keys={key for d,key,_,n in values}
    links=[]
    for doc in docs:
        if doc.archive:
            continue
        for line in re.split(r"[。!?\n;]|\.\s+",doc.text):
            if not line or UNRELATED.search(line):
                continue
            ids=keys.intersection(CODE.findall(line))
            match=terms & words(line)
            if len(ids)==1 and match:
                links.append((len(match),doc,next(iter(ids)),line,match))
    rank=max((r[0] for r in links),default=0)
    top=[l for l in links if l[0]==rank]
    if len({r[2] for r in top})==1:
        return top[0][1:]
    return None


def adjust(doc, numbers, template, candidates):
    """Get simple signed offsets or a fraction explicitly anchored to a common subject."""
    for q in numbers:
        direction=AFTER.search(doc.text[q.end:q.end+14])
        if not direction:
            continue
        if q.unit==template.unit and q.unit!="시각":
            scale=Decimal(1)
        elif template.unit=="시각" and q.unit in ("시간","분"):
            scale=Decimal(60 if q.unit=="시간" else 1)
        else:
            continue
        if q.unit not in ("시간","분") and "보다" not in doc.text[max(0,q.start-40):q.start]:
            continue
        amount=q.value*scale*(-1 if direction[1] in SUBTRACT else 1)
        yield amount,Decimal(1),None,q.raw
    if template.unit=="시각":
        return
    for source,rate,factor in candidates:
        if doc!=source and (source.tokens&doc.tokens)-GENERIC:
            yield Decimal(0),factor,source,rate.raw


def unit_rows(docs, change, graph):
    request=parse_request(change)
    if not request:
        return None
    old,new,terms=request
    values=[v for v in extract(docs) if v[3].unit==old.unit]
    if not values:
        return None
    match=binding(docs,values,terms)
    if not match:
        return None
    root,code,phrase,names=match
    targets=[v for v in values if v[1]==code]
    if len(targets)!=1:
        return None
    table,_,record,stored=targets[0]
    if root==table:
        return None
    numbers={d.id:quantities(d.text) for d in docs}
    rates=[]
    for d in docs:
        if d.archive or UNRELATED.search(d.text):
            continue
        lower,higher=bool(DISCOUNT.search(d.text)),bool(PREMIUM.search(d.text))
        if lower==higher:
            continue
        for x in numbers[d.id]:
            if x.unit=="%" and x.value<=100:
                rates.append((d,x,1+x.value*(-1 if lower else 1)/100))
    verified=stored.value in (old.value,new.value) and graph.allows(root,table)
    rows=[]
    for d in docs:
        def assess():
            if d.archive or (UNRELATED.search(d.text) and d.id not in (root.id,table.id)):
                return d.row("유지","적용 범위에서 제외된 별도 조건입니다.")
            if d==root and not any(v.unit==old.unit for v in numbers[d.id]):
                return d.row("유지",f"대상과 식별자 {code}의 대응 자체는 바뀌지 않습니다.",needle=phrase)
            if d==table:
                if not verified:
                    return review(d,"기준값 또는 대응 관계가 일치하지 않습니다.","어떤 레코드가 현행 기준인가요?",record)
                if stored.value==new.value:
                    return d.row("유지",f"{code}의 값이 이미 변경됐습니다.",path=[(root,phrase)],needle=record)
                return d.row("수정",f"대응 자료의 식별자 {code}와 단위가 일치하는 행만 변경합니다.",
                             path=[(root,phrase)],needle=record,
                             suggestion=f"{code}의 {stored.raw} → {show(new.value,stored)}")
            observations=[v for v in numbers[d.id] if v.unit==old.unit]
            related=any(w in d.text.casefold() for w in names) or code in d.codes
            if not observations:
                return d.row("유지","변경 대상과 같은 단위의 현행 값이 없습니다.")
            if INCOMPLETE.search(d.text):
                return review(d,"적용할 조건이 명시적으로 미확정입니다.","어느 현행 항목과 연결해야 하나요?")
            possibilities=[]
            for offset,mult,other,operand in adjust(d,numbers[d.id],old,rates):
                if other and not related:
                    continue
                prior,updated=old.value*mult+offset,new.value*mult+offset
                for found in observations:
                    if found.raw!=operand and found.value in (prior,updated):
                        possibilities.append((found,other,updated,mult,offset,operand))
            if possibilities:
                found,other,result,mult,offset,operand=possibilities[0]
                path=[(root,phrase),(table,record)]
                if other:
                    path.append((other,operand))
                if (len(possibilities)!=1 or not verified or result<0 or
                    (old.unit=="시각" and (result>=24*60 or result!=int(result))) or
                    any(not graph.allows(a,b) for a,b in zip([z[0] for z in path], [z[0] for z in path[1:]]+[d]))):
                    return review(d,"기준·단위·산식 또는 경로가 확정되지 않았습니다.","적용할 산식을 확인해 주세요.")
                out=show(result,found)
                if other:
                    expr=f"{new.raw} × {fmt(mult)}"
                else:
                    expr=f"{new.raw} {'+' if offset>=0 else '−'} {operand}"
                reason=f"{code}의 원래 값과 연산으로 기존 기록을 대조했습니다. {expr} = {out}."
                if result==found.value:
                    return d.row("유지",reason+" 이미 반영됐습니다.",path=path,needle=found.raw)
                return d.row("수정",reason,path=path,needle=found.raw,suggestion=f"{found.raw} → {out}")
            if "고정" in d.text and not related:
                return d.row("유지","다른 대상에 대해 고정된 값입니다.")
            if related or any(v.value==old.value for v in observations):
                return review(d,"같은 단위가 있지만 계산 관계가 충분하지 않습니다.","이 수치도 같은 조건에 속하나요?")
            return d.row("유지","현재 자료에 같은 식별자나 연산 근거가 없습니다.")
        rows.append(assess())
    return rows
