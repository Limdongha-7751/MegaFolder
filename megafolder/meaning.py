"""Small Korean grammars for *explicit* identity, comparisons, timed events and units.

No file or project names are consulted. A missing binding never selects a value by position.
This is an inspectable local fallback, not a replacement for language-model inference.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
import re

from .reading import fmt, number

ONES = ("", "한", "두", "세", "네", "다섯", "여섯", "일곱", "여덟", "아홉")
TENS = ("", "열", "스물", "서른", "마흔", "쉰", "예순", "일흔", "여든", "아흔")


def native(n):
    if not 0 < n < 100:
        return str(n)
    return "스무" if n == 20 else TENS[n//10]+ONES[n%10]


COUNTS = {native(n): n for n in range(1, 100)}
COUNTS.update({"하나": 1, "둘": 2, "셋": 3, "넷": 4, "스물": 20})
NCOUNT = r"(?:\d{1,3}|" + "|".join(sorted(COUNTS, key=len, reverse=True)) + ")"


def count(s):
    return int(s) if s.isdigit() else COUNTS.get(s)


NAME = r"[가-힣A-Za-z·]{1,18}?"
PERSON = re.compile(rf"(?:^|[\s,])(?:(?P<role>{NAME})[ \t]+)?(?P<who>{NAME})(?:은|는|이|가|의 나이는)"
                    r"\s*(?:현재\s*|지금\s*|만\s*){0,2}(?P<age>\d{1,3})\s*(?P<unit>살|세)"
                    r"(?!인|의|보다|였던|짜리)")
DIFF = re.compile(rf"(?:(?P<who>{NAME})(?:은|는|이|가)\s*)?(?:현재\s*)?(?P<base>\d{{1,3}})\s*(?:세|살)"
                  rf"(?:인|인\s*|의|)\s*(?P<other>{NAME})보다\s*(?P<count>{NCOUNT})\s*"
                  r"(?P<unit>살|세)\s*(?P<direction>많|적|어리)")
AGE = re.compile(rf"(?P<who>{NAME})(?:의\s*)?(?:나이|연령)(?:를|을|는|은|만)?\s*(?:만\s*)?"
                 r"(?P<old>\d{1,3})\s*(?:세|살)\s*(?:에서|→|->|⇒)\s*(?:만\s*)?"
                 r"(?P<new>\d{1,3})\s*(?:세|살)")
TIME = re.compile(r"회상|과거|옛날|당시|그때|플래시백|\d+\s*년 전|현재|지금|오늘|현시점")
PRESENT = {"현재","지금","오늘","현시점"}
FILLER = PRESENT | {"당시","그때","만","실제","작품의","실은","그리고","역시","또한","인물","장면","나이"}
OTHER = re.compile(r"동명이인|이름만\s*같|다른\s*인물")


@dataclass(frozen=True)
class AgeFact:
    doc: object
    who: str
    role: str
    value: int
    unit: str
    quote: str
    past: bool
    other: bool


def ages(doc):
    """Capture a role and a named subject only when the sentence actually states an age."""
    past = False
    for clause in re.split(r"(?<=[.!?;。])|\n", doc.text):
        last = 0
        for m in PERSON.finditer(clause):
            for t in TIME.finditer(clause, last, m.end()):
                past = t[0] not in PRESENT
            role = (m["role"] or "").strip()
            if role in FILLER or TIME.search(role):
                role = ""
            yield AgeFact(doc,m["who"],role,int(m["age"]),m["unit"],m[0].strip(),
                          past or clause[m.end():].startswith(("였","이었")),bool(OTHER.search(clause)))
            last=m.end()
        for t in TIME.finditer(clause, last):
            past = t[0] not in PRESENT


def review(d, reason, q, needle="", path=()):
    return d.row("검토",reason,question=q,needle=needle,path=path)


def age_rows(docs, query, graph):
    target, old, new = query["who"],int(query["old"]),int(query["new"])
    facts = [f for d in docs for f in ages(d)]
    now = [f for f in facts if not f.past and not f.doc.archive]
    bindings = [f for f in now if f.role and not f.other and target in (f.role,f.who)]
    related = {f.who if f.role==target else f.role for f in bindings}
    uncertain = len(related)>1
    same_name = {f.who for f in now if f.other}
    labels = defaultdict(set)
    for f in now:
        if f.role:
            labels[f.who].add(f.role)
    same_name.update(n for n,roles in labels.items() if len(roles)>1)
    aliases = related | {target}
    for d in docs:
        candidates = [f for f in facts if f.doc==d]
        active = [f for f in candidates if not f.past and not f.other
                  and (f.who in aliases or f.role in aliases)]
        if d.archive or (candidates and not active and all(f.past or f.other for f in candidates)):
            yield d.row("유지","과거 시점 또는 별개의 인물로 명시된 기록입니다.")
            continue
        if active:
            f = active[0]
            direct = target in (f.who,f.role)
            path = [] if direct else [(b.doc,b.quote) for b in bindings if b.who in (f.role,f.who)
                                       or b.role==f.who][:1]
            ambiguous = (not direct and (uncertain or not path) or
                         f.who in same_name and target != f.role or
                         any(not graph.allows(a, d) for a,_ in path))
            if ambiguous or len({a.value for a in active})>1 or f.value not in (old,new):
                yield review(d,"같은 이름, 시점 또는 기준 연령이 일치하지 않습니다.",
                             "어느 인물의 현재 연령을 기준으로 할까요?",f.quote)
            elif f.value == new:
                yield d.row("유지","해당 인물의 현행 연령이 변경안과 같습니다.",needle=f.quote,path=path)
            else:
                binding = (f"‘{f.role}’과 ‘{f.who}’는 한 문장에서 같은 사람을 지칭합니다. " if f.role
                           else f"‘{target}’의 현재 연령을 확인했습니다. ")
                yield d.row("수정",binding+"회상과 다른 인물의 나이는 보존합니다.",needle=f.quote,path=path,
                            suggestion=f"현재 시점의 {f.who} 나이만 {old}{f.unit} → {new}{f.unit}로 변경하세요.")
            continue
        diffs = list(DIFF.finditer(d.text))
        if not diffs:
            if any(n in d.text for n in aliases) and re.search(r"\d\s*(?:살|세)", d.text) and not candidates:
                yield review(d,"연령 표현이 있지만 주어를 확정하지 못했습니다.","누구의 현재 나이인가요?")
            else:
                yield d.row("유지","변경할 인물의 현재 나이나 나이 차를 가리키는 근거가 없습니다.")
            continue
        m = diffs[0]
        who, ref, base = m["who"], m["other"], int(m["base"])
        before = count(m["count"]) * (1 if m["direction"]=="많" else -1)
        after = new-base
        anchor = next((b for b in bindings if who in (b.who,b.role) and b.value in (old,new)
                       and graph.allows(b.doc,d)),None)
        identity = who==target or anchor is not None
        path = [(anchor.doc,anchor.quote)] if anchor else []
        references = [f for f in now if not f.other and
                      (f.who==ref or (f.role and f.role.endswith(ref)))]
        clash = any(f.value!=base for f in references)
        markers = list(TIME.finditer(d.text[:m.start()]))
        if markers and markers[-1][0] not in PRESENT:
            yield d.row("유지","이 비교는 회상 시점에 한정됩니다.",needle=m[0])
        elif (not identity or who in same_name or uncertain or clash or len(diffs)!=1
              or before not in (old-base,after)):
            yield review(d,"인물의 역할·기준 나이·기존 차이를 한 가지로 연결할 수 없습니다.",
                         "비교의 주어와 기준 인물이 변경 요청 속 인물과 일치하나요?",m[0],path)
        elif after==before:
            yield d.row("유지",f"새 나이 차 {new} − {base} = {after}가 이미 반영됐습니다.",needle=m[0],path=path)
        else:
            newgap = (native(abs(after)) if not m["count"].isdigit() and m["unit"]=="살" else str(abs(after)))
            oldtext = f'{m["count"]} {m["unit"]}'
            newtext = f'{newgap} {m["unit"]}'
            if after==0:
                suggestion=f"‘{who}’와 ‘{ref}’의 관계를 동갑으로 적으세요."
            elif after*before<0:
                suggestion=f"비교 구절을 ‘{ref}보다 {newtext} "+("많다" if after>0 else "적다")+"’로 변경하세요."
            else:
                suggestion=f"나이 차 ‘{oldtext}’ → ‘{newtext}’로 변경하세요."
            yield d.row("수정",f"‘{who}’의 새 연령과 ‘{ref}’의 고정 연령을 비교하면 "
                        f"{new} − {base} = {after}입니다.",needle=m[0],path=path,suggestion=suggestion)


DURATION = re.compile(r"(?P<target>[\w·-]{1,20}(?:[ \t]+[\w·-]{1,20}){0,5}?)(?:의|은|는)\s*"
                      r"(?:(?:재생|실행|작동|표시|지속|노출|유지)\s*)?(?:길이|시간|지속시간)(?:만|은|을|를|이|가)?\s*"
                      r"(?:(?:\d{1,6}(?:\.\d+)?)\s*(?:초|분|시간)에서\s*)?"
                      r"(?P<length>\d{1,6}(?:\.\d{1,6})?)\s*(?P<unit>초|분|시간)(?:으로|로|만|까지|$)")
IDENT = r"(?:[A-Za-z][A-Za-z0-9_-]{0,47}|\d{1,16}[A-Za-z][A-Za-z0-9_-]{0,27})"
SLOT = re.compile(rf"^[ \t]*(?P<key>{IDENT})[ \t]*[=:][ \t]*(?P<n>\d{{1,9}}(?:\.\d{{1,6}})?)"
                  r"[ \t]*(?P<unit>초|분|시간)?[ \t]*$",re.M)
UNIT = re.compile(r"[\[(（][ \t]*(?:단위[ \t]*[:：]?[ \t]*)?(초|분|시간)[ \t]*[\])）]")
ACT = re.compile(rf"(?:시작|기준|개시|출발)(?:한|점)?\s*(?:후|뒤|\+)\s*(?P<start>\d{{1,8}}(?:\.\d{{1,6}})?)"
                 rf"\s*(?P<unit>초|분|시간)(?:에|부터)\s*(?P<event>[\w· -]{{1,48}}?)(?:을|를)\s*"
                 rf"(?:(?P<count>{NCOUNT})\s*(?:번|회)\s*)?(?:재생|실행|작동|표시|노출|진행|울린)")
INSTANT = re.compile(r"(?:끝나|마치|종료|끝난|완료|멈추|끝날)[^.!?\n]{0,14}?(?:즉시|바로|동시에|대로|자마자|직후)")
OUT = re.compile(r"(?:시작|기준|개시|출발)(?:한|점)?\s*(?:후|뒤|\+)\s*(\d{1,8}(?:\.\d{1,6})?)\s*(초|분|시간)")
UNRELATED = re.compile(r"관계\s*없|상관\s*없|무관|독립적으로\s*고정|영향을\s*받지")
MAP = re.compile(r"(?:실행|재생|처리|사용|적용|연결|맡|담당|배정|대응|지정|호출|식별|신호|코드|큐|[=:→])")


def slots(doc):
    header = UNIT.search(doc.text)
    for m in SLOT.finditer(doc.text):
        yield m["key"],number(m["n"]),m["unit"] or (header[1] if header else ""),m[0].strip()


def assignments(doc, target, keys):
    if doc.archive or not target:
        return
    for sentence in re.split(r"[\n.!?;。]|,\s+",doc.text):
        if target not in sentence or UNRELATED.search(sentence) or not MAP.search(sentence):
            continue
        if not re.search(r"(?:^|[\s‘'“「])"+re.escape(target)+r"(?=$|[\s‘’'”:→=]|[이가은는을를의로와과만])",sentence):
            continue
        found = {k for k in re.findall(IDENT,sentence) if k in keys}
        for key in sorted(found):
            yield key, sentence.strip()


def schedule_rows(docs, m, graph):
    name, length, unit = m["target"].strip(),number(m["length"]),m["unit"]
    values = [(d,k,v,u,line) for d in docs if not d.archive for k,v,u,line in slots(d) if u in ("",unit)]
    keys = {k for d,k,v,u,line in values}
    links = [(d,k,line) for d in docs for k,line in assignments(d,name,keys)]
    codes = {k for d,k,line in links}
    chosen = [(d,k,v,line) for d,k,v,u,line in values if k in codes and u==unit]
    unique = len(codes)==1 and len(chosen)==1
    supported = unique and graph.allows(links[0][0],chosen[0][0])
    if supported:
        origin, key, phrase = links[0]
        table, _, prior, row = chosen[0]
    for d in docs:
        own = [v for v in values if v[0]==d]
        triggers = [a for a in ACT.finditer(d.text) if a["event"].strip()==name]
        mapping = [x for x in links if x[0]==d]
        if d.archive or (UNRELATED.search(d.text) and not (own or triggers or mapping)):
            yield d.row("유지","과거 자료이거나 변경 대상과 독립적으로 고정된 조건입니다.")
        elif own:
            if not supported:
                yield review(d,"시간 단위 또는 대상과 식별자의 유일한 대응을 확인할 수 없습니다.",
                             "이 설정표에서 어느 식별자가 변경 대상이며 시간 단위는 무엇인가요?")
            elif d!=table:
                yield d.row("유지","이 표에는 지정한 식별자의 시간 설정이 없습니다.")
            elif prior==length:
                yield d.row("유지",f"{key}의 값이 이미 {fmt(length)}{unit}입니다.",
                            needle=row,path=[(origin,phrase)])
            else:
                replacement = re.sub(r"([=:][ \t]*)\d+(?:\.\d+)?",lambda x:x[1]+fmt(length),row,count=1)
                yield d.row("수정",f"‘{name}’의 식별자는 {key}입니다. 같은 값의 다른 항목은 보존합니다.",
                            needle=row,path=[(origin,phrase)],suggestion=f"‘{row}’ → ‘{replacement}’로 변경하세요.")
        elif triggers:
            a = triggers[0]
            tail = d.text[a.end():]
            end = list(OUT.finditer(tail))
            if (not supported or not graph.allows(table,d) or not graph.allows(origin,d)
                or len(triggers)!=1 or not INSTANT.search(tail) or len(end)!=1
                or end[0][2]!=unit or a["unit"]!=unit or re.search(r"간격|대기 후|추가로|겹쳐|동시 재생",tail)):
                yield review(d,"대응표나 재생 종료와 후속 동작의 연결에 불확실성이 있습니다.",
                             "실제 식별자, 재생 횟수, 종료 즉시 이어지는 동작의 시각을 확인해 주세요.",a[0])
                continue
            start, times, recorded = number(a["start"]),count(a["count"] or "1"),number(end[0][1])
            if not times:
                yield review(d,"재생 횟수를 확정할 수 없습니다.","실제 반복 횟수는 몇 회인가요?")
                continue
            updated = start+times*length
            expr = f"{fmt(start)} + {fmt(length)}" + (f" × {times}" if times!=1 else "")
            path = [(origin,phrase),(table,row)]
            reason = f"‘{name}’ → {key}. 즉시 이어지는 동작은 {expr} = {fmt(updated)}{unit}입니다."
            if recorded==updated:
                yield d.row("유지",reason+" 이미 반영됐습니다.",needle=end[0][0],path=path)
            else:
                if recorded!=start+times*prior and prior!=length:
                    reason+=" 기존 기록도 이전 산식과 달라 원문 대조가 필요합니다."
                yield d.row("수정",reason,needle=end[0][0],path=path,
                            suggestion=f"후속 동작의 시각을 {fmt(recorded)}{unit} → {fmt(updated)}{unit}로 변경하세요.")
        elif mapping and len(codes)>1:
            yield review(d,"같은 대상에 서로 다른 식별자가 배정됐습니다.","어느 쪽이 현재 유효한 대응인가요?")
        elif mapping:
            yield d.row("유지",f"‘{name}’과 {mapping[0][1]}의 대응은 유지됩니다. 이 구절은 길이를 정하지 않습니다.",
                        needle=mapping[0][2])
        elif name in d.text and re.search(r"\d\s*"+unit,d.text):
            yield review(d,"대상과 시간 값이 함께 있으나 용도를 확정하지 못했습니다.",
                         "이 값은 변경 대상의 길이를 나타내나요?")
        else:
            yield d.row("유지","대상의 시간 설정이나 이에 이어지는 동작을 찾지 못했습니다.")


def explicit_relations(docs):
    """Extract grounded links without access to the change, filenames, or expected decisions."""
    facts = [f for d in docs if not d.archive for f in ages(d) if not f.past and not f.other]
    edges = {}

    def link(a, b, kind, left, right, reason):
        if a.id!=b.id and not (a.archive or b.archive):
            edges.setdefault(frozenset((a.id,b.id)),dict(fromId=a.id,toId=b.id,type=kind,
                             fromQuote=a.quote(left),toQuote=b.quote(right),reason=reason,uncertain=False))

    for f in facts:
        if not f.role:
            continue
        for other in facts:
            if other.who in (f.role,f.who):
                link(f.doc,other.doc,"동일 인물·별칭",f.quote,other.quote,
                     f"‘{f.role}’과 ‘{f.who}’의 현행 설정을 대조합니다.")
        for d in docs:
            for m in DIFF.finditer(d.text):
                if m["who"] in (f.who,f.role):
                    link(f.doc,d,"계산",f.quote,m[0],f"‘{f.who}’의 연령과 다른 사람의 나이 차가 연결됩니다.")
    tables = [(d,k,u,line) for d in docs if not d.archive for k,_,u,line in slots(d) if u]
    keys = {k for d,k,u,line in tables}
    if not keys:
        return edges
    for dest in docs:
        if dest.archive:
            continue
        for a in ACT.finditer(dest.text):
            target = a["event"].strip()
            for src in docs:
                for key,phrase in assignments(src,target,keys):
                    for table,k,u,line in tables:
                        if key!=k or a["unit"]!=u:
                            continue
                        link(src,table,"참조",phrase,line,f"‘{target}’은 {k}의 시간 설정을 참조합니다.")
                        link(table,dest,"계산",line,a[0],f"{k}의 길이가 ‘{target}’의 종료 시각에 쓰입니다.")
    return edges
