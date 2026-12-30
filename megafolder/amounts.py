"""Bounded amount propagation for explicit lookup → multiplication → comparison chains."""
from __future__ import annotations

import operator
import re
from decimal import Decimal
from math import prod

from .graph import DISPLAY, RULE
from .reading import CODE, Q, fmt, number, words

AMOUNT = re.compile(
    r"(?<![\d.])(-?\d[\d,]{0,13}(?:\.\d{1,6})?)\s*(%|[가-힣A-Za-z]{1,6}?)?\s*"
    r"(?:에서|부터|→|->|⇒|=>|에서부터)\s*(-?\d[\d,]{0,13}(?:\.\d{1,6})?)\s*((?!으로|로|까지|만)(?:%|[가-힣A-Za-z]{1,6}?))?"
    r"(?=으로|로|까지|로서|로만|만|[.!\s]|$)")
OP = {">=": operator.ge, "<=": operator.le, ">": operator.gt, "<": operator.lt}
NEGATIVE = re.compile("재도전|실패|불합격|미통과|미달|미완료|보류|불가|탈락")
POSITIVE = re.compile("성공|합격|달성|통과|완료|승인|가능")
OPPOSITE = {"미달": "달성", "불합격": "합격", "미완료": "완료", "실패": "성공", "불가": "가능"}


def closest(query, doc):
    """Specific subject words come before generic units or packaging text."""
    tokens = words(query)
    return len(tokens & doc.tokens) + sum(2 for t in Q.findall(query) if t in doc.text)


def parse_amount(change):
    for m in AMOUNT.finditer(change):
        old, new = number(m[1]), number(m[3])
        if old is not None and new is not None and old != new and (not m[2] or not m[4] or m[2] == m[4]):
            return old, new, (m[2] or m[4] or ""), change[:m.start()]
    return None


def lookup(docs, query, keys, graph, tables):
    def identifiers_in(text):
        if not text:
            return []
        matched = keys.intersection(CODE.findall(text))
        for term in re.findall(r"[\w.-]{2,60}", text):
            if not CODE.fullmatch(term) and term in keys:
                matched.add(term)
        return list(matched)

    direct = identifiers_in(query)
    if len(direct) == 1:
        return direct[0], None
    clues = []
    for d in docs:
        if d.data or d.csv or d.formula or d.archive:
            continue
        for sentence in re.split(r"[.!?\n]", d.text):
            identifiers = identifiers_in(sentence)
            if len(identifiers) != 1:
                continue
            common = words(query) & words(sentence)
            overlap = sum(len(t) for t in common) + sum(6 for s in Q.findall(query) if s in sentence)
            if overlap < 3 or not any(graph.allows(d, t) and identifiers[0] in t.prices for t in tables):
                continue
            clues.append((overlap, identifiers[0], d))
    if not clues:
        return "", None
    clues.sort(key=lambda a: -a[0])
    if len({key for score, key, _ in clues if score == clues[0][0]}) != 1:
        return "", None
    return clues[0][1:]


def calculate(docs, graph, key, anchor, prices, old, new):
    """Recognize only exact arithmetic grammar. No eval, imports, or execution of data."""
    cases, rules = {}, [d for d in docs if d.threshold]
    for formula in (d for d in docs if d.formula):
        value_key = formula.formula[4]
        factors = re.findall(r"\.(\w+)", formula.formula[5])
        if not 1 <= len(factors) <= 5:
            continue
        for preset in (d for d in docs if d.records):
            if not graph.allows(preset, formula) or (anchor and not graph.allows(anchor, preset)):
                continue
            for ident, row in preset.records.items():
                currency = row.get(value_key)
                if not ident or not isinstance(currency, str):
                    continue
                matching = [t for t in prices if currency in t.prices]
                if len(matching) != 1:
                    continue
                table = matching[0]
                if not graph.allows(table, formula) or not graph.allows(table, preset):
                    continue
                factors_values = [number(row.get(field)) for field in factors]
                if any(v is None for v in factors_values):
                    continue
                previous = table.prices[currency]
                if currency == key and previous not in (old, new):
                    continue
                if ident in cases:
                    cases[ident] = None
                    continue
                after = new if currency == key else previous
                before = old if currency == key else previous
                quantities = [after, *factors_values]
                path = [(anchor, key), (table, currency), (preset, ident), (formula, "return")]
                cases[ident] = dict(target=currency == key, old=before * prod(factors_values),
                                    new=prod(quantities), path=path, key=currency,
                                    expr=" × ".join(fmt(x) for x in quantities))
    return cases, rules


