"""Transactional project repository. Content never mutates. Version status is audited."""
from __future__ import annotations

import difflib
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from . import contracts, reading, reserve
from .safety import (BASE, MAX_BATCH, MAX_FILE, MAX_FILES, SOURCES, Problem, digest, dumps,
                     filename, local_dir, now, require, risk, strict_json, string, uid)

INBOX = "inbox"
VARIANTS = {"base": "기본", "missing": "단서 삭제", "swapped": "단서 교체", "masked": "이름 가림"}
EXAMPLES = BASE / "examples"
DEMO = strict_json((EXAMPLES / "projects.json").read_bytes())
ACTIVE = ("queued", "running", "validating")


def example_inputs(group, variant):
    require(type(group) is str and group in DEMO and type(variant) is str and variant in VARIANTS)
    directory = EXAMPLES / "cases" / variant / group
    require(directory.is_dir() and not directory.is_symlink()
            and directory.resolve().is_relative_to(EXAMPLES.resolve()), "이 예제에는 해당 조건이 없습니다.")
    entries, size = [], 0
    for f in sorted(directory.iterdir()):
        if not f.is_file() or f.is_symlink():
            continue
        require(f.stat().st_size <= MAX_FILE and len(entries) < MAX_FILES, code="size_limit")
        data = f.read_bytes()
        size += len(data)
        require(size <= MAX_BATCH, code="size_limit")
        entries.append({"name": filename(f.name), "text": data.decode("utf8")})
    seed = DEMO[group].get("change") or strict_json((EXAMPLES / "changes.json").read_bytes())[group]
    return entries, seed


def preview_example(group, variant):
    """Read only bundled inputs. No workspace, persisted decision, CLI, or evaluation fixture."""
    entries, change = example_inputs(group, variant)
    pid = uid()
    files = [dict(e, id=uid(), versionId=uid(), projectId=pid) for e in entries]
    names = {d["id"]: d["name"] for d in files}
    scope = contracts.make_request("discovery", pid, files, live=False)
    links = contracts.verify("discovery", scope, contracts.envelope(scope, "discovery", reserve.discover(files)), files)
    scope = contracts.make_request("impact", pid, files, change=change, links=links, live=False)
    rows = reserve.impact(files, change, links)
    checked = contracts.verify("impact", scope, contracts.envelope(scope, "impact", rows), files)
    return {"source": "local", "change": change, "links": len(links),
            "rows": [{**{k: r[k] for k in ("state", "reason", "quote", "suggestion", "question")},
                      "name": names[r["id"]], "path": [names[q["id"]] for q in r["evidence"]]}
                     for r in checked]}


def one(db, sql, args=(), *, needed=True):
    result = db.execute(sql, args).fetchone()
    if result is None:
        if needed:
            raise Problem("not_found")
        return None
    return dict(result)


def many(db, sql, args=()):
    return [dict(r) for r in db.execute(sql, args)]


def project(db, pid, rev=None):
    p = one(db, "SELECT * FROM projects WHERE id=?", (pid,))
    if rev is not None:
        require(type(rev) is int and p["rev"] == rev, code="stale")
    return p


def log(db, pid, action, doc="", vid="", note=""):
    db.execute("INSERT INTO history(project,kind,at,doc,vid,note) VALUES(?,?,?,?,?,?)",
               (pid, action, now(), doc, vid, note))


def approved_change(db, pid):
    row = one(db, "SELECT body FROM changes WHERE project=? ORDER BY seq DESC LIMIT 1", (pid,), needed=False)
    return row["body"] if row else ""


def all_files(db, pid, bodies=True):
    sql = """SELECT d.id,d.project AS projectId,d.name,v.id AS versionId,v.n AS version,v.source,
        v.created,v.approved,v.memo,v.discarded,v.private,v.risk,v.allow_ai AS allowAI,v.sha{}
        FROM documents d JOIN versions v ON d.id=v.doc
        WHERE d.project=? ORDER BY d.rowid, v.n DESC"""
    rows = many(db, sql.format(",v.body AS text" if bodies else ""), (pid,))
    active = set()
    for f in rows:
        f["blocked"] = f["risk"] or ("비공개" if f["private"] else "")
        f["current"] = not f["discarded"] and f["id"] not in active
        if f["current"]:
            active.add(f["id"])
        f["allowAI"] = bool(f["allowAI"] and not f["blocked"] and f["current"])
    return rows


