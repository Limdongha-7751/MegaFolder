"""Offline, text-only evidence retrieval. Does not load scripts, embeddings or network models."""
from __future__ import annotations

import csv
import itertools
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from .safety import Problem, strict_json

TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_-]*|[가-힣]{2,}|\d+(?:\.\d+)?")
ENDING = re.compile(r"(?:에게만|한테만|(?:에서|으로|에게|에서의|으로의|까지|부터|보다|이다|한다|하면|되는|하는|에는|에는|해도|의|이|가|을|를|로|은|는|에|와|과|만|도|씩|당))$")
Q = re.compile(r"""[‘“'「〈《"]([^‘’“”'「」〈〉《》"\r\n]{2,50})[’”'」〉》"]""")
CODE = re.compile(r"(?<![A-Za-z0-9#])(?:[A-Za-z]{1,20}[-_]?\d{1,12}[A-Za-z0-9_-]{0,20}|\d{1,12}[A-Za-z]{1,20})(?![A-Za-z0-9])")
MOTIF = re.compile(r"(?<![가-힣A-Za-z0-9_-])([가-힣A-Za-z0-9_-]{1,40})\s{0,10}(?:문양|무늬|패턴|로고|표식|마크|상징|아이콘)")
ALIAS = re.compile(r"""(?<![가-힣A-Za-z0-9_-])([가-힣A-Za-z0-9_-]{2,40}?)(?:의|은|는)?[, ]{0,4}(?:별명|별칭|코드|호출명|예명|가명|약칭|식별자|닉네임)(?:은|는|이|가|로|:|=|\s)\s*[‘“'"]?([가-힣A-Za-z0-9_-]{1,40})""")
COND = re.compile(r"(?:경우|조건|필수|일 때|해야|선행|이상|이하|승인 후|직후|마치면|끝나면|>=|<=|\bif\b)", re.I)
ARCHIVE = re.compile(r"보관 기록|전시 기록|과거 (?:기록|버전)|미공개 초안|사용 중단|폐기본|보존용|이전 버전|아카이브|구버전")
STOP = set("기본 한도 성공 점수 결과 시작 현재 사용 모든 다른 이미 종료 기록 변경 그대로 대상 해당 이번 설정 기준 조건 관리 프로젝트 파일 수정 확인 기대 적용 승인 하나 사람 이후 내용 변경한 빌드 가상".split())
STOP.update(("def", "assert", "return", "import", "from", "true", "false", "none", "null"))
# Only a small declarative grammar is recognized. Even valid Python here is never executed.
FORMULA = re.compile(
    r"\breturn\s+(\w+)\s*\+\s*(\w+)\s*\[\s*(\w+)\.(\w+)\s*\]\s*((?:\*\s*\3\.\w+\s*)+)(?:$|#)", re.M)
THRESHOLD = re.compile(r"\breturn\s+(\w+)\s*(>=|<=|>|<)\s*(-?\d{1,10}(?:\.\d{1,6})?)\s*(?:$|#)", re.M)
NUMBER = re.compile(r"^-?\d{1,12}(?:\.\d{1,6})?$")


def number(value):
    if type(value) not in (str, int, float, Decimal):
        return None
    s = str(value).strip()
    if "," in s:
        if not re.fullmatch(r"-?\d{1,3}(?:,\d{3}){1,3}(?:\.\d{1,6})?", s):
            return None
        s = s.replace(",", "")
    if NUMBER.fullmatch(s):
        try:
            return Decimal(s)
        except InvalidOperation:
            pass
    return None


def fmt(value):
    s = format(value, "f") if isinstance(value, Decimal) else str(value)
    s = s.rstrip("0").rstrip(".") if "." in s else s
    return "0" if s == "-0" else s


def words(text):
    out = set()
    for s in TOKEN.findall(text):
        if len(s) > 64 or s.isdigit():
            continue
        s = s.casefold()
        if len(s) >= 3:
            s = ENDING.sub("", s)
        if s not in STOP and len(s) >= 2:
            out.add(s)
    return out


def features(text):
    """Sublinear TF of character n-grams and words, independent of file extensions."""
    text = unicodedata.normalize("NFKC", text[:24000]).casefold()
    count = Counter()
    for word in TOKEN.findall(text):
        if word.isdigit() or len(word) > 64 or word in STOP:
            continue
        count["w:" + word] += 2
        for width in (2, 3):
            for i in range(len(word) - width + 1):
                count[word[i:i+width]] += 1
    return count


def tfidf(values):
    vectors = [features(v) for v in values]
    df = Counter(k for vec in vectors for k in vec)
    for vec in vectors:
        for k in vec:
            vec[k] = (1 + math.log(vec[k])) * (1 + math.log((len(vectors)+1)/(df[k]+1)))
        norm = math.sqrt(sum(x*x for x in vec.values())) or 1
        for k in vec:
            vec[k] /= norm
    return vectors


def cosine(a, b):
    if len(b) < len(a):
        a, b = b, a
    return sum(v * b.get(k, 0) for k, v in a.items())


