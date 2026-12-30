"""Inspectable offline analysis. Results are always labelled local suggestions."""
from __future__ import annotations

import re
from decimal import localcontext
from .amounts import analyze_amount, parse_amount
from .graph import Graph
from .units import unit_rows
from .meaning import AGE, DURATION, age_rows, schedule_rows
from .reading import Doc, MOTIF, Q, ordered, words

# Generic colour vocabulary. No project IDs, entity aliases, fixture values or filenames.
PALETTE = {
    "빨강": r"붉|빨강|불그스름|빨간|빨갛|적색|레드|\bred\b|#f{2}0{4}\b|#f00\b",
    "주황": r"주황|오렌지|\borange\b|#ffa500",
    "노랑": r"노랑|노란|노랗|황색|옐로|\byellow\b|#ffff00",
    "초록": r"초록|녹색|그린|푸른 잎|\bgreen\b|#00(?:80|ff)00",
    "파랑": r"파랑|파란|파랗|청색|블루|\bblue\b|#0000ff",
    "남색": r"남색|네이비|감색|\bnavy\b|#000080",
    "보라": r"보라|자주색|퍼플|\bpurple\b|#800080",
    "분홍": r"분홍|핑크|\bpink\b|#ffc0cb",
    "갈색": r"갈색|브라운|\bbrown\b",
    "회색": r"회색|그레이|\bgr[ae]y\b|#808080",
    "흰색": r"하얀|하양|백색|흰색|화이트|\bwhite\b|#ffffff",
    "검정": r"검은|검정|흑색|블랙|\bblack\b|#000000",
}
PALETTE = {k: re.compile(v, re.I) for k, v in PALETTE.items()}
SLOTS = re.compile(r"(?:\w{1,24}\s*)?(?:안감|겉감|바탕|프레임|뚜껑|손잡이|배경|글자|봉인|외장|내장|제목|본문|테두리)")
MATERIAL = re.compile("도장|밀랍|왁스|봉인|페인트|잉크|염료|가죽|천|플라스틱|금속")
INDEFINITE = re.compile("미정|불명|확정 전|결정한다|확인 필요|정해지지|읽을 수 없|알 수 없|잘렸")
CHANGE = re.compile(r"""[‘'"]?([가-힣a-zA-Z0-9_.-]{1,40})[’'"]?\s*(?:에서|→|->|⇒|=>)\s*[‘'"]?([가-힣a-zA-Z0-9_.-]{1,40}?)[’'"]?(?=으로|로|까지|만|[.,!\s]|$)""")


def colors(s):
    return {name for name, pat in PALETTE.items() if pat.search(s)}


def split_colors(change):
    parts = re.split(r"에서|→|->|⇒|=>", change)
    for i in range(len(parts) - 1):
        left, right = colors(parts[i]), colors(parts[i + 1])
        if len(left) == len(right) == 1 and left != right:
            return next(iter(left)), next(iter(right))
    return None


def common_subject(change, d):
    common = words(change) & d.tokens
    names = {x.lstrip("여남친") for x in words(change) if len(x) > 2}
    common |= {n for n in names if len(n) >= 2 and n in d.text}
    return common