def visible(db, pid, *, live=False):
    return [f for f in all_files(db, pid) if f["current"] and not f["blocked"]
            and (not live or f["allowAI"])]


def basis(files):
    return digest(dumps([(f["id"], f["versionId"], f["sha"], f["approved"],
                          f["allowAI"]) for f in files]))


def record(db, p, origin, phase, key, data):
    db.execute("""INSERT INTO results(project,rev,origin,phase,basis,result,created,policy)
                  VALUES(?,?,?,?,?,?,?,?)""",
               (p["id"], p["rev"], origin, phase, key, dumps(data), now(), contracts.policy_digest()))


def last(db, p, origin, phase):
    r = one(db, """SELECT * FROM results WHERE project=? AND rev=? AND origin=? AND phase=?
               AND policy=? ORDER BY seq DESC LIMIT 1""",
            (p["id"], p["rev"], origin, phase, contracts.policy_digest()), needed=False)
    if r:
        return r["seq"], strict_json(r["result"])
    return None, []


def edge_key(r):
    return "|".join(sorted((r["fromId"], r["toId"])))


def merge_votes(db, p, scope, links, origin="local"):
    index = {edge_key(r): dict(r, decision="candidate", origin=origin) for r in links}
    votes = many(db, """SELECT * FROM votes WHERE project=? AND basis=? AND origin=? ORDER BY seq""",
                 (p["id"], scope, origin))
    for vote in votes:
        key, content = vote["key"], strict_json(vote["payload"])
        if content.pop("manual", False):
            index[key] = {**content, "origin": "user"}
        if key in index and all(content[k] == index[key][k] for k in ("type", "fromId", "toId", "fromQuote", "toQuote")):
            index[key].update(decision=vote["decision"], decidedAt=vote["at"])
    return list(index.values())


def local_scan(db, p):
    """Small projects are scanned in full. A change can reuse only identical discovery input."""
    files = visible(db, p["id"])
    if not files or p["id"] == INBOX:
        return
    identity = basis(files)
    request = contracts.make_request("discovery", p["id"], files, live=False)
    hit = one(db, """SELECT result FROM results WHERE project=? AND origin='local' AND phase='discovery'
                     AND basis=? AND policy=? ORDER BY seq DESC LIMIT 1""",
              (p["id"], identity, contracts.policy_digest()), needed=False)
    links = strict_json(hit["result"]) if hit else reserve.discover(files)
    checked = contracts.verify("discovery", request, contracts.envelope(request, "discovery", links), files)
    record(db, p, "local", "discovery", identity, checked)
    if change := approved_change(db, p["id"]):
        merged = merge_votes(db, p, identity, checked)
        scope = contracts.make_request("impact", p["id"], files, change=change, links=merged, live=False)
        rows = reserve.impact(files, change, merged)
        checked = contracts.verify("impact", scope, contracts.envelope(scope, "impact", rows), files)
        record(db, p, "local", "impact", identity, checked)


def bump(db, pid):
    db.execute("UPDATE projects SET rev=rev+1 WHERE id=?", (pid,))
    db.execute("""UPDATE jobs SET state='stale',code='stale',updated=?
                  WHERE project=? AND state IN ('queued','running','validating','waiting','limit','failed')""", (now(), pid))
    p = project(db, pid)
    try:
        local_scan(db, p)
    except Problem as exc:
        # A validation failure is not allowed to turn into a false "keep" status.
        log(db, pid, "로컬 검증 보류", note=exc.code)
    if db.execute("SELECT 1 FROM documents WHERE project=?", (pid,)).fetchone():
        db.execute("""INSERT INTO jobs(id,project,rev,provider,state,phase,code,created,updated)
                      VALUES(?,?,?,?,'waiting',?,?,?,?)""",
                   (uid(), pid, p["rev"], p["primary_tool"], "classify" if pid == INBOX else "discovery",
                    "billing_unverified" if visible(db, pid, live=True) else "scope_required", now(), now()))
    return p


def insert_project(db, title, goal="", demo="", draft=""):
    name = string(title, 60)
    require("\n" not in name and "\r" not in name, "프로젝트 이름은 한 줄로 써 주세요.")
    require(not db.execute("SELECT 1 FROM projects WHERE name=? COLLATE NOCASE", (name,)).fetchone(),
            "같은 이름의 프로젝트가 있습니다.")
    pid = uid()
    db.execute("INSERT INTO projects(id,name,goal,created,demo,draft) VALUES(?,?,?,?,?,?)",
               (pid, name, string(goal, 900, blank=True), now(), demo, draft))
    log(db, pid, "예제 생성" if demo else "프로젝트 생성")
    return pid