def detail(ident, start, info):
    return (f"{ident} · {info['key']}  {fmt(start)} + {info['expr']} = {fmt(start + info['new'])}")


def unresolved(d, path=(), message="식별자와 계산 근거가 하나로 좁혀지지 않습니다."):
    return d.row("검토", message, question="대상 코드와 적용할 설정 또는 계산식을 확인할 수 있나요?", path=path)


def inspect_csv(d, scenarios, graph):
    path, proposals, reasons = [], [], []
    unresolved_rows = []
    for ident, start, current, _ in d.cases:
        item = scenarios.get(ident)
        if not item or not all(graph.allows(ref, d) for ref, _ in item["path"] if ref):
            unresolved_rows.append(ident[:40])
            continue
        target = start + item["new"]
        if item["target"]:
            path.extend(item["path"])
            reasons.append(detail(ident, start, item))
            if target != current:
                proposals.append(f"{ident} 기대값 {fmt(current)} → {fmt(target)}")
    if proposals:
        return d.row("수정", " / ".join(reasons[:4]) + ". 현재 기대값과 다릅니다.",
                     needle=proposals[0].split()[0], suggestion=" · ".join(proposals[:5]), path=path,
                     question="나머지 행의 조건도 확인하세요." if unresolved_rows else "")
    if unresolved_rows:
        return unresolved(d, path)
    return d.row("유지", "기대 합계가 이미 맞거나 대상 코드의 행이 없습니다.", path=path)


def inspect_display(d, scenarios, rules, graph, docs):
    mentioned = [i for i in scenarios if i in d.codes or
                 (len(i) > 1 and not CODE.fullmatch(i) and i in d.text)]
    if len(mentioned) != 1 or not scenarios[mentioned[0]]:
        return unresolved(d)
    ident = mentioned[0]
    item = scenarios[ident]
    path = list(item["path"])
    values = re.search(r"(?<![\d.])(-?\d[\d,]{0,14}(?:\.\d{1,6})?)[ \t]{0,8}[가-힣%]{0,7}[ \t]{0,8}(?:시작|출발|부터)", d.text)
    start = number(values[1]) if values else None
    if start is None:
        starts = [(s, f) for f in docs for k, s, _, _ in f.cases if k == ident]
        if len(starts) == 1:
            start = starts[0][0]
            path.append((starts[0][1], ident))
    if (start is None or len(rules) != 1 or not graph.allows(rules[0], d) or
            not all(graph.allows(ref, d) for ref, _ in path if ref)):
        return unresolved(d, path)
    rule = rules[0]
    op, cutoff = rule.threshold[2], number(rule.threshold[3])
    total = start + item["new"]
    passed = OP[op](total, cutoff)
    path.append((rule, "return"))
    reason = detail(ident, start, item) + f". 기준 {op} {fmt(cutoff)} " + ("충족" if passed else "미충족") + "."
    labels = Q.findall(d.text)
    label = next((q for q in labels if NEGATIVE.search(q) or POSITIVE.search(q)), "")
    if not label:
        return d.row("검토", reason, path=path, question="현재 표시되는 결과 문구는 무엇인가요?")
    negative = NEGATIVE.search(label)
    if not item["target"] or passed == (not negative):
        return d.row("유지", reason + " 현재 표시는 바뀌지 않습니다.", needle=label, path=path)
    new_label = OPPOSITE.get(negative[0], "통과") if negative else "미통과"
    return d.row("수정", reason + " 기존 표시가 조건과 충돌합니다.", needle=label,
                 suggestion=f"‘{label}’ → ‘{new_label}’", path=path)


