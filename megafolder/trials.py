"""Two sealed synthetic trials. A request reservation and its receipt survive restart."""
from __future__ import annotations

from .postcheck import recalculate, review_paths, inspect_impact, needs_second, consolidate
import time

from . import cli, contracts
from .bridge import attest
from .safety import MAX_INPUT, MESSAGES, Problem, digest, dumps, now, require, strict_json, uid
from .workspace import DEMO, example_inputs, many, one

CASES = ("D", "E")
TABLE = """
CREATE TABLE IF NOT EXISTS trials(
 id TEXT PRIMARY KEY, tool TEXT NOT NULL, scenario TEXT NOT NULL, fingerprint TEXT NOT NULL,
 revision TEXT NOT NULL, version TEXT NOT NULL, state TEXT NOT NULL, started TEXT NOT NULL,
 finished TEXT, elapsed INTEGER DEFAULT 0, requests INTEGER DEFAULT 0,
 sent TEXT, received INTEGER DEFAULT 0, code TEXT DEFAULT '', issue TEXT DEFAULT '',
 payload TEXT, before_pct INTEGER, after_pct INTEGER, balance TEXT DEFAULT 'unverified',
 confirmed TEXT, scope TEXT NOT NULL, expires INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS trial_limit ON trials(tool,scenario)
 WHERE requests>0 OR state IN ('preparing','running','validating');
"""