def classify(files, projects):
    """Nearest TF-IDF centroid, calculated on this device. No document leaves the process."""
    if not projects or not files:
        return []
    vecs = tfidf([f["text"] for f in files] + [p["profile"] for p in projects])
    rows = []
    for f, v in zip(files, vecs):
        ranking = sorted(((cosine(v, pv), p) for pv, p in zip(vecs[len(files):], projects)),
                         key=lambda x: -x[0])
        score, best = ranking[0]
        if score < .055 or (len(ranking) > 1 and score - ranking[1][0] < .018):
            continue
        common = sorted(words(best["profile"]) & words(f["text"]), key=lambda t: (-len(t), t))
        reason = "겹치는 표현 " + " · ".join(common[:4]) if common else "글자 조합의 유사도가 가장 높습니다."
        rows.append(dict(id=f["id"], versionId=f["versionId"], targetId=best["id"],
                         quote=excerpt(f["text"], common[0] if common else ""), reason=reason))
    return rows


def excerpt(text, term=""):
    """Exact, contiguous evidence. Never normalize the citation itself."""
    t = text.strip()
    if len(t) <= 160:
        return t
    pos = max(0, t.lower().find(str(term).lower())) if term else 0
    start = max(0, pos - 60)
    end = min(len(t), start + 190)
    return t[start:end].strip() or t[:160]


def read_csv(text):
    first = text.split("\n", 1)[0]
    if "," not in first or "\n" not in text or len(first) > 500:
        return []
    try:
        rows = list(itertools.islice(csv.reader(text.splitlines(), strict=True), 301))
        if len(rows) <= 300 and len(rows) > 1 and 2 <= len(rows[0]) <= 30 and all(len(r) == len(rows[0]) for r in rows):
            return rows
    except (csv.Error, ValueError):
        pass
    return []


@dataclass
class Doc:
    file: dict
    id: str = field(init=False)
    text: str = field(init=False)

    def __post_init__(self):
        self.id, self.text = self.file["id"], self.file["text"]
        s = self.text.strip().lstrip("\ufeff")
        self.tokens = words(s)
        self.codes = set(CODE.findall(s))
        self.aliases = [(name, re.sub(r"(?<=..)(?:입니다|이다|이야|다|으로|로)$", "", alias))
                        for name, alias in ALIAS.findall(s)
                        if alias not in {"한", "하나", "개", "여러", "미정", "다음", "다른"}]
        self.csv = read_csv(s)
        self.data = {}
        if s.startswith("{"):
            try:
                x = strict_json(s)
                if isinstance(x, dict) and len(x) <= 1000:
                    self.data = x
            except Problem:
                pass
        self.titles = set(Q.findall(s)) if not self.data else set()
        self.motifs = set(MOTIF.findall(s))
        self.archive = bool(ARCHIVE.search(s))
        self.condition = bool(COND.search(s))
        self.formula = FORMULA.search(s)
        self.threshold = THRESHOLD.search(s)
        self.prices = {k: number(v) for k, v in self.data.items()
                       if len(k) <= 60 and number(v) is not None}
        self.records = {k: v for k, v in self.data.items() if isinstance(v, dict) and len(k) <= 60}
        self.cases = []
        if self.csv:
            header = [x.lower().strip() for x in self.csv[0]]
            starts = [i for i, h in enumerate(header) if re.search(r"start|initial|기초|초기|시작", h)]
            totals = [i for i, h in enumerate(header) if re.search(r"expect|total|sum|예상|기대|합계", h)]
            if starts and totals:
                for r in self.csv[1:]:
                    first, last = number(r[starts[0]]), number(r[totals[0]])
                    if first is not None and last is not None:
                        self.cases.append((r[0], first, last, ",".join(r)))
        self.fields = {}
        if not self.csv and not self.data:
            for m in re.finditer(r"(?m)^[-* ]{0,12}([가-힣A-Za-z0-9_][가-힣A-Za-z0-9_ -]{1,47})[ \t]{0,16}[:=][ \t]{0,16}([^\n]{1,80})$", s):
                self.fields[m[1].strip()] = m[2].strip()
        elif self.data:
            self.fields = {k: str(v) for k, v in self.data.items()
                           if isinstance(v, (str, float, int)) and len(str(v)) <= 80 and len(k) <= 48}

    def quote(self, term=""):
        return excerpt(self.text, term)

    def evidence(self, term=""):
        return {"id": self.id, "versionId": self.file["versionId"], "quote": self.quote(term)}

    def row(self, state, reason, *, needle="", suggestion="", question="", path=()):
        cited = {}
        for ref in path:
            d, term = ref if isinstance(ref, tuple) else (ref, "")
            if d is not None and d.id != self.id:
                cited[d.id] = d.evidence(term)
        return {**self.evidence(needle), "state": state, "reason": reason,
                "suggestion": suggestion, "question": question, "evidence": list(cited.values())}


def ordered(values):
    return sorted(values, key=lambda a: (-len(a), a))
