"""Persist waiting jobs, never persist account handles, authorizations, stdout or raw prompts."""
from __future__ import annotations

import threading
import time

from MegaFolder_Check import smoke
from . import cli, contracts, graph, postcheck
from .safety import Problem, now, require, risk, digest, dumps, strict_json
from .workspace import (INBOX, approved_change, basis, last, log, many, merge_votes,
                        one, project, record, visible)

ASSURANCES = ("personal", "allowance", "noCredits", "noOverage", "noReload", "standard", "network", "consent")
TERMINAL = ("complete", "review")


def attest(payload):
    require(type(payload) is dict and all(payload.get(k) is True for k in ASSURANCES),
            code="billing_unverified")


def ambiguous(kind, items):
    if kind == "discovery":
        return any(r["uncertain"] or r["type"] == "충돌" for r in items)
    if kind == "classify":
        return any(not r["targetId"] for r in items)
    return any(r["state"] == "검토" for r in items)


class Bridge:
    def __init__(self, ws):
        self.ws = ws
        self.root = ws.root / "scratch"
        self.lock = threading.RLock()
        self.probes = {}
        self.demos = {}
        self.permits = {}
        self.scopes = {}
        self.lanes = {tool: threading.Lock() for tool in cli.TOOLS}
        self.threads = set()
        self.closed = False

    def _spawn(self, func, *args):
        def worker():
            try:
                func(*args)
            finally:
                with self.lock:
                    self.threads.discard(threading.current_thread())
        with self.lock:
            require(not self.closed, code="interrupted")
            t = threading.Thread(target=worker, daemon=True)
            self.threads.add(t)
            t.start()

    def status(self, pid):
        with self.lock:
            self._expire()
            return {"networkRestricted": cli.network_locked(), "probes": dict(self.probes),
                    "demos": {t: {k: v for k, v in row.items() if k not in ("until", "project")}
                              for (p, t), row in self.demos.items()},
                    "enabled": [t for (p, t), permit in self.permits.items() if p == pid
                                and permit.expires > time.monotonic() and not cli.network_locked()
                                and not cli.overrides(t)]}

    def _expire(self):
        # Never extend a credit observation in the background.
        for key, proof in list(self.demos.items()):
            if proof.get("until", float("inf")) <= time.monotonic():
                del self.demos[key]
        for key, permit in list(self.permits.items()):
            if permit.expires <= time.monotonic() or cli.network_locked() or cli.overrides(key[1]):
                del self.permits[key]
                self.scopes.pop(key, None)

    def _pause_provider(self, tool):
        with self.lock:
            for key in list(self.permits):
                if key[1] == tool:
                    self.permits.pop(key, None)
                    self.scopes.pop(key, None)
            for key in list(self.demos):
                if key[1] == tool and self.demos[key]["state"] not in ("running", "validating"):
                    del self.demos[key]

    def inspect(self):
        with self.lock:
            require(not self.threads and not any(r["status"] == "checking" for r in self.probes.values()),
                    code="in_progress")
            self.permits.clear()
            self.scopes.clear()
            self.demos.clear()
            self.probes = {t: {"status": "checking"} for t in cli.TOOLS}
        for t in cli.TOOLS:
            self._spawn(self._probe, t)

    def _probe(self, tool):
        try:
            result = cli.probe(tool, self.root)
        except Exception:
            result = {"status": "cli_failed"}
        with self.lock:
            self.probes[tool] = result

    def rehearsal(self, pid, tool, attestations):
        require(tool in cli.TOOLS)
        require(not cli.network_locked(), code="network_restricted")
        attest(attestations)
        with self.ws.db(False) as db:
            project(db, pid)
            # v1.1 applications use the persistent, once-only independent trial route.
            require(not one(db,"SELECT 1 FROM sqlite_master WHERE type='table' AND name='trials'",
                            needed=False),code="verification_required")
        with self.lock:
            self._expire()
            require(self.probes.get(tool, {}).get("status") == "preflight_only", code="account_blocked")
            require(not any(t == tool and d["state"] in ("running", "validating", "verified", "confirmed")
                            for (_, t), d in self.demos.items()), code="in_progress")
            self._pause_provider(tool)
            permit = cli.Permit(tool, pid, time.monotonic() + 120, self.probes[tool]["version"])
            self.demos[pid, tool] = {"state": "running", "at": now(), "requests": 0}
        self._spawn(self._rehearse, pid, tool, permit)

    def _rehearse(self, pid, tool, permit):
        data = self.demos[pid, tool]
        try:
            def started():
                with self.lock:
                    data["requests"] = 1
            with self.lanes[tool]:
                grade = smoke(tool, self.root, permit, started)
            with self.lock:
                data.update(state="verified", grade=grade, version=permit.version,
                            until=time.monotonic()+600, creditChange="unverified")
        except Problem as exc:
            with self.lock:
                data.update(state="failed", code=exc.code)
        except Exception:
            with self.lock:
                data.update(state="failed", code="cli_failed")

    def enable(self, pid, rev, tool, attestations, after, vids, choices, future=False):
        """User saw official screens again after the smoke test. Scope expires on restart."""
        require(tool in cli.TOOLS)
        require(not cli.network_locked(), code="network_restricted")
        if after != "unchanged":
            with self.lock:
                self._pause_provider(tool)
            raise Problem("billing_unverified")
        attest(attestations)
        require(isinstance(choices, list) and all(type(i) is str for i in choices))
        require(isinstance(vids, list) and all(type(i) is str for i in vids))
        with self.ws.db(False) as db:
            project(db, pid, rev)
            approved = {f["versionId"] for f in visible(db, pid, live=True)}
            require(approved and approved == set(vids), code="scope_required")
            candidates = self._choices(db, pid, set(choices))
            require(pid != INBOX or candidates, code="scope_required")
        with self.lock:
            self._expire()
            proof = next((d for (_, t), d in self.demos.items()
                          if t == tool and d.get("state") in ("verified", "confirmed")), None)
            require(proof and proof["until"] > time.monotonic(), code="verification_required")
            require(self.probes.get(tool, {}).get("version") == proof["version"], code="account_blocked")
            require(not cli.overrides(tool), code="account_blocked")
            proof.update(state="confirmed", creditChange="none_observed_by_user")
            self.permits[pid, tool] = cli.Permit(tool, pid, time.monotonic() + 300, proof["version"])
            self.scopes[pid, tool] = dict(vids=approved, choices=candidates, future=future is True)
        self.resume(pid, explicit=False)

    def disable(self, pid):
        with self.lock:
            for t in cli.TOOLS:
                self.permits.pop((pid, t), None)
                self.scopes.pop((pid, t), None)

    def _choices(self, db, pid, selected):
        if pid != INBOX:
            return []
        return [p for p in many(db, "SELECT id,name FROM projects WHERE id<>? ORDER BY id", (INBOX,))
                if p["id"] in selected and not risk(p["name"])]

    def _check(self, pid, tool, files, choices):
        require(bool(files), code="scope_required")
        require(not cli.network_locked(), code="network_restricted")
        require(not cli.overrides(tool), code="account_blocked")
        with self.lock:
            require(not self.closed, code="interrupted")
            permit = self.permits.get((pid, tool))
            require(permit, code="billing_unverified")
            permit.check(tool, pid, permit.version)
            scope = self.scopes[pid, tool]
            require((scope["future"] or {d["versionId"] for d in files} <= scope["vids"])
                    and choices == scope["choices"], code="scope_required")
            return permit

    def resume(self, pid, explicit=True):
        with self.ws.db() as db:
            p = project(db, pid)
            job = one(db, """SELECT * FROM jobs WHERE project=? AND rev=? ORDER BY rowid DESC LIMIT 1""",
                      (pid, p["rev"]), needed=False)
            if not job or job["state"] in TERMINAL or job["state"] in ("running", "queued", "validating"):
                return
            if not explicit and job["state"] in ("failed", "limit"):
                return
            if job["requests"] and job["state"] in ("failed","limit","waiting"):
                # Delivery of a previous CLI attempt is uncertain. Only completed phases can be reused.
                answered = one(db, "SELECT count(*) AS n FROM model_receipts WHERE job=? AND cache=0",
                               (job["id"],))["n"]
                if answered < job["requests"]:
                    return
            files = visible(db, pid, live=True)
            try:
                with self.lock:
                    choices = self.scopes.get((pid, p["primary_tool"]), {}).get("choices", [])
                self._check(pid, p["primary_tool"], files, choices)
            except Problem as exc:
                db.execute("UPDATE jobs SET state='waiting',code=?,updated=? WHERE id=?", (exc.code, now(), job["id"]))
                return
            db.execute("UPDATE jobs SET state='queued',code='',updated=?,billing='user_observation' WHERE id=?",
                       (now(), job["id"]))
        self._spawn(self._work, p, job["id"], choices)

    def _update(self, job_id, **values):
        require(set(values) <= {"state", "phase", "code", "elapsed", "validation", "billing"})
        pairs = ",".join(k+"=?" for k in values)
        with self.ws.db() as db:
            db.execute(f"UPDATE jobs SET {pairs},updated=? WHERE id=? AND state<>'stale'",
                       (*values.values(), now(), job_id))

    def _execute(self, p, job_id, tool, kind, files, choices, change, links):
        pid = p["id"]
        permit = self._check(pid, tool, files, choices)
        request = contracts.make_request(kind, pid, files, change=change, links=links, choices=choices)
        payload = contracts.prompt(kind, request)
        # This key never crosses the provider boundary. Results cannot migrate between jobs
        # with different documents, permissions, decisions, versions, CLI or prompt rules.
        policy = contracts.policy_digest()
        identity = digest(dumps([pid, tool, kind, permit.version, policy, basis(files), change,
                                 {k:v for k,v in request.items() if k!="requestId"}]))
        with self.ws.db() as db:
            project(db, pid, p["rev"])
            fresh = visible(db, pid, live=True)
            from .trials import already_tested
            require(not already_tested(db,tool,files,change),code="duplicate_trial")
            require(basis(fresh) == basis(files), code="stale")
            hit = one(db, "SELECT * FROM model_cache WHERE id=? AND project=?", (identity,pid), needed=False)
            if hit:
                require(self._check(pid, tool, fresh, choices) == permit, code="billing_unverified")
                saved = strict_json(hit["result"])
                checked = contracts.verify(kind, request, contracts.envelope(request,kind,saved), fresh)
                db.execute("""INSERT INTO model_receipts(job,tool,phase,cache,generated,recorded)
                              VALUES(?,?,?,1,?,?)""",(job_id,tool,kind,hit["generated"],now()))
                log(db,pid,"검증한 동일 입력 재사용",note=tool+" · "+kind)
                return checked
        self._update(job_id, state="running", phase=kind)

        def start():
            with self.ws.db() as db:
                project(db, pid, p["rev"])
                fresh = visible(db, pid, live=True)
                require(basis(fresh) == basis(files), code="stale")
                require(choices == self._choices(db, pid, {r["id"] for r in choices}), code="stale")
                require(self._check(pid, tool, fresh, choices) == permit, code="billing_unverified")
                db.execute("UPDATE jobs SET requests=requests+1,secondary=secondary+?,updated=? WHERE id=?",
                           (int(tool != p["primary_tool"]), now(), job_id))
        with self.lanes[tool]:
            require(self._check(pid, tool, files, choices) == permit, code="billing_unverified")
            result = cli.invoke(tool, pid, self.root, permit, payload, contracts.schema(kind), start)
        self._update(job_id, state="validating")
        with self.ws.db() as db:
            project(db, pid, p["rev"])
            require(self._check(pid, tool, files, choices) == permit, code="billing_unverified")
            require(policy == contracts.policy_digest(), code="stale")
            checked = contracts.verify(kind, request, result, visible(db, pid, live=True))
            stamp = now()
            db.execute("""INSERT OR IGNORE INTO model_cache VALUES(?,?,?,?,?,?)""",
                       (identity,pid,tool,kind,dumps(checked),stamp))
            db.execute("""INSERT INTO model_receipts(job,tool,phase,cache,generated,recorded)
                          VALUES(?,?,?,0,?,?)""",(job_id,tool,kind,stamp,stamp))
            return checked

    def _work(self, p, job_id, choices):
        pid, start = p["id"], time.monotonic()
        primary, fallback = p["primary_tool"], bool(p["cross_check"])
        try:
            policy = contracts.policy_digest()
            partial = ""
            with self.ws.db(False) as db:
                project(db, pid, p["rev"])
                files = visible(db, pid, live=True)
                change = approved_change(db, pid)
                require(choices == self._choices(db, pid, {x["id"] for x in choices}), code="stale")
            phases = ["classify"] if pid == INBOX else (["discovery", "impact"] if change else ["discovery"])
            links, primary_links, secondary_links = [], [], []
            needs_review = False
            for kind in phases:
                with self.ws.db(False) as db:
                    seq, saved = last(db, p, "ai", kind)
                    local = last(db, p, "local", kind)[1]
                    if seq and kind=="discovery":
                        links = merge_votes(db,p,basis(files),saved,"ai")
                        primary_links = [l for l in links if l.get("origin")=="user" or
                                         l.get("opinions",{}).get(primary,True)]
                        needs_review |= ambiguous(kind, links)
                        continue
                raw = self._execute(p, job_id, primary, kind, files, choices, change, primary_links)
                rows = postcheck.inspect_impact(raw,links,local,change) if kind=="impact" else raw
                other = None
                if (primary=="codex" and fallback and
                        postcheck.needs_second(kind,raw,rows,links,local)):
                    with self.lock:
                        secondary = self.permits.get((pid,"claude"))
                    if secondary and secondary.expires > time.monotonic():
                        try:
                            # A second reader sees only the same source scope and change.
                            # No first-provider opinions, quotes, labels or proposed edges.
                            other = self._execute(p,job_id,"claude",kind,files,choices,change,[])
                        except Problem as exc:
                            if exc.code in ("stale","interrupted","network_restricted"):
                                raise
                            self._pause_provider("claude")
                            partial = exc.code
                            fallback = False
                        else:
                            if kind=="impact":
                                independent_links = secondary_links or graph.discover(files)
                                other_checked = postcheck.inspect_impact(other,independent_links,local,change)
                                rows = postcheck.consolidate(raw,rows,other,other_checked)
                            else:
                                rows = contracts.compare(kind,raw,other)
                needs_review |= ambiguous(kind,rows)
                with self.ws.db() as db:
                    project(db,pid,p["rev"])
                    require(policy == contracts.policy_digest(), code="stale")
                    require(basis(files) == basis(visible(db,pid,live=True)), code="stale")
                    record(db,p,primary,kind,basis(files),raw)
                    if other is not None:
                        record(db,p,"claude",kind,basis(files),other)
                    record(db,p,"ai",kind,basis(files),rows)
                    if kind=="discovery":
                        links = merge_votes(db,p,basis(files),rows,"ai")
                        primary_links = merge_votes(db,p,basis(files),raw,"ai")
                        secondary_links = other or []
                    log(db,pid,"AI 근거 검증 완료",note=kind)
            self._update(job_id, state="review" if needs_review or partial else "complete", code=partial,
                         validation="primary_only" if partial else "passed")
        except Problem as exc:
            state = {"usage_limit_reached": "limit", "network_restricted": "waiting", "billing_unverified": "waiting",
                     "scope_required": "waiting", "stale": "stale", "account_blocked": "waiting"}.get(exc.code, "failed")
            if exc.code in ("usage_limit_reached", "account_blocked", "not_logged_in", "signature_invalid",
                            "network_restricted", "billing_unverified"):
                self._pause_provider(primary)
            elif exc.code != "stale":
                self.disable(pid)
            self._update(job_id, state=state, code=exc.code, validation="not_accepted")
        except Exception:
            self.disable(pid)
            self._update(job_id, state="failed", code="cli_failed", validation="not_accepted")
        finally:
            self._update(job_id, elapsed=round((time.monotonic()-start)*1000))