def analyze_amount(docs, change, graph, parsed):
    old, new, unit, query = parsed
    tables = [d for d in docs if d.prices and not d.archive]
    keys = set().union(*(d.prices for d in tables))
    key, anchor = lookup(docs, query, keys, graph, tables)
    path = [(anchor, key)] if anchor else []
    scenarios, rules = calculate(docs, graph, key, anchor, tables, old, new) if key else ({}, [])
    before, after = fmt(old) + unit, fmt(new) + unit
    suffix = r"\s*" + re.escape(unit) if unit else r"(?![\d.])"
    former = re.compile(r"(?<![\d.])" + re.escape(fmt(old)) + suffix)
    latter = re.compile(r"(?<![\d.])" + re.escape(fmt(new)) + suffix)
    for d in docs:
        if d.archive:
            yield d.row("유지", "보존용 기록으로 표시된 버전입니다.")
        elif d.prices:
            if not key or (anchor and not graph.allows(anchor, d)):
                yield unresolved(d)
            elif key not in d.prices:
                yield d.row("유지", "이 표에는 식별된 대상 키가 없습니다.", path=path)
            elif d.prices[key] == new:
                yield d.row("유지", f"{key}에 변경 값 {after}이 이미 반영됐습니다.", needle=key, path=path)
            elif d.prices[key] == old:
                yield d.row("수정", f"대상 식별자 {key}의 현재 값은 {before}입니다. 다른 키는 그대로 둡니다.",
                            needle=key, path=path, suggestion=f"{key}  {before} → {after}")
            else:
                yield unresolved(d, path, "표의 현재 값과 변경 요청의 기존 값이 일치하지 않습니다.")
        elif d.cases:
            yield inspect_csv(d, scenarios, graph)
        elif d.records:
            yield d.row("유지", "레코드는 입력 조건을 제공합니다. 참조하는 표의 값만 달라집니다.",
                        needle=key, path=path)
        elif d.formula or d.threshold:
            yield d.row("유지", "기본값이 달라져도 이 계산식 또는 비교 조건은 유지합니다.", needle="return")
        elif RULE.search(d.text) and DISPLAY.search(d.text) and d.codes:
            yield inspect_display(d, scenarios, rules, graph, docs)
        elif d is anchor and not former.search(d.text):
            yield d.row("유지", f"대상 코드 {key}의 출처입니다. 변경 전 값과 같은 단위를 쓰지 않습니다.", needle=key)
        else:
            hits = [s for s in re.split(r"(?<=[.!?])\s+|\n", d.text)
                    if (former.search(s) or latter.search(s)) and
                    ((key and key in CODE.findall(s)) or any(t in s for t in Q.findall(query))
                     or sum(len(t) for t in words(query) & words(s)) >= 4)]
            if hits and any(former.search(s) for s in hits):
                yield d.row("수정", "같은 대상과 기존 수치가 한 문장에 함께 나옵니다.",
                            needle=next(s for s in hits if former.search(s))[:90],
                            suggestion=f"해당 대상의 {before}만 {after}으로 변경하세요.")
            elif hits:
                yield d.row("유지", f"대상 설명에 {after}이 이미 반영됐습니다.", needle=after)
            elif former.search(d.text) or (re.search(r"assert|expected|검증", d.text, re.I)
                                           and re.search(r"(?<!\d)" + re.escape(fmt(old)) + r"(?!\d)", d.text)):
                yield d.row("검토", "이전 수치가 보이지만 대상과 일치하는지 확인할 근거가 부족합니다.",
                            needle=fmt(old), question="이 값도 승인한 변경과 같은 대상에 적용되나요?")
            elif closest(query, d) and not d.codes:
                yield d.row("검토", "대상과 관련된 표현은 있지만 해당 값은 찾지 못했습니다.",
                            question="이 자료에도 변경된 수치가 필요할까요?")
            else:
                yield d.row("유지", "변경 대상 수치나 이 값에 의존하는 명시적 식을 찾지 못했습니다.")