def protocol():
    """Compose one schema for discovery + impact, no second inference for either provider."""
    fmt = contracts.schema("impact")
    fmt["properties"]["relations"] = contracts.schema("discovery")["properties"]["relations"]
    fields = {k: {"type": "string"} for k in ("id", "left", "operator", "right", "result")}
    fields["operator"]["enum"] = ["+", "-", "*", "/"]
    fmt["properties"]["calculations"] = {"type": "array", "items": {
        "type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}}
    fmt["required"] += ["relations", "calculations"]
    return fmt


def instructions():
    return "\n".join((contracts.PROMPTS / (n + ".txt")).read_text("utf-8")
                     for n in ("policy", "independent"))


def trial_inputs(group):
    require(group in CASES)
    entries, change = example_inputs(group, "base")
    # Stable short IDs for citations, a unique challenge for every newly authorized request.
    files = [dict(f, text=f["text"].rstrip("\r\n"), id=f"f{i}", versionId=f"v{i}",
                  projectId="sample-" + group) for i, f in enumerate(entries, 1)]
    return files, change


def fingerprint(files, change):
    return digest(dumps([files, change]))


def revision():
    return digest(instructions() + dumps(protocol()))


def packet(group):
    files, change = trial_inputs(group)
    req = contracts.make_request("impact", files[0]["projectId"], files, change=change, live=False)
    req.pop("relations")
    prompt = instructions() + "\n--- DATA JSON ---\n" + dumps(req)
    require(len(prompt.encode("utf-8")) <= MAX_INPUT, code="size_limit")
    return files, req, prompt


def validate(req, raw, files):
    contracts.shape(raw, protocol())
    links, rows = [contracts.verify(kind, req, {k: raw[k] for k in contracts.schema(kind)["required"]},
                                    files) for kind in ("discovery", "impact")]
    ids = {r["id"] for r in rows}
    calcs = raw["calculations"]
    contracts.fail_if(any(c["id"] not in ids for c in calcs) or
                      len({dumps(c) for c in calcs}) != len(calcs), "계산 대상이 잘못되었거나 중복되었습니다.")
    return review_paths(rows, links, calcs, req["change"], strict=True)


def percentage(value, positive=False):
    require(type(value) is int and int(positive) <= value <= 100, code="billing_unverified")
    return value



def _recheck_receipt(item, files, change):
    """Derive every displayed validation from the original, without editing a stored receipt."""
    scope = strict_json(item["scope"])
    original = item["payload"]
    if isinstance(original, str):
        original = strict_json(original)
    expected = dict(requestId=item["id"], projectId=files[0]["projectId"], change=change,
                    versions=contracts.versions(files),
                    files=[{k:f[k] for k in ("id","versionId","name","text")} for f in files])
    contracts.fail_if(scope != expected, "현재 원문과 요청 범위가 다릅니다.")
    raw = original["original"]
    return {"original":raw, "validated":validate(scope,raw,files)}


def compare_trial(group, history):
    """Compare immutable, current trial receipts. Never ask a provider to see another's output."""
    from . import reserve
    files, change=trial_inputs(group)
    links=reserve.discover(files)
    local=reserve.impact(files,change,links)
    rows={"local":local}
    checked={}
    raw_links={}
    ready={}
    for item in history:
        if (item["scenario"]!=group or not item.get("current",True) or item["state"]!="verified"
            or not item["requests"] or not item["received"] or not item["payload"]
            or item["revision"]!=revision() or item["fingerprint"]!=fingerprint(files,change)):
            continue
        try:
            receipt = _recheck_receipt(item, files, change)
            response = receipt["original"]
            independent = inspect_impact(receipt["validated"],response["relations"],local,change)
        except (Problem,ValueError,KeyError,TypeError):
            continue
        t = item["tool"]
        rows[t] = response["rows"]
        checked[t] = independent
        raw_links[t] = response["relations"]
        ready[t] = item["balance"]=="unchanged"
    use_second = False
    primary="codex" if "codex" in checked else "claude"
    if primary in checked:
        use_second=(primary=="codex" and needs_second("impact",rows[primary],checked[primary],
                                                     raw_links[primary],local))
        final = checked[primary]
        if "codex" in checked and "claude" in checked:
            # Both were explicitly requested as independent experiments. Always show disagreements.
            final=consolidate(rows[primary],final,rows["claude"],checked["claude"])
        rows["final"]=final
    by_id={k:{v["id"]:v for v in values} for k,values in rows.items()}
    return {"needsSecond":use_second, "eligible":ready, "measured":list(checked),
            "items":[{"id":f["id"],"name":f["name"],"text":f["text"],
                      "opinions":{k:m[f["id"]] for k,m in by_id.items()}} for f in files]}


def saved_trials(path):
    """Read just the synthetic run ledger in recording mode. Never open a personal project."""
    import sqlite3
    from contextlib import closing
    if not path.is_file() or path.is_symlink():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        db.row_factory=sqlite3.Row
        if not one(db,"SELECT 1 FROM sqlite_master WHERE type='table' AND name='trials'",needed=False):
            return []
        return many(db,"SELECT * FROM trials WHERE requests>0 ORDER BY rowid DESC")


def already_tested(db, tool, files, change):
    """Prevent a project action from resending a completed or interrupted independent request."""
    if not one(db,"SELECT 1 FROM sqlite_master WHERE type='table' AND name='trials'",needed=False):
        return False
    for item in many(db,"SELECT scope FROM trials WHERE tool=? AND requests>0",(tool,)):
        block=strict_json(item["scope"])
        if (not change or change.strip()==block["change"].strip()) and (
                sorted(f["text"].strip() for f in files)==sorted(f["text"].strip() for f in block["files"])):
            return True
    return False


class TrialBook:
    def __init__(self, bridge):
        self.ai = bridge
        self.ws = bridge.ws
        self.fresh = {}
        with self.ws.db() as db:
            db.executescript(TABLE)

    def status(self, archive=None):
        cases = {}
        for g in CASES:
            files, change = trial_inputs(g)
            cases[g] = dict(title=DEMO[g]["name"], files=files, change=change,
                            fingerprint=fingerprint(files, change))
        if archive is None:
            with self.ws.db() as db:
                self._expire(db)
                rows = many(db, "SELECT * FROM trials ORDER BY rowid DESC")
        else:
            rows = saved_trials(archive)
        for row in rows:
            row["current"] = (row["fingerprint"] == cases[row["scenario"]]["fingerprint"]
                              and row["revision"] == revision())
            row["fresh"] = self.fresh.get(row["id"],0) > time.monotonic()
            if row["state"] == "verified":
                try:
                    if not row["current"] or not row["received"] or not row["requests"]:
                        raise Problem("stale")
                    case = cases[row["scenario"]]
                    row["payload"] = _recheck_receipt(row, case["files"], case["change"])
                except (Problem, ValueError, KeyError, TypeError):
                    row.update(state="failed", payload=None, issue="저장된 기록을 현재 기준으로 확인하지 못했습니다.",
                               code="evidence_validation_failed" if row["current"] else "stale")
            else:
                row["payload"] = None
            # A recording never exposes stale or untrusted request text.
            if not row["payload"]:
                row["scope"] = "{}"
        for group in CASES:
            cases[group]["comparison"]=compare_trial(group,rows)
            if archive is not None:
                cases[group]["comparison"].pop("eligible", None)
        if archive is not None:
            # The camera view and its JSON never expose plan usage, credit checks or login metadata.
            fields = ("id","scenario","tool","state","current","payload","started","requests",
                      "elapsed","received","code","issue","scope")
            rows = [{k:r[k] for k in fields} for r in rows]
        return {"cases":cases,"history":rows,"ai":self.ai.status("inbox"),"errors":MESSAGES,
                "recording":archive is not None}

    def attach_comparison(self, snapshot, archive=None):
        """Show prior independent responses only on the exact, unchanged synthetic inputs.

        No project decision, scope, permission, cache, version or handoff is modified.
        """
        demo = snapshot["project"]["demo"]
        group = demo.split("/",1)[0] if demo else ""
        if group not in CASES or demo != group+"/base" or not snapshot["change"]:
            return
        entries, seed = example_inputs(group,"base")
        files = snapshot["files"]
        if (snapshot["change"] != seed or len(files) != len(entries)
                or any(f["version"] != 1 or f["blocked"] or not f["current"] for f in files)
                or any(set(f["opinions"]) - {"local"} for f in files)):
            return
        named = {f["name"]: f for f in files}
        if any(e["name"] not in named or digest(e["text"]) != named[e["name"]]["sha"] for e in entries):
            return
        records = saved_trials(archive if archive is not None else self.ws.path)
        if not records:
            return
        report = compare_trial(group,records)
        if not report["measured"]:
            return
        by_id = {i["id"]:named[i["name"]] for i in report["items"]}

        def local_reference(e):
            match = by_id[e["id"]]
            return dict(id=match["id"],versionId=match["versionId"],quote=e["quote"])

        for item in report["items"]:
            f = named[item["name"]]
            shown = {}
            for key,row in item["opinions"].items():
                if key == "local":
                    continue
                entry = {k:row[k] for k in ("state","reason","suggestion","question")}
                entry.update(local_reference(row), evidence=[local_reference(e) for e in row["evidence"]])
                shown["ai" if key=="final" else key] = entry
            f["trialOpinions"] = shown
        snapshot["experiment"] = dict(group=group, providers=report["measured"],
                                      needsSecond=report["needsSecond"], stored=True)

    def reusable(self):
        """A past round trip can prove format compatibility only. Never restore consent or spending."""
        eligible={}
        with self.ws.db(False) as db:
            rows=many(db,"SELECT * FROM trials WHERE requests>0 ORDER BY rowid DESC")
        for t in cli.TOOLS:
            probe=self.ai.probes.get(t,{})
            if (probe.get("status")!="preflight_only" or probe.get("networkRestricted")
                    or not probe.get("signature") or not probe.get("optionsVerified")
                    or cli.network_locked() or cli.overrides(t)
                    or any(r["tool"]==t and r["balance"]!="unchanged" for r in rows)):
                continue
            for r in rows:
                if r["tool"]!=t or r["version"]!=probe["version"] or r["state"]!="verified":
                    continue
                result=compare_trial(r["scenario"],[r])
                if t in result["measured"]:
                    eligible[t]={"at":r["finished"],"version":r["version"],"source":r["scenario"]}
                    break
        return eligible

    def reauthorize(self, tool, checks, after):
        require(tool in cli.TOOLS)
        attest(checks)
        require(after=="unchanged", code="billing_unverified")
        proof=self.reusable().get(tool)
        require(proof,code="verification_required")
        with self.ai.lock:
            self.ai.demos["trial",tool]=dict(**proof, state="confirmed", requests=0,
                until=time.monotonic()+300,creditChange="none_observed_by_user",independent=True,cached=True)

    @staticmethod
    def _expire(db):
        db.execute("""UPDATE trials SET state='failed',code='interrupted',finished=?
                      WHERE state IN ('preparing','running','validating') AND expires<=?""",
                   (now(), int(time.time())))

    def start(self, tool, group, checks, before, shown):
        require(tool in cli.TOOLS and group in CASES)
        require(not cli.network_locked(), code="network_restricted")
        require(not cli.overrides(tool), code="account_blocked")
        attest(checks)
        percentage(before, True)
        files, req, prompt = packet(group)
        sig = fingerprint(files, req["change"])
        require(sig == shown, code="stale")
        key = req["requestId"]
        with self.ai.lock:
            probe = self.ai.probes.get(tool, {})
            require(probe.get("status") == "preflight_only" and not probe.get("networkRestricted")
                    and probe.get("signature") and probe.get("optionsVerified"), code="account_blocked")
            require(not self.ai.threads and not self.ai.closed, code="in_progress")
            version = probe["version"]
            with self.ws.db() as db:
                self._expire(db)
                require(not one(db, """SELECT 1 FROM trials WHERE tool=? AND
                    ((scenario=? AND requests>0) OR state IN ('preparing','running','validating'))""",
                                (tool, group), needed=False), "이미 예약하거나 요청한 독립 분석입니다.", "in_progress")
                require(not one(db, """SELECT 1 FROM trials WHERE tool=? AND requests>0
                    AND balance<>'unchanged'""", (tool,), needed=False), code="billing_unverified")
                db.execute("""INSERT INTO trials(id,tool,scenario,fingerprint,revision,version,state,started,
                            before_pct,scope,expires) VALUES(?,?,?,?,?,?,'preparing',?,?,?,?)""",
                           (key, tool, group, sig, revision(), version, now(), before, dumps(req), int(time.time()+360)))
            self.ai._pause_provider(tool)
            permit = cli.Permit(tool, req["projectId"], time.monotonic()+120, version)
            self.ai._spawn(self._run, tool, group, files, req, prompt, permit)
        return {"id": key}

    def _run(self, tool, group, files, req, prompt, permit):
        start = time.monotonic()
        key = req["requestId"]
        state, code, issue, payload = "failed", "", "", None

        def sent():
            with self.ws.db() as db:
                saved = one(db, "SELECT * FROM trials WHERE id=?", (key,))
                require(saved["state"] == "preparing" and saved["requests"] == 0, code="in_progress")
                require(not self.ai.closed and fingerprint(*trial_inputs(group)) == saved["fingerprint"]
                        and revision() == saved["revision"], code="stale")
                db.execute("UPDATE trials SET state='running',requests=1,sent=? WHERE id=?", (now(), key))

        try:
            with self.ai.lanes[tool]:
                raw = cli.invoke(tool, req["projectId"], self.ai.root, permit, prompt, protocol(), sent)
            with self.ws.db() as db:
                db.execute("UPDATE trials SET state='validating',received=1 WHERE id=? AND requests=1", (key,))
                saved = one(db, "SELECT * FROM trials WHERE id=?", (key,))
            require(saved["received"] and fingerprint(*trial_inputs(group)) == saved["fingerprint"]
                    and revision() == saved["revision"], code="stale")
            final = validate(req, raw, files)
            payload = dumps({"original": raw, "validated": final})
            state = "verified"
            self.fresh[key] = time.monotonic()+600
        except Problem as exc:
            code = exc.code
            if exc.code == "evidence_validation_failed":
                issue = exc.detail
        except Exception:
            code = "cli_failed"
        finally:
            with self.ws.db() as db:
                db.execute("""UPDATE trials SET state=?,finished=?,elapsed=?,code=?,issue=?,payload=?
                    WHERE id=? AND state IN ('running','preparing','validating')""",
                           (state, now(), round((time.monotonic()-start)*1000), code, issue, payload, key))

    def confirm(self, key, balance, after):
        require(type(key) is str and balance in ("unchanged", "changed", "unknown"))
        if balance == "unchanged":
            percentage(after)
        else:
            after = None
        with self.ai.lock:
            with self.ws.db() as db:
                row = one(db, "SELECT * FROM trials WHERE id=?", (key,))
                require(row["requests"] and row["state"] in ("verified", "failed")
                        and row["balance"] in ("unverified", "unknown"), code="stale")
                db.execute("UPDATE trials SET after_pct=?,balance=?,confirmed=? WHERE id=?",
                           (after, balance, now(), key))
            t = row["tool"]
            self.ai._pause_provider(t)
            expiry = self.fresh.get(key, 0)
            if (balance == "unchanged" and after and row["state"] == "verified"
                    and expiry > time.monotonic() and row["revision"] == revision()
                    and self.ai.probes.get(t, {}).get("version") == row["version"]
                    and not cli.network_locked() and not cli.overrides(t)):
                self.ai.demos["trial", t] = dict(state="confirmed", requests=1, at=row["finished"],
                    version=row["version"], until=expiry, creditChange="none_observed_by_user",
                    independent=True)
        return {"ok": True}
