"""The subprocess boundary is always unavailable here. No connection or allowance is consumed."""
from unittest.mock import patch
import time
from megafolder import bridge, cli, contracts, trials
from megafolder.safety import Problem, strict_json
from tests.common import LocalCase


class Trials(LocalCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("offline test")))
        self.offline = self.enterContext(patch.object(cli, "network_locked", return_value=False))
        self.blocked = self.enterContext(patch.object(cli, "overrides", return_value=False))
        self.transport = self.enterContext(patch.object(cli, "invoke", side_effect=self.reply))
        self.ai = bridge.Bridge(self.w)
        self.ai.probes = {t: dict(status="preflight_only", version="test", signature=True,
                                 optionsVerified=True, networkRestricted=False) for t in cli.TOOLS}
        self.book = trials.TrialBook(self.ai)
        self.ack = dict.fromkeys(bridge.ASSURANCES, True)
        self.addCleanup(self.join)

    def join(self):
        with self.ai.lock:
            workers = list(self.ai.threads)
        for t in workers:
            t.join(timeout=5)
            self.assertFalse(t.is_alive())

    @staticmethod
    def reply(tool, pid, root, permit, prompt, schema, started):
        started()
        req = strict_json(prompt.split("--- DATA JSON ---\n", 1)[1])
        rows = [dict(id=d["id"], versionId=d["versionId"], quote=d["text"][:18],
                     reason="통신 대역 테스트", suggestion="", question="", evidence=[], state="유지")
                for d in req["files"]]
        return dict(contracts.envelope(req, "impact", rows), relations=[], calculations=[])

    def go(self, tool="codex", case="D", before=76, checks=None):
        sig = self.book.status()["cases"][case]["fingerprint"]
        self.book.start(tool, case, checks if checks is not None else self.ack, before, sig)
        self.join()
        return self.book.status()["history"][0]

    def test_one_request_no_answers_or_model_context(self):
        a = self.go()
        self.assertEqual((a["requests"], a["received"], a["state"]), (1, 1, "verified"))
        self.assertEqual(self.ai.status(self.pid)["demos"], {})
        self.book.confirm(a["id"], "unchanged", 75)
        self.assertEqual(set(self.ai.status(self.pid)["demos"]), {"codex"})
        b = self.go("claude")
        self.assertNotEqual(a["id"], b["id"])
        self.assertEqual(self.transport.call_count, 2)
        for call in self.transport.call_args_list:
            payload = call.args[4]
            parts = payload.split("--- DATA JSON ---\n")
            self.assertEqual(len(parts), 2)
            self.assertNotIn("통신 대역", payload)
            self.assertNotIn("fixtures", payload)
            self.assertEqual(set(strict_json(parts[1])), {"files","requestId","projectId","versions","change"})
            self.assertEqual(len(strict_json(parts[1])["files"]),4)

    def test_reject_duplicate_even_after_restart(self):
        a = self.go()
        self.book.confirm(a["id"], "unchanged", 75)
        self.book = trials.TrialBook(self.ai)
        self.assertFalse(self.book.status()["history"][0]["fresh"])
        self.reject("in_progress", self.go)
        self.assertEqual(self.transport.call_count, 1)

    def test_fail_closed(self):
        for k in self.ack:
            self.reject("billing_unverified", self.go, checks={**self.ack, k:1})
        for pct in (0, True, 101, -1, 2.5, None):
            self.reject("billing_unverified", self.go, before=pct)
        self.reject("stale", self.book.start, "codex", "D", self.ack, 11, "old")
        self.offline.return_value = True
        self.reject("network_restricted", self.go)
        self.offline.return_value = False
        self.blocked.return_value = True
        self.reject("account_blocked", self.go)
        self.transport.assert_not_called()

    def test_hold_one_provider(self):
        a = self.go()
        self.book.confirm(a["id"], "unknown", None)
        self.reject("billing_unverified", self.go, case="E")
        b = self.go("claude", "E")
        self.book.confirm(b["id"], "changed", None)
        self.reject("billing_unverified", self.go, "claude")
        self.book.confirm(a["id"], "unchanged", 72)
        self.assertEqual(set(self.ai.status(self.pid)["demos"]), {"codex"})
        self.assertEqual(self.go(case="E")["state"],"verified")

    def test_timeout_preserved_no_retry(self):
        def bad(*args):
            args[-1]()
            raise Problem("timeout")
        self.transport.side_effect=bad
        a=self.go()
        self.assertEqual((a["state"],a["requests"],a["received"],a["code"]),("failed",1,0,"timeout"))
        self.reject("in_progress",self.go)
        self.assertEqual(self.transport.call_count,1)

    def test_json_failure_not_approved(self):
        def bad(*args):
            r=self.reply(*args)
            r["rows"][0]["quote"]="인용에 존재하지 않는 표현"
            return r
        self.transport.side_effect=bad
        a=self.go()
        self.assertEqual((a["state"],a["requests"],a["received"],a["code"]),
                         ("failed",1,1,"evidence_validation_failed"))
        self.book.confirm(a["id"],"unchanged",79)
        self.assertEqual(self.ai.status(self.pid)["demos"],{})
        self.assertIsNone(a["payload"])

    def test_calculation_and_edges(self):
        calc=dict(id="x", left="51", operator="+", right="7",result="58")
        self.assertTrue(trials.recalculate(calc))
        for result in ("1+2","NaN","1e8","58.01"):
            self.assertFalse(trials.recalculate(dict(calc,result=result)))
        row=dict(id="x", state="수정", quote="기록은 51", reason="계산", evidence=[dict(id="y",quote="7개")])
        link=dict(fromId="x",toId="y",uncertain=False)
        self.assertEqual(trials.review_paths([row], [], [calc])[0]["state"], "검토")
        self.assertEqual(trials.review_paths([row], [link], [calc])[0]["state"], "수정")
        self.assertEqual(trials.review_paths([row], [link], [dict(calc,result="7")])[0]["state"], "검토")
        self.assertEqual(trials.review_paths([row], [link], [dict(calc,right="8", result="59")])[0]["state"], "검토")

    def test_expired_permission_not_restored(self):
        a = self.go()
        self.book.fresh[a["id"]] = time.monotonic()-1
        self.book.confirm(a["id"],"unchanged",73)
        self.assertEqual(self.ai.status(self.pid)["demos"],{})