def put(db, pid, items, demo=False):
    require(type(items) is list and 0 < len(items) <= MAX_FILES, "1~100개 파일을 선택하세요.")
    added, duplicate = [], []
    size = 0
    for item in items:
        require(isinstance(item, dict))
        name = filename(item.get("name"))
        text = item.get("text")
        source = item.get("source", "미상")
        require(isinstance(text, str) and text.strip().lstrip("\ufeff").strip() and "\0" not in text,
                "비어 있지 않은 UTF-8 텍스트만 지원합니다.")
        size += len(text.encode())
        require(len(text.encode()) <= MAX_FILE and size <= MAX_BATCH, "파일당 256 KiB, 한 묶음은 4 MiB까지 저장할 수 있습니다.", "size_limit")
        require(source in SOURCES, "출처를 다시 선택하세요.")
        sha = digest(text)
        seen = one(db, """SELECT d.id,d.name,v.id AS versionId,v.n AS version FROM versions v
                           JOIN documents d ON d.id=v.doc WHERE d.project=? AND v.sha=?""",
                   (pid, sha), needed=False)
        if seen:
            duplicate.append(seen)
            continue
        doc = one(db, "SELECT id FROM documents WHERE project=? AND name_key=?",
                  (pid, name.casefold()), needed=False)
        if not doc:
            require(db.execute("SELECT count(*) FROM documents WHERE project=?", (pid,)).fetchone()[0] < MAX_FILES,
                    "프로젝트 하나에 자료 100개까지 저장할 수 있습니다.", "size_limit")
            doc = {"id": uid()}
            db.execute("INSERT INTO documents VALUES(?,?,?,?)", (doc["id"], pid, name, name.casefold()))
        n = db.execute("SELECT coalesce(max(n),0)+1 FROM versions WHERE doc=?", (doc["id"],)).fetchone()[0]
        vid = uid()
        blocked = risk(name + "\n" + text)
        private = item.get("private") is True
        allow = item.get("allowAI") is True and not private and not blocked
        stamp = now()
        db.execute("""INSERT INTO versions(id,doc,n,body,sha,source,created,approved,memo,private,risk,allow_ai)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (vid, doc["id"], n, text, sha, source, stamp, stamp if demo else "",
                    "가상 기준본" if demo else "", int(private), blocked, int(allow)))
        log(db, pid, "예제 기준본" if demo else ("새 버전" if n > 1 else "저장"), doc["id"], vid)
        added.append(dict(id=doc["id"], versionId=vid, version=n, name=name, blocked=blocked or private))
    if added:
        bump(db, pid)
    return dict(added=added, duplicates=duplicate)


class Workspace:
    def __init__(self, path):
        self.root = local_dir(path)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "workspace.sqlite3"
        require(not self.path.is_symlink(), code="unsafe_path")
        self.lock = threading.RLock()
        with self.db() as db:
            db.executescript((BASE / "megafolder/tables.sql").read_text("utf8"))
            db.execute("INSERT OR IGNORE INTO projects(id,name,goal,created) VALUES(?,?,?,?)",
                       (INBOX, "미분류", "보관한 자료의 프로젝트를 지정하세요.", now()))
            db.execute("""UPDATE jobs SET state='waiting',code='interrupted',updated=?
                          WHERE state IN ('queued','running','validating')""", (now(),))
            policy = contracts.policy_digest()
            for item in many(db, """SELECT DISTINCT p.id FROM projects p
                JOIN results r ON r.project=p.id AND r.rev=p.rev WHERE r.policy<>?""", (policy,)):
                log(db, item["id"], "검사 규칙 변경 · 이전 판단 만료")
                bump(db, item["id"])

    @contextmanager
    def db(self, write=True):
        with self.lock:
            db = sqlite3.connect(self.path, timeout=8)
            db.row_factory = sqlite3.Row
            try:
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise
            finally:
                db.close()

    def create(self, name, goal=""):
        with self.db() as db:
            return insert_project(db, name, goal)

    def demo(self, group="B", variant="base"):
        entries, seed = example_inputs(group, variant)
        block = DEMO[group]
        with self.db() as db:
            title = block["name"] + ("" if variant == "base" else " · " + VARIANTS[variant])
            name, suffix = title, 1
            while db.execute("SELECT 1 FROM projects WHERE name=?", (name,)).fetchone():
                suffix += 1
                name = f"{title} ({suffix})"
            pid = insert_project(db, name, block["goal"], group + "/" + variant, seed)
            put(db, pid, entries, demo=True)
            return pid

    def reset_demo(self, pid, rev):
        """Restore the demonstration into a fresh project, preserving all previous history."""
        with self.db(False) as db:
            row = project(db,pid,rev)
            require(row["demo"] and "/" in row["demo"], "가상 예제만 처음부터 시작할 수 있습니다.")
            group,variant = row["demo"].split("/",1)
        return self.demo(group,variant)

    def save(self, pid, items, rev=None):
        with self.db() as db:
            project(db, pid, rev)
            return put(db, pid, items)

    def edit_project(self, pid, rev, name, goal, next_step, tool="codex", cross=False):
        require(pid != INBOX and tool in ("codex", "claude"))
        name = string(name, 60)
        require("\n" not in name and "\r" not in name)
        with self.db() as db:
            project(db, pid, rev)
            require(not db.execute("SELECT 1 FROM projects WHERE id<>? AND name=? COLLATE NOCASE",
                                   (pid, name)).fetchone(), "같은 프로젝트 이름이 있습니다.")
            db.execute("UPDATE projects SET name=?,goal=?,next=?,primary_tool=?,cross_check=? WHERE id=?",
                       (name, string(goal, 900, blank=True), string(next_step, 900, blank=True),
                        tool, int(tool == "codex" and cross is True), pid))
            log(db, pid, "프로젝트 설정 변경")
            bump(db, pid)

    def assign(self, pid, doc, target, rev):
        require(pid == INBOX and target != INBOX)
        with self.db() as db:
            project(db, pid, rev)
            project(db, target)
            d = one(db, "SELECT * FROM documents WHERE id=? AND project=?", (doc, pid))
            require(not db.execute("SELECT 1 FROM documents WHERE project=? AND name_key=?",
                                   (target, d["name_key"])).fetchone(), "같은 이름이 있습니다. 대상 프로젝트에 새 버전으로 직접 저장하세요.")
            require(not db.execute("""SELECT 1 FROM versions v JOIN documents d ON v.doc=d.id
                                    WHERE d.project=? AND v.sha IN (SELECT sha FROM versions WHERE doc=?)""",
                                   (target, doc)).fetchone(), "대상 프로젝트에 같은 본문이 있습니다.")
            require(db.execute("SELECT count(*) FROM documents WHERE project=?", (target,)).fetchone()[0] < MAX_FILES,
                    code="size_limit")
            db.execute("UPDATE documents SET project=? WHERE id=?", (target, doc))
            db.execute("UPDATE versions SET allow_ai=0 WHERE doc=?", (doc,))
            log(db, pid, "분류 완료")
            log(db, target, "미분류에서 이동", doc)
            bump(db, pid)
            bump(db, target)

    def change(self, pid, text, rev):
        require(pid != INBOX)
        change = string(text, 1200)
        require(not risk(change), code="blocked_content")
        with self.db() as db:
            p = project(db, pid, rev)
            require(bool(visible(db, pid)), "검사할 수 있는 현재 자료를 먼저 저장하세요.")
            if approved_change(db, pid) == change:
                return False
            db.execute("INSERT INTO changes(project,body,approved,rev) VALUES(?,?,?,?)",
                       (pid, change, now(), p["rev"] + 1))
            log(db, pid, "변경 승인", note=change)
            bump(db, pid)
            return True

    def version(self, pid, vid, action, rev, note=""):
        with self.db() as db:
            project(db, pid, rev)
            f = one(db, """SELECT v.* FROM versions v JOIN documents d ON d.id=v.doc
                           WHERE v.id=? AND d.project=?""", (vid, pid))
            message = string(note, 300, blank=True)
            if action == "approve":
                require(not f["discarded"] and not f["private"] and not f["risk"], code="blocked_content")
                require(vid in {x["versionId"] for x in visible(db, pid)}, code="stale")
                require(message, "승인한 근거를 간단히 입력하세요.")
                db.execute("UPDATE versions SET approved=?,memo=? WHERE id=?", (now(), message, vid))
            elif action in ("discard", "restore"):
                db.execute("UPDATE versions SET discarded=?, allow_ai=0 WHERE id=?",
                           (now() if action == "discard" else "", vid))
            elif action in ("private", "public"):
                db.execute("UPDATE versions SET private=?, allow_ai=0 WHERE id=?",
                           (int(action == "private"), vid))
            elif action in ("allow", "deny"):
                if action == "allow":
                    require(vid in {x["versionId"] for x in visible(db, pid)}, code="blocked_content")
                db.execute("UPDATE versions SET allow_ai=? WHERE id=?", (int(action == "allow"), vid))
            else:
                raise Problem("bad_input")
            label = {"approve": "버전 승인", "discard": "폐기", "restore": "폐기 취소", "private": "비공개",
                     "public": "비공개 해제", "allow": "AI 범위에 추가", "deny": "AI 범위에서 제외"}[action]
            log(db, pid, label, f["doc"], vid, message)
            bump(db, pid)

    def set_scope(self, pid, rev, vids):
        with self.db() as db:
            project(db, pid, rev)
            require(isinstance(vids, list) and all(type(v) is str for v in vids) and
                    set(vids) <= {f["versionId"] for f in visible(db, pid)}, code="scope_required")
            if set(vids) == {f["versionId"] for f in visible(db, pid, live=True)}:
                return
            db.execute("UPDATE versions SET allow_ai=0 WHERE doc IN (SELECT id FROM documents WHERE project=?)", (pid,))
            db.executemany("UPDATE versions SET allow_ai=1 WHERE id=?", [(v,) for v in vids])
            log(db, pid, "AI 전송 범위 지정", note=f"{len(vids)}개 버전")
            bump(db, pid)

    def vote(self, pid, rev, edge, decision, origin="local", manual=False):
        require(decision in ("accepted", "rejected", "candidate") and origin in ("local", "ai"))
        with self.db() as db:
            p = project(db, pid, rev)
            files = visible(db, pid, live=origin == "ai")
            req = contracts.make_request("discovery", pid, files, live=origin == "ai")
            scope = basis(files)
            links = merge_votes(db, p, scope, last(db, p, origin, "discovery")[1], origin)
            if manual:
                require(isinstance(edge, dict))
                checked = contracts.verify("discovery", req, contracts.envelope(req, "discovery", [edge]))[0]
                require(not any(edge_key(r) == edge_key(checked) and r["decision"] != "rejected"
                                for r in links), "이미 있는 관계입니다. 먼저 기존 후보를 거절하세요.")
                content = dict(checked, manual=True)
            else:
                require(type(edge) is str)
                found = next((r for r in links if edge_key(r) == edge), None)
                require(found, code="stale")
                content = {k: found[k] for k in ("fromId", "toId", "type", "fromQuote", "toQuote",
                                                "reason", "uncertain")}
                content["manual"] = found["origin"] == "user"
            db.execute("INSERT INTO votes(project,basis,key,payload,decision,at,origin) VALUES(?,?,?,?,?,?,?)",
                       (pid, scope, edge_key(content), dumps(content), decision, now(), origin))
            log(db, pid, {"accepted": "관계 확인", "rejected": "관계 거절", "candidate": "관계 보류"}[decision],
                content["fromId"], note=content["type"])
            if origin == "ai":
                # Verified pairs remain visible, but judgments based on the old graph do not.
                old = last(db, p, origin, "discovery")[1]
                p = bump(db, pid)
                record(db, p, origin, "discovery", scope, old)
            else:
                bump(db, pid)

    def resolve(self, pid, rev, vid, origin, note):
        require(origin in ("local", "ai"))
        with self.db() as db:
            p = project(db, pid, rev)
            seq, rows = last(db, p, origin, "impact")
            f = next((f for f in visible(db, pid) if f["versionId"] == vid), None)
            require(f and f["approved"] and any(r["versionId"] == vid for r in rows),
                    "현행 버전을 승인하고 다시 검사하세요.")
            note = string(note, 400, blank=True)
            require(not risk(note), code="blocked_content")
            db.execute("INSERT INTO reviews(project,rev,origin,vid,result_id,note,at) VALUES(?,?,?,?,?,?,?)",
                       (pid, rev, origin, vid, seq, note, now()))
            log(db, pid, "검토 완료" if note else "검토 재개", f["id"], vid, note)

    def body(self, pid, vid):
        with self.db(False) as db:
            data = one(db, """SELECT d.name,v.n,v.body,v.doc,v.sha FROM versions v JOIN documents d
                        ON d.id=v.doc WHERE d.project=? AND v.id=?""", (pid, vid))
            before = one(db, "SELECT body FROM versions WHERE doc=? AND n=?",
                         (data["doc"], data["n"]-1), needed=False)
            diff = ""
            if before:
                old = before["body"].splitlines()
                new = data["body"].splitlines()
                if len(old) + len(new) > 3000:
                    diff = "행이 많아 줄 단위 비교를 생략했습니다. 버전별 원문을 확인하세요."
                else:
                    diff = "\n".join(difflib.unified_diff(old, new, "이전", "현재", lineterm=""))[:30000]
                    if not diff:
                        diff = "줄바꿈 형식 또는 마지막 줄바꿈이 바뀌었습니다."
            return {**data, "diff": diff}

    def snapshot(self, pid=INBOX, origin="local", include_text=False):
        require(origin in ("local", "ai"))
        with self.db(False) as db:
            p = project(db, pid)
            projects = many(db, """SELECT p.id,p.name,p.demo,p.rev,
              (SELECT count(DISTINCT d.id) FROM documents d JOIN versions v ON d.id=v.doc
              WHERE d.project=p.id AND v.discarded='') AS count
              FROM projects p ORDER BY p.rowid DESC""")
            files = all_files(db, pid, include_text)
            scope = [f for f in files if f["current"] and not f["blocked"]
                     and (origin == "local" or f["allowAI"])]
            change = approved_change(db, pid)
            _, links = last(db, p, origin, "discovery")
            merged = merge_votes(db, p, basis(scope), links, origin)
            for r in merged:
                r["key"] = edge_key(r)
            seq, rows = last(db, p, origin, "impact")
            decisions = {r["vid"]: r for r in many(db, """SELECT * FROM reviews WHERE
                        project=? AND rev=? AND origin=? AND result_id=? ORDER BY seq""",
                        (pid, p["rev"], origin, seq))}
            judgments = {r["versionId"]: r for r in rows}
            opinions = {source: {r["versionId"]:r for r in last(db,p,source,"impact")[1]}
                        for source in ("local","codex","claude","ai")}
            for f in files:
                f["impact"] = judgments.get(f["versionId"]) if f["current"] else None
                f["opinions"] = {k:v[f["versionId"]] for k,v in opinions.items()
                                 if f["current"] and f["versionId"] in v}
                f["review"] = decisions.get(f["versionId"], {}).get("note", "")
                f["state"] = f["impact"]["state"] if f["impact"] else "미검사"
                f["links"] = sum(f["id"] in (r["fromId"], r["toId"])
                                 and r["decision"] != "rejected" for r in merged)
            recommendations = []
            if pid == INBOX and scope:
                if origin == "local":
                    profiles = []
                    for other in projects:
                        if other["id"] == INBOX:
                            continue
                        meta = project(db, other["id"])
                        name = meta["name"] + " " + meta["goal"]
                        if risk(name):
                            continue
                        profiles.append({"id": other["id"], "profile": name + " " +
                            " ".join(t["text"][:1600] for t in visible(db, other["id"]))[:20000]})
                    recommendations = reading.classify(visible(db, pid), profiles)
                else:
                    _, recommendations = last(db, p, origin, "classify")
            history = many(db, "SELECT * FROM history WHERE project=? ORDER BY seq DESC LIMIT 150", (pid,))
            changes = many(db, "SELECT * FROM changes WHERE project=? ORDER BY seq DESC", (pid,))
            jobs = many(db, "SELECT * FROM jobs WHERE project=? ORDER BY rowid DESC LIMIT 12", (pid,))
            for job in jobs:
                job["receipts"] = many(db,"""SELECT tool,phase,cache,generated,recorded
                                  FROM model_receipts WHERE job=? ORDER BY seq""",(job["id"],))
            return dict(project=p, projects=projects, files=files, links=merged, origin=origin, change=change,
                        history=history, changes=changes, jobs=jobs, recommendations=recommendations,
                        catalog=DEMO, variants=VARIANTS, types=contracts.TYPES, sources=SOURCES)
