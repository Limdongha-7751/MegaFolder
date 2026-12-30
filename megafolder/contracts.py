"""Create immutable request scopes and verify both evidence endpoints before accepting output."""
from __future__ import annotations
from functools import lru_cache

from .safety import BASE, MAX_INPUT, Problem, digest, dumps, require, risk, strict_json, uid

PROMPTS = BASE / "prompts"
PHASES = ("discovery", "impact", "classify")
TYPES = ("동일 인물·별칭", "설정·결정", "참조", "계산", "조건·선행", "충돌")
STATES = ("수정", "검토", "유지")
KEY = {"discovery": "relations", "impact": "rows", "classify": "recommendations"}


def schema(kind):
    require(kind in PHASES)
    return strict_json((PROMPTS / (kind + ".schema.json")).read_bytes())


@lru_cache(maxsize=128)
def _file_digest(path, mtime_ns, size):
    return digest(path.read_text("utf-8"))


def policy_digest():
    code = BASE / "megafolder"
    sources = [code / (m + ".py") for m in
               ("amounts", "contracts", "meaning", "units", "scoped", "reserve", "settlement",
                "postcheck", "trials", "engine", "graph", "reading", "safety", "cli", "bridge", "workspace")]
    sources += sorted(f for f in PROMPTS.iterdir() if f.suffix in (".txt", ".json"))
    return digest(dumps([(f.name, _file_digest(f, s.st_mtime_ns, s.st_size))
                         for f in sources for s in (f.stat(),)]))


def versions(files):
    return [{"id": f["id"], "versionId": f["versionId"]} for f in files]


def make_request(kind, pid, files, *, change="", links=None, choices=None, live=True):
    require(kind in PHASES and files, code="scope_required")
    allowed = {f["id"]: f for f in files}
    require(len(allowed) == len(files), code="scope_required")
    for f in files:
        require(f["projectId"] == pid and f.get("current", True) and not f.get("discarded")
                and not f.get("blocked") and (not live or f.get("allowAI") is True),
                code="scope_required")
        require(not risk(f["name"] + "\n" + f["text"]), code="blocked_content")
    block = {"requestId": uid(), "projectId": pid, "versions": versions(files),
             "files": [{k: f[k] for k in ("id", "versionId", "name", "text")} for f in files]}
    if kind == "impact":
        require(bool(change) and not risk(change), code="blocked_content")
        block["change"] = change
        block["relations"] = []
        for r in links or []:
            if (r["fromId"] in allowed and r["toId"] in allowed and
                    r.get("decision") != "rejected"):
                # Do not send free-form comments, or data referring to excluded files.
                for field in ("from", "to"):
                    quote = r[field + "Quote"]
                    fail_if(not quote.strip() or quote not in allowed[r[field + "Id"]]["text"],
                            "현재 원문과 다른 연결이 있습니다.")
                block["relations"].append({k: r[k] for k in
                    ("fromId", "toId", "type", "fromQuote", "toQuote", "uncertain")})
    if kind == "classify":
        block["candidates"] = [{"id": c["id"], "name": c["name"]} for c in choices or []
                               if c["id"] != pid and not risk(c["name"])]
        require(block["candidates"], "분류 후보를 하나 이상 선택하세요.", "scope_required")
    return block


def prompt(kind, block):
    require(kind in PHASES)
    value = "\n".join((PROMPTS / (k + ".txt")).read_text("utf-8") for k in ("policy", kind))
    value += "\n--- DATA JSON ---\n" + dumps(block)
    require(len(value.encode("utf8")) <= MAX_INPUT, code="size_limit")
    return value


def fail_if(no, detail):
    if no:
        raise Problem("evidence_validation_failed", detail)


def shape(obj, spec):
    kind = spec["type"]
    if kind == "object":
        fail_if(type(obj) is not dict or set(obj) != set(spec["required"]), "응답 필드 누락 또는 허용되지 않은 필드입니다.")
        for key, sub in spec["properties"].items():
            shape(obj[key], sub)
    elif kind == "array":
        fail_if(type(obj) is not list or len(obj) > 5000, "응답 배열 형식 또는 길이가 잘못되었습니다.")
        for row in obj:
            shape(row, spec["items"])
    elif kind == "boolean":
        fail_if(type(obj) is not bool, "확실성은 참 또는 거짓이어야 합니다.")
    elif kind == "string":
        fail_if(type(obj) is not str or len(obj) > 1200 or "\0" in obj
                or ("enum" in spec and obj not in spec["enum"]), "허용되지 않은 문자열 또는 판정입니다.")
    else:
        fail_if(True, "지원하지 않는 응답 형식입니다.")


