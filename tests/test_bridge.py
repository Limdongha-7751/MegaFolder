"""An in-process fake transport exercises the queue. All subprocesses are forbidden."""
import threading
import time
from unittest.mock import patch

from megafolder import bridge, cli, contracts
from megafolder.safety import Problem, strict_json
from megafolder.workspace import INBOX, Workspace
from tests.common import LocalCase


class Pipeline(LocalCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("offline fixture only")))
        self.transport = self.enterContext(patch.object(cli, "invoke", side_effect=self.reply))
        self.smoke = self.enterContext(patch.object(bridge, "smoke", side_effect=self.rehearse))
        self.offline = self.enterContext(patch.object(cli, "network_locked", return_value=False))
        self.enterContext(patch.object(cli, "overrides", return_value=False))
        self.a = bridge.Bridge(self.w)
        self.ack = dict.fromkeys(bridge.ASSURANCES, True)
        self.a.probes = {t: {"status": "preflight_only", "version": "fake"} for t in cli.TOOLS}
        self.trace = []
        self.uncertain = False
        self.inject = None
        self.addCleanup(self.join)

    def join(self):
        with self.a.lock:
            workers = list(self.a.threads)
        for t in workers:
            t.join(timeout=10)
            self.assertFalse(t.is_alive())

    @staticmethod
    def rehearse(tool, root, permit, started):
        started()
        return {"fake": True}

    def reply(self, tool, pid, root, permit, payload, schema, started):
        started()
        req = strict_json(payload.split("--- DATA JSON ---\n", 1)[-1])
        kind = next(k for k, field in contracts.KEY.items() if field in schema["properties"])
        self.trace.append((kind, tool, req))
        if self.inject:
            self.inject(kind, tool, req)
        docs = req["files"]
        def cite(i):
            d = docs[i]
            return dict(id=d["id"], versionId=d["versionId"], quote=d["text"][:50])
        def row(i):
            x = {**cite(i), "reason": "테스트 응답"}
            if kind == "classify":
                return dict(**x, targetId=req["candidates"][0]["id"])
            return dict(**x, state="검토" if self.uncertain and tool == "codex" else "유지", suggestion="",
                        question="대상이 맞나요?" if self.uncertain else "", evidence=[])
        if kind == "discovery":
            rows = [] if len(docs) < 2 else [dict(fromId=docs[0]["id"], toId=docs[1]["id"],
                type="참조", fromQuote=cite(0)["quote"], toQuote=cite(1)["quote"],
                reason="공통 자료", uncertain=self.uncertain)]
        else:
            rows = [row(i) for i in range(len(docs))]
        return contracts.envelope(req, kind, rows)

    def enable(self, tool="codex", *, future=False, choices=None, repeat=False):
        if not repeat:
            self.a.rehearsal(self.pid, tool, self.ack)
            self.join()
        vids = [f["versionId"] for f in self.state()["files"] if f["allowAI"]]
        self.a.enable(self.pid, self.rev(), tool, self.ack, "unchanged", vids, choices or [], future)
        self.join()

    def prepare(self, cross=False, change=True):
        self.w.edit_project(self.pid, self.rev(), "시간표", "", "", cross=cross)
        self.save("아침 행사", "오전.txt", allowAI=True)
        self.save("저녁 행사", "오후.md", allowAI=True)
        self.save("미허용 내용", "제외.md")
        self.save("자체 기록", "내부.md", private=True, allowAI=True)
        if change:
            self.w.change(self.pid, "행사 일정 연기", self.rev())

    def job(self):
        return self.state(origin="ai")["jobs"][0]

    def test_guard_incomplete_each_condition(self):
        for k in bridge.ASSURANCES:
            self.reject("billing_unverified", self.a.rehearsal, self.pid, "codex", {**self.ack, k: 1})
        self.offline.return_value = True
        self.reject("network_restricted", self.a.rehearsal, self.pid, "codex", self.ack)
        self.smoke.assert_not_called()
        self.transport.assert_not_called()

    def test_scope_before_verification_fails_closed(self):
        v = self.save("기준 자료", allowAI=True)
        self.reject("verification_required", self.a.enable, self.pid, self.rev(), "codex", self.ack,
                    "unchanged", [v], [])
        self.reject("scope_required", self.a.enable, self.pid, self.rev(), "codex", self.ack, "unchanged", [], [])
        self.reject("billing_unverified", self.a.enable, self.pid, self.rev(), "codex", self.ack, "", [v], [])
        self.transport.assert_not_called()

    def test_approved_subset_two_stages_and_distinct_requests(self):
        self.prepare()
        self.enable()
        self.assertEqual([r[:2] for r in self.trace], [("discovery", "codex"), ("impact", "codex")])
        first, second = (r[2] for r in self.trace)
        self.assertNotIn("change", first)
        self.assertNotEqual(first["requestId"], second["requestId"])
        self.assertEqual(len(second["relations"]), 1)
        for _, _, request in self.trace:
            self.assertEqual(len(request["files"]), 2)
            self.assertNotIn("미허용 내용", str(request))
            self.assertNotIn("자체 기록", str(request))
        self.assertEqual((self.job()["state"], self.job()["requests"]), ("complete", 2))
        self.assertEqual([f["state"] for f in self.state(origin="ai")["files"]], ["유지", "유지", "미검사", "미검사"])
        self.a.resume(self.pid)
        self.join()
        self.assertEqual(self.transport.call_count, 2)

    def test_claude_primary_independent_no_secondary(self):
        self.prepare()
        self.w.edit_project(self.pid, self.rev(), "시간표", "", "", "claude", True)
        self.uncertain = True
        self.enable("claude")
        self.assertEqual([t for _, t, _ in self.trace], ["claude", "claude"])
        self.assertEqual(self.job()["state"], "review")
        self.assertEqual(self.job()["secondary"], 0)

    def test_secondary_only_if_ambiguous_and_authorized(self):
        self.prepare(cross=True)
        self.enable("claude")
        self.assertFalse(self.trace)
        self.enable()
        self.assertEqual(self.job()["secondary"], 0)
        self.uncertain = True
        self.w.change(self.pid, "새 행사 시간", self.rev())
        self.a.resume(self.pid, explicit=False)
        self.join()
        self.assertEqual(self.job()["state"], "review")
        self.assertEqual(self.job()["secondary"], 2)
        row = self.state(origin="ai")["files"][0]["impact"]
        self.assertEqual(row["state"], "검토")
        self.assertEqual(row["opinions"]["claude"]["state"], "유지")

    def test_optional_provider_failure_never_fakes_agreement(self):
        self.prepare(cross=True)
        self.uncertain = True
        self.enable("claude")
        def unavailable(kind, tool, req):
            if tool == "claude":
                raise Problem("usage_limit_reached")
        self.inject = unavailable
        self.enable()
        j = self.job()
        self.assertEqual((j["state"], j["validation"], j["secondary"]), ("review", "primary_only", 1))
        self.assertEqual(j["code"], "usage_limit_reached")
        self.assertEqual(self.a.status(self.pid)["enabled"], ["codex"])
        self.assertNotIn("opinions", self.state(origin="ai")["files"][0]["impact"])

    def test_new_scope_requires_manual_approval(self):
        self.prepare()
        self.enable()
        self.save("내일 일정", "신규.md", allowAI=True)
        self.a.resume(self.pid, False)
        self.assertEqual(self.job()["code"], "scope_required")
        self.assertEqual(self.job()["requests"], 0)
        self.enable(repeat=True)
        self.assertEqual(self.smoke.call_count, 1)
        self.assertEqual(len(self.trace[-1][2]["files"]), 3)

    def test_future_opt_in_still_excludes_unchecked_and_private(self):
        self.prepare(change=False)
        self.enable(future=True)
        self.save("신규 승인", "다음.md", allowAI=True)
        self.save("승인 없음", "아직.md")
        self.a.resume(self.pid, False)
        self.join()
        self.assertEqual(len(self.trace[-1][2]["files"]), 3)
        self.assertNotIn("승인 없음", str(self.trace))
        self.assertNotIn("내부.md", str(self.trace))

    def test_after_restart_permissions_lost_waiting_preserved(self):
        self.prepare()
        self.enable()
        self.save("변경사항", "다음.md", allowAI=True)
        other = bridge.Bridge(Workspace(self.root))
        self.assertFalse(other.status(self.pid)["enabled"])
        other.resume(self.pid)
        self.assertEqual((self.job()["state"], self.job()["code"]), ("waiting", "billing_unverified"))

    def test_primary_limit_never_autoretries(self):
        self.prepare(cross=True)
        self.enable("claude")
        self.transport.side_effect = Problem("usage_limit_reached")
        self.enable()
        self.assertEqual(self.job()["state"], "limit")
        self.a.resume(self.pid, False)
        self.join()
        self.assertEqual(self.transport.call_count, 1)
        self.assertEqual(self.job()["secondary"], 0)
        self.assertNotIn("codex", self.a.status(self.pid)["enabled"])

    def test_bad_citation_never_committed(self):
        self.prepare()
        def corrupt(kind, tool, req):
            if kind == "impact":
                req["files"][0]["text"] = "없는 원문"
        self.inject = corrupt
        self.enable()
        self.assertEqual(self.job()["code"], "evidence_validation_failed")
        self.assertTrue(all(not f["impact"] for f in self.state(origin="ai")["files"]))

    def test_version_change_while_running_discards_stale_response(self):
        self.prepare()
        def update(kind, tool, req):
            self.save("바뀐 아침 행사", "오전.txt")
        self.inject = update
        self.enable()
        s = self.state(origin="ai")
        self.assertFalse(s["links"])
        self.assertEqual(s["jobs"][1]["state"], "stale")
        self.assertEqual(self.transport.call_count, 1)

    def test_disable_during_request_invalidates_approval(self):
        self.prepare()
        self.inject = lambda *_: self.a.disable(self.pid)
        self.enable()
        self.assertFalse(self.state(origin="ai")["links"])
        self.assertEqual(self.job()["code"], "billing_unverified")
        self.assertEqual(len(self.trace), 1)

    def test_classification_only_inbox_and_selected_names(self):
        target = self.pid
        self.save("다른 프로젝트 원문", "이전.md")
        self.w.create("제외한 이름")
        self.pid = INBOX
        self.save("분류 대기 본문", allowAI=True)
        self.enable(choices=[target])
        self.assertEqual(len(self.trace), 1)
        self.assertEqual(self.trace[0][0], "classify")
        self.assertNotIn("다른 프로젝트 원문", str(self.trace))
        self.assertNotIn("제외한 이름", str(self.trace))
        self.assertEqual(self.state(origin="ai")["recommendations"][0]["targetId"], target)

    def test_duplicate_resume_preserves_single_worker(self):
        self.prepare(change=False)
        self.enable()
        self.w.change(self.pid, "추가 변경", self.rev())
        gate = threading.Event()
        self.inject = lambda *_: gate.wait(4)
        try:
            for _ in range(5):
                self.a.resume(self.pid)
        finally:
            gate.set()
        self.join()
        self.assertEqual(self.job()["requests"], 2)

    def test_expiration_stops_deferred_work(self):
        self.prepare()
        self.enable()
        self.w.change(self.pid, "다음 변경", self.rev())
        with patch.object(time, "monotonic", return_value=time.monotonic()+1000):
            self.assertFalse(self.a.status(self.pid)["enabled"])
            self.a.resume(self.pid)
            self.assertEqual(self.job()["code"], "billing_unverified")
        self.assertEqual(self.job()["requests"], 0)
