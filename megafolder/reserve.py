"""A conservative, quoted local check for per-person allocations plus a fixed shared reserve.

The original scoped engine stays frozen, including its initial evaluation. No names, test
fixtures or file paths are consulted. Rejecting either step must block the calculation.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

from . import scoped, settlement
from .graph import Graph
from .meaning import NCOUNT, count, native, review
from .reading import Doc, fmt
from .units import Quantity, quantities, parse_request

# Only recognize a single explicit cohort. Do not collapse a first team into a first class.
ORDINAL = {"첫":1, "첫째":1, "첫번째":1, "두":2, "둘째":2, "세":3, "셋째":3,
           "네":4, "넷째":4, "다섯":5, "여섯":6, "일곱":7, "여덟":8, "아홉":9, "열":10}
COHORT = re.compile(
    r"(?<![가-힣A-Za-z0-9])(?P<n>제?\s*\d{1,3}|첫째|둘째|셋째|넷째|첫(?:\s*번째)?|"
    r"(?:두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s*번째)\s*"
    r"(?P<group>모둠|그룹|팀|조|회차|기수|분반|반)(?=$|[\s의을를에은는이가과와만도.,!?])")
LABEL = re.compile(r"^[은는이가]?\s*([가-힣A-Za-z0-9-]{1,15}(?:반|팀|부|조|부서|동아리|학년))"
                   r"\s+(?:프로그램|행사|활동|수업|일정|모임)(?:이다|입니다|으로|[.\n]|$)")
ENTRY = re.compile(r"(?<![가-힣0-9])(?:1\s*인당|(?:1|한)\s*(?:명|사람)당|"
                   r"사람당|(?:참가자|참여자|학생|대원|수강생|회원|선수)마다)(?:\s|$)")
STOCK = re.compile(r"예비|여분|비상용|여유분")
SHARED = re.compile(r"공용|공동|공통|전체용|전체\s*(?:예비|여분|여유분)")
EXTRA = re.compile(r"추가|더\s*(?:두|둔|둡|놓|넣|더|준비|챙|확보|지급|배정|준)|별도|따로|덧붙")
INCLUDED = re.compile(r"(?:예비|여분|비상용|여유분)[^.\n]{0,32}(?:합[한해쳐산]|포함|더한|더해|모두)|"
                      r"(?:포함|합산)[^.\n]{0,12}(?:예비|여분|비상용|여유분)")
CAUTION = re.compile(r"없을|있을\s*때|않|않음|아니|아닌|아님|제외|빼[고는며]|제하고|하지만|대신|"
                     r"승인\s*전|미승인|누락|보류|미확인|불확실|아직|검토\s*(?:중|필요)|경우|예정|가능성|가정|"
                     r"특정|일부|추첨|선착순|모둠마다|조마다|팀마다|개인별|각자|반별|조별|"
                     r"각\s*(?:모둠|조|팀|반)|최소|최대|이상|이하|번씩|인분|(?:[0-9]+|한|두|세|네)\s*(?:번씩|배(?:씩|로)|회씩)")
NEGATIVE = re.compile(r"하지\s*않|아니[다며]|아닙|아닌|없다고|해제|고정하지|유지하지|취소|하지만|검토")
SEPARATE = re.compile(r"무관(?:하|합|한|함|이|[.\s]|$)|관계\s*없|상관\s*없|와?는?\s*별개(?:다|입|로|[.\s]|$)|독립적")
FIXED = re.compile(r"고정(?:[한합됐되이하]|[.\s]|$)|유지(?:[한합된되이하]|[.\s]|$)")
OUTSIDE = re.compile(r"(?:참가|참여|포함|해당)하지\s*않(?:는다|습니다|음)|대상에서\s*제외")
UNCHANGED = re.compile(r"(?:그대로(?:다|입니다|[ \t]+(?:유지|둔|둡|두|한다|놓))?|"
                       r"(?:유지|고정)(?:한다|합니다|된다|됩니다)?|변경하지\s*않(?:는다|습니다)|"
                       r"(?:종전|이전|기존)과\s*같(?:다|습니다)|동일(?:하다|합니다))$")
ADDITIONAL = re.compile(r"추가로|대신|다만|하지만|일부만|없[애앤]|줄이|늘리|바꾸|새로|"
                        r"더하|제외|제거|바뀌|다르게|조정|[0-9]|\b(?:한|두|세|네)\s*(?:명|장|개|권)")
U = r"[가-힣A-Za-z0-9]"
# A three-digit suffix of a decimal, signed number, fraction or grouped value is not a quantity.
ITEM = re.compile(rf"(?<![가-힣A-Za-z0-9.,:/+−\-])(?P<n>\d{{1,3}}(?:,\d{{3}}){{1,2}}|[0-9]{{1,7}}|{NCOUNT})"
                  rf"\s*(?P<u>{scoped.UNIT})(?![A-Za-z\d])")
PARTIAL = re.compile(r"(?:[+−\-]\s*|\d\s*[.,:/]\s*)\d")
ITEM_WORD = re.compile(r"([가-힣A-Za-z][가-힣A-Za-z0-9]{1,17}?)(?:을|를|은|는|이|가)?\s*$")


def number(token):
    return count(token.replace(",",""))


def group(text):
    found=set()
    for m in COHORT.finditer(text):
        key="".join(m["n"].split()).lstrip("제")
        n=int(key) if key.isdigit() else ORDINAL.get(key,ORDINAL.get(key.removesuffix("번째")))
        if n:
            found.add((m['group'],n))
    return next(iter(found)) if len(found)==1 else None


def contains(text, word):
    return bool(word and re.search(r"(?<!"+U+")"+re.escape(word)+
           r"(?=$|[\s’”'〉》」,.:;!?의을를에이가은는만과와로도])",text))


def short(d):
    # Keep every operand and identifier in the contiguous quotation on screen.
    return len(d.text.strip())<=160 and not d.csv and not d.data and not d.archive


def substantive(d):
    return short(d) and scoped.active(d) and not (d.condition or CAUTION.search(d.text))


@dataclass(frozen=True)
class Source:
    doc: Doc
    title: str
    cohort: tuple
    people: Quantity
    aliases: tuple

    def names(self, doc):
        return (self.cohort==group(doc.text) and doc.titles.issubset(self.aliases)
                and any(contains(doc.text,x) for x in self.aliases))


def source(d):
    if (not substantive(d) or len(d.titles)!=1 or not (section:=group(d.text))
            or re.search(r"[−+\-]\s*\d",d.text)):
        return None
    people=[q for q in quantities(d.text) if q.unit=="명"]
    if len(people)!=1 or people[0].value!=int(people[0].value) or not 0<people[0].value<=9999:
        return None
    title,=d.titles
    tail=d.text.split(title,1)[-1].lstrip("’”'〉》」")
    m=LABEL.match(tail)
    return Source(d,title,section,people[0],(title,m[1]) if m else (title,))


@dataclass(frozen=True)
class Allocation:
    via: Doc
    item: str
    unit: str
    each: int
    reserve: int
    phrase: str
    descriptor: str


def portion_matches(doc,limit):
    """Do not read the ordinal of an explicitly named group as a count of articles."""
    spans={(m.start(),m.end()) for m in COHORT.finditer(doc.text) if m.end()<=limit}
    return [m for m in ITEM.finditer(doc.text) if m.span() not in spans]


def allocation(d):
    if not substantive(d) or PARTIAL.search(d.text):
        return None
    rates=list(ENTRY.finditer(d.text))
    portions=portion_matches(d,rates[0].start() if rates else 0)
    if len(rates)!=1 or len(portions)!=2:
        return None
    rate,spare=portions
    if rate['u']!=spare['u'] or rates[0].end()>=rate.start():
        return None
    name=d.text[rates[0].end():rate.start()].strip()
    item=ITEM_WORD.search(name)
    if not item or item[1] in {'모두','한번','각각','총합','같은','수량'}:
        return None
    if not re.fullmatch(r"[가-힣A-Za-z0-9-]{1,18}(?:\s+[가-힣A-Za-z0-9-]{1,18}){0,2}",name):
        return None
    descriptor=name[:item.start(1)].strip()
    tail=d.text[rate.end():]
    split=re.search(r"[。.!?\n,;]|(?:하며|하고|주고|주며|나누고|받고|받으며)\s+",tail)
    if not split or split.end()>spare.start()-rate.end():
        return None
    second=tail[split.end():]
    if not (STOCK.search(second) and SHARED.search(second) and EXTRA.search(second)):
        return None
    prefix=second[:spare.start()-rate.end()-split.end()].strip()
    # Do not silently total two kinds of the same article (for example, different sizes).
    prefix=re.sub(r"^(?:공동|공용|전체용|공통|전체)\s*", "", prefix)
    prefix=re.sub(r"^(?:예비분?|비상용|여분|여유분)\s*", "", prefix)
    if not re.fullmatch(r"(?:[은는을를이가]?\s*)?(?:"
            +re.escape((descriptor+" "+item[1]).strip())+r"|"+re.escape(item[1])+r")?(?:[은는을를이가])?",prefix):
        return None
    if re.search(r"중에서?|포함|안에|나머지|일인당|씩|각각|마다|당\s",second):
        return None
    each,extra=number(rate["n"]),number(spare["n"])
    if not each or not extra or each>999 or extra>999:
        return None
    return Allocation(d,item[1],rate['u'],each,extra,rate[0],descriptor)


@dataclass(frozen=True)
class Candidate:
    src: Source
    policy: Allocation
    dest: Doc
    old_total: int
    term: str


def candidates(docs):
    if len(docs)>24:
        return []
    people=[a for d in docs if (a:=source(d))]
    policies=[r for d in docs if (r:=allocation(d))]
    results=[]
    for doc in docs:
        if not substantive(doc) or not scoped.TOTAL.search(doc.text) or not INCLUDED.search(doc.text):
            continue
        if PARTIAL.search(re.sub(r"(?<=\d),(?=\d{3}(?:,|[^\d]|$))","",doc.text)):
            continue
        n=portion_matches(doc,scoped.TOTAL.search(doc.text).start())
        if len(n)!=1 or re.search(r"따로|별도|병행|제외|1\s*인당|[명인]당",doc.text):
            continue
        for rule in policies:
            if rule.via.id==doc.id or rule.unit!=n[0]['u'] or not contains(doc.text,(rule.descriptor+" "+rule.item).strip()):
                continue
            for anchor in people:
                if (anchor.doc.id not in (doc.id,rule.via.id) and anchor.names(rule.via) and anchor.names(doc)):
                    results.append(Candidate(anchor,rule,doc,number(n[0]['n']),n[0][0]))
    return results

SINGLE_ALLOCATION=re.compile(
    rf"(?<![가-힣0-9])(?:한|1)\s*(?:명|사람|인)(?:마다|당)\s*"
    rf"(?P<item>[가-힣A-Za-z]{{2,16}}?)(?:을|를)\s*"
    rf"(?:(?P<one>하나)|(?P<n>{NCOUNT})\s*(?P<unit>{scoped.UNIT}))씩")
HISTORICAL=re.compile(r"^(?:지난해|작년|전년도|지난\s*시즌)\s*(?:[가-힣]{1,10}\s*)?(?:기록|실적|보고서|집계|명단)[.。\s:\n]")
CURRENT=re.compile(r"현재|금년|올해|이번|다음|향후|지금|기준|내년|변경|수정|새로|재사용|동일하게|다시|대신|이후")


def same_page(docs):
    """One rule and its recorded total can share a document, with an explicit item repeated."""
    sources=[s for d in docs if (s:=source(d))]
    for doc in docs:
        if (not substantive(doc) or STOCK.search(doc.text) or PARTIAL.search(doc.text)
            or re.search(r"추가|선택|일괄|일부|고정|모든\s*조|별도|최소|제외|반납|감면",doc.text)):
            continue
        rules=list(SINGLE_ALLOCATION.finditer(doc.text))
        if len(rules)!=1:
            continue
        rule=rules[0]
        suffix=doc.text[rule.end():]
        if suffix.count(rule["item"])!=1 or not contains(suffix,rule["item"]):
            continue
        amounts=list(ITEM.finditer(suffix))
        if (len(amounts)!=1 or amounts[0]["u"]!=(rule["unit"] or "개")
                or amounts[0].start()<suffix.find(rule["item"])+len(rule["item"])
                or not re.search(r"수량|대여|총[계\s]|배포|지급|지출|합계",suffix[:amounts[0].start()])):
            continue
        factor=1 if rule['one'] else count(rule['n'])
        if not factor:
            continue
        for anchor in sources:
            if anchor.doc.id!=doc.id and anchor.names(doc):
                yield anchor,doc,amounts[0],factor


def discover(files):
    original=scoped.discover(files)
    if len(files)>24 or not any(len(f["text"])<=200 and (STOCK.search(f["text"]) or
                  SINGLE_ALLOCATION.search(f["text"]) or settlement.FEE.search(f["text"])) for f in files):
        return original
    docs=[Doc(f) for f in files]
    found=candidates(docs)
    index={frozenset((e["fromId"],e["toId"])):e for e in original}
    for c in found:
        src,rule,end=c.src,c.policy,c.dest
        if sum(k.dest.id==end.id for k in found)!=1:
            continue
        for start,stop,first,last,why in (
            (src.doc,rule.via,src.people.raw,rule.phrase,"같은 집단의 인원과 한 사람당 지급량을 대조합니다."),
            (rule.via,end,rule.phrase,c.term,"지급 규정과 공용 예비분을 포함한 총수량을 대조합니다.")):
            key=frozenset((start.id,stop.id))
            if key not in index or index[key]["uncertain"]:
                index[key]=dict(fromId=start.id,toId=stop.id,type="계산",reason=why,
                                fromQuote=start.quote(first),toQuote=stop.quote(last),uncertain=False)
    for src,end,amount,_ in same_page(docs):
        key=frozenset((src.doc.id,end.id))
        if key not in index or index[key]["uncertain"]:
            index[key]=dict(fromId=src.doc.id,toId=end.id,type="계산",uncertain=False,
                    reason="같은 집단의 인원과 개인별 배정 규칙이 있는 기록을 연결합니다.",
                    fromQuote=src.doc.quote(src.people.raw),toQuote=end.quote(amount[0]))
    settlement.link(docs,index)
    return list(index.values())


def unrelated(doc,terms,cohort):
    if not short(doc) or doc.condition or scoped.UNCERTAIN.search(doc.text) or scoped.ACTIVE.search(doc.text):
        return ""
    if len(quantities(doc.text))!=1 or doc.titles or doc.codes:
        return ""
    specific=terms-{"인원","참가자","수량","기준","참여자","모둠","인원수","총원","팀원"}
    # Do not dismiss a document naming the same subject or having several values.
    if not specific or any(contains(doc.text,k) for k in specific):
        return ""
    if (SEPARATE.search(doc.text) and FIXED.search(doc.text) and not NEGATIVE.search(doc.text)
            and not re.search(r"다만|그러나|반면|별개가|무관하지|보류|필요|계획|바꾸|조건|수정|다시|갱신|변동|불명",doc.text)):
        return "원문이 변경과 별개로 고정하는 값이라고 명시합니다."
    other=group(doc.text)
    if (cohort and other and other[0]==cohort[0] and other[1]!=cohort[1]
            and OUTSIDE.search(doc.text) and not re.search(r"않는\s*것은|예정|미정|일부|일정에\s*따라",doc.text)):
        return "다른 집단으로 명시되어 있고 참여 대상에서 빠집니다."
    return ""


def fixed_policy(change,old,new):
    """A second decision cannot be assigned a fixed per-person rate or reserve."""
    tail=change[new.end:].strip()
    if re.search(r"예비|여분|수량|지급량|비상분|물량",change[:old.start]):
        return False
    clauses=[part.strip() for part in re.split(r"[.,。!;\n]",tail) if part.strip()]
    if not clauses:
        return True
    # The first sentence may end with the approved headcount change only.
    if not re.fullmatch(r"(?:(?:으)?로)?\s*(?:(?:변경|조정|수정|확정|정정|상향|하향|교체|증원|축소)"
                        r"(?:한다|합니다|했다|했습니다|된다)?|(?:바꾼|늘린|줄인|옮긴|높인|낮춘|정한|한)"
                        r"(?:다)?|(?:늘립|줄입|바꿉)니다)?",clauses[0]):
        return False
    return all(UNCHANGED.search(c) and not ADDITIONAL.search(c) for c in clauses[1:])


def apply(files,change,links,prior):
    req=parse_request(change)
    if (not req or len(files)>24 or len(quantities(change))!=2 or scoped.UNCERTAIN.search(change)
            or scoped.ACTIVE.search(change) or re.search(r"[−+\-]\s*\d",change)):
        return prior
    old,new,terms=req
    docs=[Doc(f) for f in files]
    marked={r["id"]:r for r in prior}
    cohort=group(change) if old.unit=="명" else None
    supported=[d for d in docs if marked[d.id]["state"]=="수정"]
    if supported:
        for d in docs:
            row=marked[d.id]
            if (cohort and short(d) and cohort==group(d.text) and HISTORICAL.search(d.text.strip())
                    and not re.search(r"작년|지난해|전년도|지난\s*시즌",change)
                    and not CURRENT.search(d.text) and not scoped.UNCERTAIN.search(d.text)
                    and not d.condition and not d.titles and not d.codes):
                marked[d.id]=d.row("유지","이전 기간의 실적 기록이며 현재 수량에 적용할 근거가 없습니다.")
                continue
            if row["state"]!="검토" or row["evidence"]:
                continue
            if why:=unrelated(d,terms,cohort):
                marked[d.id]=d.row("유지",why)
    if old.unit=="%":
        settlement.revise(docs,change,links,old,new,marked)
    if (not cohort or old.value!=int(old.value) or new.value!=int(new.value)
            or not 0<old.value<=9999 or not 0<new.value<=9999):
        return list(marked.values())
    anchors=[s for d in docs if (s:=source(d)) and contains(change,s.title) and s.cohort==cohort]
    allowed_change=fixed_policy(change,old,new)
    found=candidates(docs)
    # A quoted event can have several groups. Its title alone must not decide which one changes.
    for d in docs:
        if not short(d):
            continue
        s=source(d)
        if s and contains(change,s.title) and s.cohort!=cohort and marked[d.id]["state"]=="수정":
            marked[d.id]=review(d,"행사 명칭은 같지만 원문에 적힌 집단이 다릅니다.",
                                "변경 대상에 이 집단도 포함되나요?",s.people.raw)
        if (group(d.text)==cohort and scoped.TOTAL.search(d.text) and INCLUDED.search(d.text)
                and (any(a.names(d) for a in anchors) or any(contains(change,t) for t in d.titles))):
            marked[d.id]=review(d,"같은 집단의 개인별 지급량과 공용 예비분을 함께 검증해야 합니다.",
                                "공용 예비분이 별도로 더해지는 수량인가요?")
    graph=Graph(docs,links)
    for c in found:
        s,r,end=c.src,c.policy,c.dest
        if s not in anchors:
            continue
        a,b=s.doc,r.via
        check=marked[a.id]
        allowed=(allowed_change and len(anchors)==1 and sum(x.dest.id==end.id for x in found)==1
                 and s.people.value in (old.value,new.value)
                 and check["state"]==("수정" if s.people.value==old.value else "유지")
                 and all(graph.allows(x,y) for x,y in ((a,b),(b,end),(a,end)))
                 and all((edge:=graph.edges[x.id].get(y.id)) and not edge.get('uncertain')
                         for x,y in ((a,b),(b,end))))
        if not allowed:
            marked[end.id]=review(end,"인원과 고정 예비분을 잇는 근거가 불확실하거나 충돌합니다.",
                                  "같은 대상의 인원, 지급 기준, 예비분을 확인할 수 있을까요?",c.term)
            continue
        path=[(a,s.people.raw),(b,r.phrase)]
        before=int(old.value)*r.each+r.reserve
        after=int(new.value)*r.each+r.reserve
        if c.old_total not in (before,after):
            marked[end.id]=review(end,"한 명당 수량과 공용 예비분으로 기존 합계를 확인하지 못했습니다.",
                                 "합계에 다른 항목도 들어가나요?",c.term,path)
            continue
        individual=f"지급 기준은 그대로입니다. 1인당 {r.each}{r.unit}, 공용 예비분 {r.reserve}{r.unit}."
        marked[b.id]=b.row("유지",individual,needle=r.phrase,path=path[:1])
        expr=f"{fmt(new.value)} × {r.each} + {r.reserve} = {after}{r.unit}"
        detail=f"공용 예비분은 한 번만 더합니다. 기존 합계 {before}{r.unit}과 대조했습니다. {expr}."
        if c.old_total==after:
            marked[end.id]=end.row("유지",detail+" 새 합계가 이미 반영됐습니다.",needle=c.term,path=path)
        else:
            shown=(f"{after:,}" if "," in c.term else str(after)) if c.term[0].isdigit() else native(after)+" "
            marked[end.id]=end.row("수정",detail,needle=c.term,path=path,
                                   suggestion=f"{c.term} → {shown}{r.unit}")
    for s,doc,total,each in same_page(docs):
        if s not in anchors:
            continue
        edge=graph.edges[s.doc.id].get(doc.id)
        measured=number(total['n'])
        before=old.value*each
        after=new.value*each
        if (not allowed_change or len(anchors)!=1 or not edge or edge.get("uncertain")
                or not graph.allows(s.doc,doc) or s.people.value not in (old.value,new.value)
                or marked[s.doc.id]["state"]!=("수정" if s.people.value==old.value else "유지")
                or measured not in (before,after)):
            marked[doc.id]=review(doc,"개인별 배정 규칙과 현재 수량을 확인할 수 없습니다.",
                                  "적용할 인원과 수량을 다시 확인해 주세요.",total[0])
            continue
        path=[(s.doc,s.people.raw)]
        shown=fmt(after)+total["u"]
        detail=f"인원과 한 명당 배정량을 대조했습니다. {fmt(new.value)} × {each} = {shown}."
        if measured==after:
            marked[doc.id]=doc.row("유지",detail+" 이미 반영됐습니다.",needle=total[0],path=path)
        else:
            marked[doc.id]=doc.row("수정",detail,needle=total[0],path=path,suggestion=f"{total[0]} → {shown}")
    return [marked[d.id] for d in docs]


def impact(files,change,links):
    prior=scoped.impact(files,change,links)
    by_id={f["id"]:f for f in files}
    # Also guard arithmetic proposed by the frozen baseline. It can mistake a suffix for a whole count.
    for i,row in enumerate(prior):
        left,arrow,_=row["suggestion"].partition("→")
        if row["state"]!="수정" or not arrow or not ITEM.fullmatch(left.strip()):
            continue
        quotes=[row["quote"],*[e["quote"] for e in row["evidence"]]]
        if any(PARTIAL.search(q) for q in quotes):
            prior[i]=review(Doc(by_id[row["id"]]),"숫자 일부만 수량으로 인식했을 수 있습니다.",
                            "수량 전체와 단위를 확인해 주세요.",left.strip())
    return apply(files,change,links,prior)