def contextual(docs, change, graph, old, new):
    # An identifying phrase must be bound to a subject. Words that merely
    # describe the edited material or occur throughout the corpus aren't IDs.
    candidates = {}
    for d in docs:
        if d.archive or not d.titles:
            continue
        terms = {term for term in common_subject(change, d)
                 if not MATERIAL.search(term) and not colors(term)
                 and sum(term in peer.text for peer in docs) <= max(1, len(docs) // 2)}
        if terms or any(q in change for q in d.titles):
            for q in d.titles:
                candidates.setdefault(q, []).append(d)
    associations = []
    for link in docs:
        if not link.motifs or not link.titles or link.archive:
            continue
        for phrase in ordered(link.titles & candidates.keys()):
            matches = [a for a in candidates[phrase] if a != link and graph.allows(a, link)]
            for origin in matches:
                for s in re.split(r"[.!?\n]", link.text):
                    if phrase not in s:
                        continue
                    for symbol in MOTIF.findall(s):
                        associations.append((origin, link, phrase, symbol))

    for d in docs:
        palette = colors(d.text)
        direct = common_subject(change, d)
        active = [x for x in associations if graph.allows(x[1], d) and x[3] in d.motifs]
        other = [x for x in associations if graph.allows(x[1], d) and d.motifs
                 and not active and any(t in x[1].text for t in d.motifs)
                 and re.search("나머지|다른|제외|유일|구분", x[1].text)]
        shared = [(a, q) for q in ordered(candidates.keys() & d.titles) for a in candidates[q]
                  if a is not d and graph.allows(a, d)]
        if d.archive:
            yield d.row("유지", "보관·전시용 기록이며 현행 변경 대상에서 제외합니다.")
        elif not palette:
            yield d.row("유지", "대상을 좁히는 근거로 쓸 수 있지만 교체할 색상 지시는 없습니다.")
        elif new in palette and old not in palette:
            yield d.row("유지", f"변경한 색상인 {new} 계열이 이미 반영됐습니다.")
        elif old not in palette:
            yield d.row("유지", "이전 색상과 일치하는 지시가 없습니다.")
        elif len(palette) > 1 or INDEFINITE.search(d.text):
            yield d.row("검토", "여러 값이 있거나 적용할 대상이 확정되지 않았습니다.",
                        question="이 장면 또는 물품이 변경 대상에 해당하나요?")
        elif d.motifs and (active or other):
            origin, link, phrase, symbol = (active or other)[0]
            path = [(origin, phrase), (link, symbol)]
            if len({x[3] for x in associations}) > 1:
                yield d.row("검토", "표식에 대한 근거가 여러 가지입니다.", path=path,
                            question="대상을 구분하는 최신 표식은 무엇인가요?")
            elif active:
                yield d.row("수정", f"‘{phrase}’와 연결된 ‘{symbol}’ 표식의 기존 색이 남아 있습니다.",
                            path=path, needle=symbol, suggestion=f"해당 표식의 {old} 계열을 {new} 계열로 교체하세요.")
            else:
                yield d.row("유지", f"‘{phrase}’에 해당하는 표식은 ‘{symbol}’입니다. 다른 표식은 그대로 둡니다.",
                            path=path)
        elif shared:
            origin, phrase = shared[0]
            yield d.row("수정", f"‘{phrase}’라는 동일한 구절을 통해 승인 대상을 확인했습니다.",
                        path=[(origin, phrase)], needle=phrase, suggestion=f"이 부분의 색상을 {new} 계열로 바꾸세요.")
        elif d.titles or d.motifs:
            yield d.row("검토", "표식 또는 구절을 승인 대상에 연결할 근거가 부족합니다.",
                        question="해당 표식이나 구절이 가리키는 대상을 확인해 주시겠어요?")
        elif len(direct) >= 2:
            slots = {s.split()[-1] for s in SLOTS.findall(d.text)}
            if slots and all(s not in change for s in slots) and not MATERIAL.search(d.text):
                yield d.row("유지", "같은 대상을 설명하지만 색을 바꿀 부분이 다릅니다.")
            else:
                yield d.row("수정", "변경 대상과 기존 색상 지시가 함께 확인됩니다.",
                            suggestion=f"해당 지시를 {new} 계열로 교체하세요.")
        else:
            yield d.row("검토", "색상은 같지만 적용 대상을 확정할 수 없습니다.",
                        question="이 색상도 승인한 범위에 들어가나요?")


def general(docs, change, graph):
    m = CHANGE.search(change)
    query = change[:m.start()] if m else change
    old, new = (m[1], m[2]) if m else ("", "")
    roots = [d for d in docs if common_subject(query, d) and not d.archive]
    for d in docs:
        path = graph.path(roots, d)
        subject = common_subject(query, d)
        handles = [(origin, name, alias) for origin in docs for name, alias in origin.aliases
                   if not origin.archive and name in query and alias in d.text and graph.allows(origin, d)]
        conflicts = any(other_name != name and alias == other_alias
                        for _, name, alias in handles for other in docs if not other.archive
                        for other_name, other_alias in other.aliases)
        if handles:
            path = [handles[0][0]]
        if d.archive:
            yield d.row("유지", "이 문서는 과거 기록으로 표시되어 있습니다.")
        elif conflicts:
            yield d.row("검토", "동일한 별칭이 서로 다른 대상에 연결됩니다.", path=path,
                        question="이 별칭이 가리키는 대상을 확인해 주시겠어요?")
        elif old and old in d.text and new not in d.text and (subject or handles) and not INDEFINITE.search(d.text):
            inferred = f"‘{handles[0][1]}’의 별칭 ‘{handles[0][2]}’을 확인했습니다. " if handles else ""
            yield d.row("수정", inferred + "기존 표현과 대상이 함께 확인됩니다.", path=path, needle=old,
                        suggestion=f"대상 구절의 ‘{old}’을 ‘{new}’으로 변경하세요.")
        elif new and new in d.text and old not in d.text and (subject or handles):
            yield d.row("유지", "요청한 표현이 이미 있습니다.", needle=new, path=path)
        elif subject or path or handles or not m or (old and old in d.text):
            reason = "근거 경로가 있지만 충돌은 확인되지 않았습니다." if path else "변경 대상이나 전후 값을 정확히 구분하기 어렵습니다."
            yield d.row("검토", reason, path=path, question="이 문서의 어느 문장을 새 결정과 맞춰야 하나요?")
        else:
            yield d.row("유지", "직접 연결된 대상이나 변경 전 표현을 찾지 못했습니다.")


def impact(files, change, links):
    docs = [Doc(f) for f in files]
    graph = Graph(docs, links)
    amount = parse_amount(change)
    palette = split_colors(change)
    # 112 digits cover the bounded decimal lookup chains without rounding.
    with localcontext(prec=112):
        if m := AGE.search(change):
            rows = list(age_rows(docs, m, graph))
        elif m := DURATION.search(change):
            rows = list(schedule_rows(docs, m, graph))
        elif (rows := unit_rows(docs, change, graph)) is not None:
            pass
        elif amount:
            rows = list(analyze_amount(docs, change, graph, amount))
        elif palette:
            rows = list(contextual(docs, change, graph, *palette))
        else:
            rows = list(general(docs, change, graph))
    # User decisions override candidate evidence, including indirect paths.
    for i, (d, r) in enumerate(zip(docs, rows)):
        if any(frozenset([ev["id"], d.id]) in graph.rejected for ev in r["evidence"]):
            rows[i] = d.row("검토", "근거로 사용한 관계가 거절되었습니다.",
                            question="다른 근거로 이 대상을 확인할 수 있나요?")
    return rows
