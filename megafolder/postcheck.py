"""Local post-processing of cited decisions. No model, data fixture or external tool."""
from decimal import Decimal, InvalidOperation, localcontext
import re
from typing import NamedTuple

from . import contracts
from .meaning import NCOUNT, count
from .units import CLOCK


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
        if strict and row["state"] == "수정" and not own and (
                any(pairs.get(frozenset((a, b)), {}).get("type") == "계산" for a, b in zip(path, path[1:]))
                or re.search(r"\d\s*[-+×÷*/]\s*\d", row["reason"])):
            issue = "수정안에 재검산할 계산 단계가 없습니다."
        # A number inside an identifier is not an operand. Commas between separate
        # facts must not be joined, and negative numbers must keep their sign.
        source = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))","",evidence)
        known = {Decimal(x) for x in re.findall(r"(?<![\dA-Za-z_.-])-?\d{1,12}(?:\.\d+)?(?![\dA-Za-z_]|\.\d)",source)}
        if own:
            known.update(p.value for _,_,p in _quantities(evidence) if p.unit)
        for c in own:
            if not recalculate(c):
                issue = "계산 결과가 산식과 일치하지 않습니다."
                break
            if Decimal(c["left"]) not in known or Decimal(c["right"]) not in known:
                issue = "계산에 사용한 수를 변경 요청과 인용에서 확인할 수 없습니다."
                break
            known.add(Decimal(c["result"]))
        if strict and not issue:
            issue = _calculation_issue(own, row)
        if issue:
            row.update(state="검토", reason=issue, question="원문에서 대상과 산식의 연결을 확인해 주세요.",
                       suggestion="", verification=issue)
        final.append(row)
    return final


NUMBER = r"(?:\d{1,3}(?:,\d{3}){1,3}|\d{1,12})(?:\.\d{1,6})?"
EQUATION = re.compile(rf"(?<![\w.,])({NUMBER}(?:\s*[-−+×÷*/]\s*{NUMBER}){{1,8}})\s*=\s*(-?{NUMBER})(?![\d.,]\d)")
TERM = re.compile(rf"([-−+×÷*/])\s*({NUMBER})")


# Free text can contain the old value, the replacement, an identifier and
# unchanged quantities. Only one identifiable replacement may drive a decision.
class Proposed(NamedTuple):
    value: Decimal
    unit: str
    binding: str


_SCALAR = re.compile(
    rf"(?<![\dA-Za-z_.-])(?P<n>-?{NUMBER})(?![\dA-Za-z_]|\.\d)"
    r"(?:[ \t]*(?P<u>시간|세|살|초|분|일|원|도|점|개|명|회|벌|장|대|권|℃|°C|kg|km|cm|mm|ml|g|L|m|%)(?![a-zA-Z]))?")
_NATIVE = re.compile(rf"(?<![가-힣A-Za-z0-9])(?P<n>(?!\d){NCOUNT})[ \t]*(?P<u>살|벌|장|개|명|회|대|권|번)")
_BINDING = re.compile(r"(?<![a-zA-Z0-9_-])([a-zA-Z][a-zA-Z0-9_-]{0,34})[ \t]*=[ \t]*$")
_TARGET = re.compile(r"""[\s'’”"」』)）\]]{0,12}(?:으로|로(?!그))""")
_SEP = re.compile(r"(?:→|⇒|->|=>|(?<=[0-9세살초분원개명시간도벌권회장점%])에서)")
_UNITS = {"세":"살", "번":"회", "°C":"℃"}
_BAD = object()


def _quantities(text):
    """Return non-overlapping values, preserving times, signs and assignment keys."""
    values = []
    for m in CLOCK.finditer(text):
        minutes = int(m[1])*60 + int(m[2] or m[3])
        values.append((m.start(),m.end(),Proposed(Decimal(minutes),"시각","")))
    for pattern in (_SCALAR, _NATIVE):
        for m in pattern.finditer(text):
            n = m["n"]
            value = Decimal(n.replace(",","")) if pattern is _SCALAR else Decimal(count(n))
            binding = _BINDING.search(text[max(0,m.start()-46):m.start()])
            unit = m["u"] or ""
            values.append((m.start(), m.end(), Proposed(value, _UNITS.get(unit,unit),
                                                         binding[1] if binding else "")))
    for m in re.finditer(r"동갑|같은\s*나이",text):
        values.append((m.start(),m.end(),Proposed(Decimal(0),"살","")))
    end=0
    for a,b,point in sorted(values,key=lambda it:(it[0],-it[1])):
        if a>=end:
            yield a,b,point
            end=b


def _result(text):
    """A single clear replacement, no quantity, or an ambiguous numerical edit."""
    if not text:
        return None
    if len(text)>4096:
        return _BAD
    parts=_SEP.split(text)
    if len(parts)>2:
        return _BAD
    rhs=parts[-1].strip()
    values=list(_quantities(rhs))
    if not values:
        return None
    marked={p for _,b,p in values if _TARGET.match(rhs,b)}
    if len(marked)==1:
        return next(iter(marked))
    if len(marked)>1:
        return _BAD
    if len(parts)==2:
        # The two sides may both contain the same fixed reference quantity.
        before={p for _,_,p in _quantities(parts[0])}
        diff={p for _,_,p in values if p not in before}
        if len(diff)==1:
            return next(iter(diff))
        a,b,val=values[0]
        short=not rhs[:a].strip(" \t\n\"'‘“「『([")
        if (short or val.binding) and re.match(r"""[’”"'」』]?\s*(?:[.,(（\n]|$)""",rhs[b:]):
            return val
    distinct={p for _,_,p in values}
    if len(distinct)==1:
        return next(iter(distinct))
    return _BAD


def _different(actual,reference):
    if actual is _BAD or reference is _BAD:
        return True
    if reference is None:
        return False
    if actual is None:
        return True
    return (actual.value!=reference.value or
            bool(actual.unit and reference.unit and actual.unit!=reference.unit) or
            bool(actual.binding and reference.binding and actual.binding!=reference.binding))


def _calculation_issue(steps,row):
    if not steps or row["state"]!="수정":
        return ""
    target=_result(row.get("suggestion",""))
    if not isinstance(target,Proposed):
        return "검산한 값과 대조할 수정 대상 수치를 하나로 정할 수 없습니다."
    final=Decimal(steps[-1]["result"])
    if final!=target.value:
        return "계산 마지막 단계의 결과와 수정 제안의 값이 다릅니다."
    return ""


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
    return _different(_result(row.get("suggestion","")), _result(local.get("suggestion","")))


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
