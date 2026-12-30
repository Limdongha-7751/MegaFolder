"""Read-only arithmetic for a named commission and one explicitly ordered fixed deduction.

Only propose a net figure if the prior figure can be reproduced exactly from four cited
documents. Discounts, taxes, rounding and competing rates do not fit this narrow rule.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

from . import scoped
from .graph import Graph
from .meaning import UNRELATED, review
from .reading import CODE, Q, Doc, fmt
from .units import Quantity, quantities, show

FEE=re.compile(r"수수료|중개료|위탁료")
CATEGORY=re.compile(r"^\s*(?:의\s*)?([가-힣A-Za-z0-9-]{1,15}(?:\s+[가-힣A-Za-z0-9-]{1,15})?)"
                    r"\s+(?:식별자|코드|기호)(?:는|은|가|이|:|=)\s*([A-Za-z][A-Za-z0-9_-]{1,22}?)(?:이다|입니다|[.\s]|$)")
BEFORE=re.compile(r"(?:가격|판매가|대금|금액|대가|매출액|거래액)에서\s*(?:(?:중개|판매|거래|위탁)\s*)?"
                  r"(?:수수료|중개료|위탁료)(?:를|을)?\s*(?:뺀|제한|공제한|차감한)\s*(?:뒤|후|다음)")
AFTER=re.compile(r"^\s*(?:을|를)?\s*(?:한\s*번\s*)?(?:더\s*)?(?:뺀다|뺍니다|차감한다|공제한다|제한다|차감합니다|공제합니다)")
COST=re.compile(r"(?:[가-힣]{1,10}(?:비|비용|료)|고정액)(?:으로|로|은|는|을|를)?\s*$")
RESULT=re.compile(r"남(?:는|습|다|을)|실수령|정산[액금]|입금|수령(?:액|한|합)|지급[액금]")
EXCLUDE=re.compile(r"세금|부가세|세액|할인|할증|추가|포함|절사|반올림|버림|올림|유예|면제|상한|하한|"
                   r"환급|제외|이상|미만|이하|최대|최소|않|없|아닌|아니|미정|검토|다만|예외|다른|수량별|"
                   r"임의|확인\s*필요|가정|예상|합산|수수료가\s*별도|최종\s*전|[+−\-]\s*\d|"
                   r"(?:한|두|세|네|\d+)\s*(?:건당|회당)|\d\s*배")
RATE_CHANGE=re.compile(r"수수료(?:율)?|위탁료(?:율)?|중개료(?:율)?")
KEPT=re.compile(r"(?:그대로(?:다|입니다)?|같다|유지(?:한다|합니다)?|바꾸지\s*않(?:는다|습니다)|"
                r"변경하지\s*않(?:는다|습니다))$")


def clear(doc):
    return (len(doc.text.strip())<=160 and not doc.archive and not doc.csv and not doc.data
            and not scoped.ACTIVE.search(doc.text) and not UNRELATED.search(doc.text)
            and not EXCLUDE.search(doc.text))


def names(doc,title,category):
    return bool(re.search(r"(?<![가-힣A-Za-z0-9])"+re.escape(title)+r"['’”」〉》]?(?:의)?\s+"
                          +re.escape(category)+r"(?=[\s은는이가을를의.])",doc.text))


@dataclass(frozen=True)
class Policy:
    owner: Doc
    title: str
    category: str
    code: str
    schedule: Doc
    rate: Quantity
    record: str


def policies(docs):
    for doc in docs:
        titles=list(Q.finditer(doc.text))
        if len(titles)!=1:
            continue
        title=titles[0]
        m=CATEGORY.match(doc.text[title.end():])
        if not m or not CODE.fullmatch(m[2]):
            continue
        for table in docs:
            if table.id==doc.id:
                continue
            lines=[line.strip() for line in table.text.splitlines() if
                   re.fullmatch(re.escape(m[2])+r"\s+(?:(?:판매|중개|거래|위탁)\s*)?"
                               r"(?:수수료|중개료|위탁료)(?:율)?\s*[:=]?\s*\d{1,2}(?:\.\d{1,3})?\s*%",line.strip())]
            if len(lines)!=1 or CODE.findall(table.text).count(m[2])!=1:
                continue
            points=quantities(lines[0])
            if len(points)==1 and points[0].unit=="%":
                yield Policy(doc,title[1],m[1],m[2],table,points[0],lines[0])


def deduction(doc):
    amounts=quantities(doc.text)
    marker=BEFORE.search(doc.text)
    if (not marker or len(amounts)!=1 or amounts[0].unit!="원" or len(FEE.findall(doc.text))!=1):
        return None
    value=amounts[0]
    if (value.start<=marker.end() or not COST.search(doc.text[marker.end():value.start])
            or not AFTER.match(doc.text[value.end:])):
        return None
    return value


@dataclass(frozen=True)
class Net:
    source: Policy
    clause: Doc
    flat: Quantity
    receipt: Doc
    gross: Quantity
    net: Quantity

    def route(self):
        return ((self.source.owner,self.source.code),(self.source.schedule,self.source.record),
                (self.clause,self.flat.raw),(self.receipt,self.net.raw))


def deductions(docs):
    if len(docs)>24 or not any(FEE.search(d.text) and BEFORE.search(d.text) for d in docs):
        return []
    valid=[d for d in docs if clear(d)]
    rules=[(d,q) for d in valid if (q:=deduction(d))]
    output=[]
    for policy in policies(valid):
        for clause,fixed in rules:
            if (clause.id in (policy.owner.id,policy.schedule.id)
                    or not names(clause,policy.title,policy.category)):
                continue
            for end in valid:
                if (end.id in (policy.owner.id,policy.schedule.id,clause.id)
                        or not names(end,policy.title,policy.category) or not RESULT.search(end.text)):
                    continue
                points=quantities(end.text)
                if len(points)!=2 or any(q.unit!="원" or q.value<=0 for q in points):
                    continue
                first,last=points
                if (first.value<=last.value or not RESULT.search(end.text[first.end:])
                        or RESULT.search(end.text[:first.start])):
                    continue
                output.append(Net(policy,clause,fixed,end,first,last))
    return output


def link(docs,index):
    for c in deductions(docs):
        path=c.route()
        for (a,x),(b,y) in zip(path,path[1:]):
            key=frozenset((a.id,b.id))
            if key not in index or index[key]["uncertain"]:
                index[key]=dict(fromId=a.id,toId=b.id,type="계산",uncertain=False,
                         fromQuote=a.quote(x),toQuote=b.quote(y),
                         reason="같은 거래 구분의 식별자, 비율표, 고정 공제 조건과 정산 기록을 대조합니다.")


def requested(policy,prefix):
    """A shared token or a suffix of another business name cannot establish identity."""
    label=re.escape(policy.title)
    category=re.escape(policy.category.split()[0])
    return bool(re.search(r"(?<![가-힣A-Za-z0-9])"+label+
                        r"['’”」〉》]?(?:의)?\s+"+category+r"(?=[\s의은는이가을를])",prefix))


def revise(docs,change,links,old,new,rows):
    if (not RATE_CHANGE.search(change[:old.start]) or not (0<=old.value<100 and 0<=new.value<100)
            or EXCLUDE.search(change[:old.start])):
        return
    if len(docs)>24:
        return
    entries=list(policies([d for d in docs if clear(d)]))
    applicable=[p for p in entries if requested(p,change[:old.start])]
    for p in entries:
        fact=rows[p.schedule.id]
        if (fact["state"]=="수정" and p.code in fact["suggestion"]
                and not any(q.code==p.code and q.schedule.id==p.schedule.id for q in applicable)):
            rows[p.schedule.id]=review(p.schedule,"이름 일부만 같아 업체와 거래 구분을 확정할 수 없습니다.",
                                       "수수료가 바뀌는 업체와 거래 구분이 맞나요?",p.record)
    if not applicable:
        return
    for p in applicable:
        for d in docs:
            if (clear(d) and names(d,p.title,p.category) and RESULT.search(d.text)
                    and len([v for v in quantities(d.text) if v.unit=="원"])>=2):
                rows[d.id]=review(d,"거래 구분과 금액은 있지만 공제 순서와 결과를 확인해야 합니다.",
                                  "정산에 적용되는 수수료와 고정 비용을 확인해 주세요.")
    found=deductions(docs)
    graph=Graph(docs,links)
    tail=[s.strip() for s in re.split(r"[.。\n,;]",change[new.end:]) if s.strip()]
    for c in found:
        p=c.source
        if p not in applicable:
            continue
        projected=rows[p.schedule.id]
        route=c.route()
        a,b=c.gross.value,c.flat.value
        before=a*(100-old.value)/100-b
        after=a*(100-new.value)/100-b
        one_change=(not tail or (re.fullmatch(r"(?:(?:으)?로)?\s*(?:(?:변경|조정|수정|인하|인상)(?:한다|합니다|했다)?|"
                                             r"내린다|높인다|올린다|바꾼다|낮춘다|줄인다|조정한다|바꿉니다)?",tail[0])
                                 and all((fixed:=KEPT.search(t)) and not EXCLUDE.search(t[:fixed.start()])
                                         and not re.search(r"\d|수정|조정|교체|높이고|바꾸고", t[:fixed.start()])
                                         for t in tail[1:])))
        chain=all((edge:=graph.edges[x.id].get(y.id)) and not edge["uncertain"]
                  for (x,_),(y,_) in zip(route,route[1:]))
        trusted=(one_change and len(applicable)==1 and chain and sum(x.receipt.id==c.receipt.id for x in found)==1
                 and all(graph.allows(x,y) for x,_ in route for y,_ in route)
                 and p.rate.value in (old.value,new.value)
                 and projected["state"]==("수정" if p.rate.value==old.value else "유지")
                 and (projected["state"]=="유지" or p.code in projected["suggestion"])
                 and c.net.value in (before,after)
                 and all(n>=0 and n==int(n) for n in (a,b,before,after)))
        if not trusted:
            rows[c.receipt.id]=review(c.receipt,"비율과 고정 공제액에 따른 계산 또는 경로가 확정되지 않았습니다.",
                             "고정 공제액과 반올림 여부를 확인해 주세요.",c.net.raw)
            continue
        shown=show(after,c.net)
        reason=(f"{p.code}에 새 비율을 적용합니다. {fmt(a)} × {fmt((100-new.value)/100)}"
                f" − {fmt(b)} = {shown}. 기존 정산액 {fmt(before)}원도 대조했습니다.")
        if c.net.value==after:
            rows[c.receipt.id]=c.receipt.row("유지",reason+" 이미 반영됐습니다.",needle=c.net.raw,path=route[:-1])
        else:
            rows[c.receipt.id]=c.receipt.row("수정",reason,needle=c.net.raw,path=route[:-1],
                                             suggestion=f"{c.net.raw} → {shown}")
