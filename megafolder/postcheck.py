"""Local post-processing of cited decisions. No model, data fixture or external tool."""
from decimal import Decimal, InvalidOperation, localcontext
import re

from . import contracts


def recalculate(calc):
    """Allow decimal operands only. Never execute a formula supplied by a model."""
    values = [calc[k] for k in ("left", "right", "result")]
    if any(not re.fullmatch(r"-?\d{1,12}(?:\.\d{1,8})?", v) for v in values):
        return False
    a, b, c = map(Decimal, values)
    try:
        with localcontext(prec=64):
            return {"+": a+b == c, "-": a-b == c, "*": a*b == c,
                    "/": b != 0 and c*b == a}.get(calc["operator"], False)
    except InvalidOperation:
        return False


def review_paths(rows, links, calculations=(), change="", strict=False):
    """Verify explicit edges, numeric inputs and arithmetic. Downgrade uncertainty, retain original."""
    pairs = {frozenset((r["fromId"], r["toId"])): r for r in links}
    final = []
    for original in rows:
        row = dict(original)
        path = [e["id"] for e in row["evidence"]] + [row["id"]]
        evidence = change + "\n" + row["quote"] + "\n" + "\n".join(e["quote"] for e in row["evidence"])
        issue = ""
        if any(frozenset((a, b)) not in pairs for a, b in zip(path, path[1:])):
            issue = "인용 사이의 직접 연결을 확인하지 못했습니다."
        elif row["state"] == "수정" and any(pairs[frozenset((a, b))]["uncertain"]
                                       for a, b in zip(path, path[1:])):
            issue = "불확실한 관계를 거치는 수정안입니다."
        own = [c for c in calculations if c["id"] == row["id"]]
        if strict and row["state"] == "수정" and row["evidence"] and not own and (
                any(pairs.get(frozenset((a, b)), {}).get("type") == "계산" for a, b in zip(path, path[1:]))
                or re.search(r"\d\s*[-+×÷*/]\s*\d", row["reason"])):
            issue = "수정안에 재검산할 계산 단계가 없습니다."
        # A number inside an identifier is not an operand. Commas between separate
        # facts must not be joined, and negative numbers must keep their sign.
        source = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))","",evidence)
        known = {Decimal(x) for x in re.findall(r"(?<![\dA-Za-z_.-])-?\d{1,12}(?:\.\d+)?(?![\dA-Za-z_]|\.\d)",source)}
        for c in own:
            if not recalculate(c):
                issue = "계산 결과가 산식과 일치하지 않습니다."
                break
            if Decimal(c["left"]) not in known or Decimal(c["right"]) not in known:
                issue = "계산에 사용한 수를 변경 요청과 인용에서 확인할 수 없습니다."
                break
            known.add(Decimal(c["result"]))
        if issue:
            row.update(state="검토", reason=issue, question="원문에서 대상과 산식의 연결을 확인해 주세요.",
                       suggestion="", verification=issue)
        final.append(row)
    return final


NUMBER = r"(?:\d{1,3}(?:,\d{3}){1,3}|\d{1,12})(?:\.\d{1,6})?"
EQUATION = re.compile(rf"(?<![\w.,])({NUMBER}(?:\s*[-−+×÷*/]\s*{NUMBER}){{1,8}})\s*=\s*(-?{NUMBER})(?![\d.,]\d)")
TERM = re.compile(rf"([-−+×÷*/])\s*({NUMBER})")


def valid_math(text):
    """Return False for contradictory, unparenthesized decimal equations that we can parse."""
    for equation, result in EQUATION.findall(text):
        with localcontext(prec=140):
            current = Decimal(re.match(NUMBER, equation)[0].replace(",", ""))
            acc = Decimal(0)
            for op, literal in TERM.findall(equation):
                value = Decimal(literal.replace(",", ""))
                if op in "×*":
                    current *= value
                elif op in "÷/":
                    if not value:
                        return False
                    current /= value
                else:
                    acc += current
                    current = value if op=="+" else -value
            if current+acc != Decimal(result.replace(",", "")):
                return False
    return True


def conflicts(row, local):
    if not local:
        return False
    if local["state"] != row["state"]:
        return ("수정" in (local["state"],row["state"]) and
                (local["state"]!="검토" or not row["evidence"]))
    if row["state"]!="수정":
        return False
    # Compare resulting values, not leading identifiers or old values.
    def proposed(text):
        found = re.findall(r"(?<![a-zA-Z])"+NUMBER, text)
        return Decimal(found[-1].replace(",","")) if found else None
    a,b = proposed(row["suggestion"]),proposed(local["suggestion"])
    return a is not None and b is not None and a!=b


def inspect_impact(items, links, local, change):
    allowed=[r for r in links if r.get("decision")!="rejected"]
    local={r["id"]:r for r in local}
    checked=review_paths(items,allowed,change=change)
    for r in checked:
        issue=r.get("verification","")
        if not valid_math(r["reason"]) or not valid_math(r["suggestion"]):
            issue="인용에 연결된 계산식을 재검산하니 값이 다릅니다."
        elif conflicts(r,local.get(r["id"])):
            issue="로컬 근거와 모델의 수정 판단 또는 계산값이 다릅니다."
        if issue:
            r.update(state="검토",reason=issue,question="변경 대상과 산식을 대조해 어느 쪽을 적용할지 확인해 주세요.",
                     suggestion="",verification=issue)
    return checked


def needs_second(kind, raw, checked, links, local=()):
    if kind=="classify":
        return any(not r["targetId"] for r in raw)
    if kind=="discovery":
        return any(r["uncertain"] or r["type"]=="충돌" for r in raw)
    uncertain={frozenset((r["fromId"],r["toId"])) for r in links
               if r.get("uncertain") or r.get("type")=="충돌" or r.get("decision")=="rejected"}
    local={r["id"]:r for r in local}
    for a,b in zip(raw,checked):
        path=[e["id"] for e in a["evidence"]]+[a["id"]]
        if b["state"]=="검토" or conflicts(a,local.get(a["id"])):
            return True
        if len(path)>1 and any(frozenset((x,y)) in uncertain for x,y in zip(path,path[1:])):
            return True
        if a["state"]=="수정" and (len(a["quote"].strip())<3 or not a["reason"].strip()):
            return True
    return False


def consolidate(raw, checked, secondary=None, other_checked=None):
    """Keep each opinion. A structural or numerical issue always wins over agreement."""
    if secondary is None:
        return checked
    primary={r["id"]:r for r in checked}
    other={r["id"]:r for r in other_checked}
    final=contracts.compare("impact",raw,secondary)
    for r in final:
        issues=[s.get("verification") for s in (primary[r["id"]],other[r["id"]]) if s.get("verification")]
        if issues:
            r.update(state="검토",suggestion="",question="양쪽 원문과 계산을 확인한 후 결정하세요.",
                     reason=" ".join(dict.fromkeys(issues)),verification=issues[0])
    return final
