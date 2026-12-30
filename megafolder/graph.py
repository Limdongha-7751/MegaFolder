"""Local candidate graph. Its inputs contain no change request or answer key."""
from __future__ import annotations

import itertools
import re
from collections import deque

from .meaning import explicit_relations
from .reading import Doc, cosine, ordered, tfidf

DISPLAY = re.compile(r"표시|배지|라벨|화면|배너|출력|판정|등급|안내문|상태")
RULE = re.compile(r"통과|합격|초과|달성|실패|재도전|성공 여부|인증|마감|면제|등급")


def pair(a, b, score):
    def link(kind, reason, mark="", other="", uncertain=False):
        return {"fromId": a.id, "toId": b.id, "type": kind,
                "fromQuote": a.quote(mark), "toQuote": b.quote(other or mark),
                "reason": reason, "uncertain": uncertain}

    # A historical document may be read, but it is never used as an active dependency.
    if a.archive or b.archive:
        return None
    # Structured matches take precedence over lexical proximity.
    if a.formula:
        if b.cases:
            return link("계산", "시작값과 기대 합계를 반환식의 입력·출력에 대응시킬 수 있습니다.", "return", b.cases[0][0])
        if b.threshold:
            return link("조건·선행", "계산 결과가 임계값 비교의 입력일 수 있습니다.", "return", "return", True)
    if a.prices and b.formula:
        return link("계산", "계산식이 키로 찾는 수치표 후보입니다.", next(iter(a.prices)), b.formula[2], True)
    if a.threshold and RULE.search(b.text) and DISPLAY.search(b.text):
        return link("조건·선행", "임계값 비교가 결과 표시의 선행 조건입니다.", "return", RULE.search(b.text)[0])
    if a.cases and DISPLAY.search(b.text):
        match = next((k for k, *_ in a.cases if k and k in b.text), None)
        if match:
            return link("계산", f"같은 실행 ID {match[:48]}의 기대값과 화면을 비교해야 합니다.", match)
    if a.records:
        if b.formula and any(b.formula[4] in v for v in a.records.values()):
            return link("계산", "레코드의 입력 필드를 계산식에서 참조합니다.", b.formula[4])
        common = ordered(a.records.keys() & (b.codes | {k for k, *_ in b.cases}))
        if common:
            return link("참조", f"설정 항목 {common[0]}을 다른 파일에서 사용합니다.", common[0])
    for name, handle in a.aliases:
        if handle in b.text or name in b.text:
            return link("동일 인물·별칭", "본문에 선언된 이름과 다른 호칭을 함께 확인했습니다.",
                        name, handle if handle in b.text else name)
    if not a.data and not a.csv and not a.formula:
        common = ordered(a.codes & (set(b.prices) | b.codes))
        if common and not (DISPLAY.search(a.text) and b.records) and (b.data or b.csv or re.search(r"코드|식별|기록|호출|성공|등록|별칭", a.text)):
            return link("동일 인물·별칭" if b.prices else "참조",
                        f"서술 속 식별자 {common[0]}이 설정 또는 다른 기록에도 등장합니다.", common[0])
    shared = ordered(a.fields.keys() & b.fields.keys())
    if shared:
        key = shared[0]
        if a.fields[key] != b.fields[key]:
            if len(shared) == 1 and set(a.fields) != set(b.fields):
                return link("설정·결정", f"같은 속성 ‘{key}’이지만 대상과 표기 방식이 다를 수 있습니다.",
                            key, uncertain=True)
            return link("충돌", f"‘{key}’ 값이 다릅니다. 대상과 적용 시점을 확인하세요.", key, uncertain=True)
        return link("설정·결정", f"‘{key}’ 항목의 설정값이 같습니다.", key)
    if a.titles and (common := ordered(a.titles & b.titles)):
        return link("참조", f"두 원문이 같은 인용구 ‘{common[0]}’를 단서로 사용합니다.", common[0])
    if a.motifs and a.titles:
        shared_marks = [x for x in ordered(b.motifs) if x in a.text]
        if shared_marks:
            return link("조건·선행", f"문서에 설명된 ‘{shared_marks[0]}’ 표식이 다른 자료의 대상을 구분합니다.", shared_marks[0])
    if a.prices and b.records:
        ids = ordered(set(a.prices) & {v for record in b.records.values()
                                       for v in record.values() if isinstance(v, str)})
        if ids:
            return link("계산", "레코드에 수치표의 키가 있습니다. " + ", ".join(ids[:4]), ids[0])
    return None


def discover(files):
    docs = [Doc(f) for f in files]
    vecs = tfidf([d.text for d in docs])
    links = []
    explicit = explicit_relations(docs)
    for i, j in itertools.combinations(range(len(docs)), 2):
        a, b = docs[i], docs[j]
        if a.archive or b.archive:
            continue
        if grounded := explicit.get(frozenset((a.id,b.id))):
            links.append(grounded)
            continue
        score = cosine(vecs[i], vecs[j])
        if ((b.records or b.cases) and DISPLAY.search(a.text)) or (b.records and a.formula):
            candidate = pair(b, a, score) or pair(a, b, score)
        else:
            candidate = pair(a, b, score) or pair(b, a, score)
        if not candidate and (codes := ordered(a.codes & b.codes)) and score >= .02:
            candidate = dict(fromId=a.id, toId=b.id, type="참조", fromQuote=a.quote(codes[0]),
                             toQuote=b.quote(codes[0]), reason=f"공통 식별자 {codes[0]}의 쓰임을 확인하세요.",
                             uncertain=True)
        if not candidate:
            common = ordered(a.tokens & b.tokens)
            if len(common) >= 2 and score >= .095:
                candidate = {"fromId": a.id, "toId": b.id,
                             "type": "조건·선행" if a.condition else "설정·결정",
                             "fromQuote": a.quote(common[0]), "toQuote": b.quote(common[0]),
                             "reason": "함께 쓰인 표현 " + " · ".join(common[:3]) + ". 같은 맥락인지 확인하세요.",
                             "uncertain": True}
        if candidate:
            links.append(candidate)
    return links


class Graph:
    """Traverse confirmed or candidate evidence without crossing a rejection."""
    def __init__(self, docs, links):
        self.docs = {d.id: d for d in docs}
        self.edges = {k: {} for k in self.docs}
        self.rejected = set()
        for r in links:
            a, b = r["fromId"], r["toId"]
            if a not in self.docs or b not in self.docs:
                continue
            if r.get("decision") == "rejected":
                self.rejected.add(frozenset([a, b]))
                continue
            self.edges[a][b] = self.edges[b][a] = r

    def allows(self, a, b):
        return frozenset([a.id, b.id]) not in self.rejected

    def path(self, sources, goal, confirmed=False):
        queue = deque([[d.id] for d in sources])
        seen = set()
        while queue:
            path = queue.popleft()
            key = path[-1]
            if key in seen:
                continue
            seen.add(key)
            if key == goal.id:
                return [self.docs[k] for k in path[:-1]]
            for nxt, r in self.edges[key].items():
                if nxt not in seen and (not confirmed or r.get("decision") == "accepted"):
                    queue.append([*path, nxt])
        return []