def verify(kind, request, raw, current=None):
    data = strict_json(raw) if isinstance(raw, (str, bytes)) else raw
    shape(data, schema(kind))
    fail_if(data["requestId"] != request["requestId"] or data["projectId"] != request["projectId"],
            "다른 요청 또는 다른 프로젝트입니다.")
    docs = {d["id"]: d for d in request["files"]}
    if current is not None:
        fail_if(len(current) != len(docs) or {d["id"] for d in current} != docs.keys()
                or any(d["projectId"] != request["projectId"] or d.get("blocked") or d.get("discarded")
                       or not d.get("current", True)
                       or any(d.get(k) != docs[d["id"]][k] for k in ("versionId", "text", "name"))
                       for d in current), "저장 이후 파일 버전 또는 접근 범위가 바뀌었습니다.")
    fail_if(len(data["versions"]) != len(docs) or
            sorted((v["id"], v["versionId"]) for v in data["versions"]) !=
            sorted((v["id"], v["versionId"]) for v in request["versions"]), "버전 목록 누락·중복 또는 구버전입니다.")

    def cite(fid, text, vid=None):
        fail_if(fid not in docs, "없는 파일이거나 전송 범위 밖의 파일입니다.")
        doc = docs[fid]
        fail_if(vid is not None and vid != doc["versionId"], "과거 버전 인용입니다.")
        fail_if(not text.strip() or len(text) > 240 or text not in doc["text"]
                or len(text.strip()) < min(2, len(doc["text"].strip())), "해당 버전의 원문과 일치하지 않는 인용입니다.")

    seen = set()
    for row in data[KEY[kind]]:
        fail_if(not row["reason"].strip(), "판단 이유가 필요합니다.")
        fail_if(any(risk(row.get(k, "")) for k in ("reason", "suggestion", "question")),
                "민감정보나 명령이 포함된 응답입니다.")
        if kind == "discovery":
            a, b = row["fromId"], row["toId"]
            key = tuple(sorted((a, b)))
            fail_if(a == b or key in seen, "자기 참조 또는 관계 중복입니다.")
            cite(a, row["fromQuote"])
            cite(b, row["toQuote"])
        else:
            key = row["id"]
            fail_if(key in seen, "같은 파일을 두 번 판정했습니다.")
            cite(key, row["quote"], row["versionId"])
            if kind == "impact":
                fail_if(row["state"] == "수정" and not row["suggestion"].strip(), "수정 제안이 없습니다.")
                fail_if(row["state"] == "검토" and not row["question"].strip(), "확인 질문이 없습니다.")
                evidence = {key}
                for ev in row["evidence"]:
                    fail_if(ev["id"] in evidence, "근거 경로가 순환하거나 중복되었습니다.")
                    cite(ev["id"], ev["quote"], ev["versionId"])
                    evidence.add(ev["id"])
            else:
                fail_if(row["targetId"] and row["targetId"] not in {x["id"] for x in request["candidates"]},
                        "허용한 프로젝트가 아닙니다.")
        seen.add(key)
    fail_if(kind != "discovery" and seen != docs.keys(), "판정하지 않은 파일이 있습니다.")
    return data[KEY[kind]]


def envelope(request, kind, results):
    return {**{k: request[k] for k in ("projectId", "requestId", "versions")}, KEY[kind]: results}


def compare(kind, primary, secondary):
    """Two independently verified sets. Keep the original payloads for side-by-side display."""
    def key(row):
        return tuple(sorted([row["fromId"], row["toId"]])) if kind == "discovery" else row["id"]

    left, right = ({key(r): r for r in group} for group in (primary, secondary))
    output = []
    for k in dict.fromkeys([*left, *right]):
        a, b = left.get(k), right.get(k)
        row = dict(a or b)
        row["opinions"] = {"codex": a, "claude": b}
        if kind == "discovery":
            if not a or not b or (a["type"], a["fromId"], a["fromQuote"], a["toQuote"]) != (
                    b["type"], b["fromId"], b["fromQuote"], b["toQuote"]):
                row.update(uncertain=True, reason="두 분석기의 관계 또는 방향이 다릅니다. 양쪽 인용을 확인하세요.")
            else:
                row["uncertain"] = a["uncertain"] or b["uncertain"]
        elif kind == "impact" and (a["state"] != b["state"] or a["suggestion"] != b["suggestion"]
                                   or a["quote"] != b["quote"] or a["evidence"] != b["evidence"]):
            row.update(state="검토", reason="두 분석기의 판단·수정안 또는 근거 경로가 다릅니다.",
                       suggestion="", question="두 근거 중 어느 쪽이 승인한 변경의 대상인가요?")
        elif kind == "classify" and a["targetId"] != b["targetId"]:
            row.update(targetId="", reason="추천 프로젝트가 달라 직접 선택이 필요합니다.")
        output.append(row)
    return output
