"""Integration tests with a closed subprocess boundary. Never evidence of paid or live usage."""
from __future__ import annotations

from unittest import TestCase
import json

from app import Application
from tests import test_bridge as transport, test_trials as experiment
from megafolder import postcheck, trials
from megafolder.safety import Problem, dumps
from tools.transfer import target_in_proposal, verify_seals
from tools.challenge import verify as verify_fresh
from tools.receipts import describe


def create_case(test, cls):
    ctx = cls()
    ctx.setUp()
    test.addCleanup(ctx.doCleanups)
    return ctx


class QueueBoundary(TestCase):
    def setUp(self):
        self.x = create_case(self, transport.Pipeline)

    def test_secondary_has_no_primary_answer_and_ui_retains_both(self):
        x = self.x
        x.prepare(cross=True)
        x.uncertain = True
        x.enable("claude")
        x.enable()
        prim = next(p for k,t,p in x.trace if k=="impact" and t=="codex")
        second = next(p for k,t,p in x.trace if k=="impact" and t=="claude")
        self.assertTrue(prim["relations"])
        self.assertEqual(second["relations"],[])
        self.assertNotIn("테스트 응답", dumps(second))
        self.assertEqual(second["files"],prim["files"])
        self.assertNotEqual(second["requestId"],prim["requestId"])
        self.assertEqual(set(second),{"projectId","requestId","versions","files","change","relations"})
        for f in x.state()["files"]:
            if f["allowAI"]:
                self.assertEqual(set(f["opinions"]),{"local","ai","codex","claude"})
                self.assertEqual(f["opinions"]["codex"]["state"],"검토")
                self.assertEqual(f["opinions"]["claude"]["state"],"유지")
                self.assertEqual(f["opinions"]["ai"]["state"],"검토")
            else:
                self.assertNotIn("codex",f["opinions"])

    def test_cached_when_metadata_only_changes(self):
        x = self.x
        x.prepare()
        x.enable()
        self.assertEqual([r["cache"] for r in x.job()["receipts"]], [0,0])
        x.w.edit_project(x.pid,x.rev(),"새로운 제목","같은 원문","")
        x.a.resume(x.pid)
        x.join()
        self.assertEqual((x.job()["state"],x.job()["requests"]),("complete",0))
        self.assertEqual([r["cache"] for r in x.job()["receipts"]], [1,1])
        self.assertEqual(len(x.trace),2)

    def test_modified_file_cannot_reuse_previous_verdict(self):
        x = self.x
        x.prepare()
        x.enable(future=True)
        x.save("아침 행사 시간 확정", "오전.txt", allowAI=True)
        self.assertTrue(all(f["impact"] is None for f in x.state(origin="ai")["files"]))
        x.a.resume(x.pid)
        x.join()
        self.assertEqual(len(x.trace),4)
        self.assertEqual([r["cache"] for r in x.job()["receipts"]],[0,0])
        self.assertNotEqual(x.trace[1][2]["versions"], x.trace[3][2]["versions"])

    def test_undelivered_reply_not_replayed_on_resume(self):
        x = self.x
        x.prepare()
        def unknown(*args):
            args[-1]()
            raise Problem("timeout")
        x.transport.side_effect=unknown
        x.enable()
        self.assertEqual((x.job()["state"],x.job()["code"],x.job()["requests"]),("failed","timeout",1))
        x.a.resume(x.pid)
        x.a.resume(x.pid,explicit=False)
        x.join()
        self.assertEqual(x.transport.call_count,1)
        self.assertEqual(x.job()["code"],"timeout")

    def test_unrelated_selected_document_in_scope(self):
        x = self.x
        x.prepare()
        x.save("볼링 공의 지름은 그대로 둔다.","물품.txt",allowAI=True)
        x.enable()
        for _,_,req in x.trace:
            self.assertEqual(len(req["files"]),3)
            self.assertIn("볼링 공",dumps(req))
            self.assertNotIn("자체 기록",dumps(req))


class LedgerAndView(TestCase):
    def setUp(self):
        self.x = create_case(self, experiment.Trials)

    def test_no_legacy_round_trip_on_current_application(self):
        x = self.x
        x.reject("verification_required",x.ai.rehearsal,x.pid,"codex",x.ack)
        x.transport.assert_not_called()

    def test_record_maps_to_exact_demo_without_changing_history_or_live_results(self):
        x = self.x
        x.go()
        view = x.load_case("D")
        before = x.state(origin="ai")
        x.book.attach_comparison(view)
        self.assertEqual(view["experiment"]["providers"],["codex"])
        for f in view["files"]:
            self.assertEqual(set(f["trialOpinions"]),{"codex","ai"})
            self.assertEqual(f["trialOpinions"]["codex"]["versionId"],f["versionId"])
            self.assertNotIn("codex",f["opinions"])
        self.assertEqual(x.state(origin="ai"),before)
        self.assertEqual(x.transport.call_count,1)

    def test_an_edit_or_other_change_hides_old_independent_evidence(self):
        x = self.x
        x.go()
        x.load_case("D")
        x.w.change(x.pid,"새 편집 요청",x.rev())
        view=x.state()
        x.book.attach_comparison(view)
        self.assertNotIn("experiment",view)
        x.w.change(x.pid,view["project"]["draft"],x.rev())
        x.save("이 내용은 최신 버전입니다.",view["files"][0]["name"])
        view=x.state()
        x.book.attach_comparison(view)
        self.assertNotIn("experiment",view)
        self.assertFalse(any(f.get("trialOpinions") for f in view["files"]))

    def test_unrelated_project_with_same_text_does_not_inherit_proof(self):
        x=self.x
        x.go()
        docs,change=trials.trial_inputs("D")
        x.w.save(x.pid,docs,x.rev())
        x.w.change(x.pid,change,x.rev())
        view=x.state()
        x.book.attach_comparison(view)
        self.assertNotIn("experiment",view)
        with x.w.db(False) as db:
            self.assertTrue(trials.already_tested(db,"codex",docs,change))
            self.assertFalse(trials.already_tested(db,"claude",docs,change))

    def test_privacy_studio_does_not_leak_accounts_or_costs(self):
        x=self.x
        record=x.go()
        x.book.confirm(record["id"],"unchanged",71)
        view = x.book.status(x.w.path)
        self.assertTrue(view["recording"])
        self.assertEqual(view["cases"]["D"]["comparison"]["measured"],["codex"])
        record=view["history"][0]
        for key in ("before_pct","after_pct","confirmed","balance","version","sent","expires"):
            self.assertNotIn(key,record)
        self.assertNotIn("eligible",view["cases"]["D"]["comparison"])

    def test_after_restart_requires_login_check_and_new_budget_attestation(self):
        x=self.x
        a=x.go()
        self.assertEqual(x.book.reusable(),{})
        x.book.confirm(a["id"],"unchanged",67)
        x.ai.demos.clear()
        c=trials.TrialBook(x.ai)
        self.assertEqual(list(c.reusable()),["codex"])
        x.reject("billing_unverified",c.reauthorize,"codex",{},"unchanged")
        x.reject("billing_unverified",c.reauthorize,"codex",x.ack,"unknown")
        old=x.ai.probes.pop("codex")
        self.assertFalse(c.reusable())
        x.ai.probes["codex"]={**old,"version":"changed"}
        self.assertFalse(c.reusable())
        x.ai.probes["codex"]=old
        c.reauthorize("codex",x.ack,"unchanged")
        self.assertFalse(x.ai.permits)
        self.assertEqual(x.transport.call_count,1)

    def test_provider_failure_cannot_masquerade_as_success(self):
        x=self.x
        def fails(*args):
            args[-1]()
            raise Problem("usage_limit_reached")
        x.transport.side_effect=fails
        a=x.go()
        self.assertEqual((a["code"],a["received"],a["requests"]),("usage_limit_reached",0,1))
        x.book.confirm(a["id"],"unchanged",0)
        self.assertFalse(x.book.reusable())
        self.assertFalse(x.book.status()["cases"]["D"]["comparison"]["measured"])
        x.reject("in_progress",x.go)
        self.assertEqual(x.transport.call_count,1)

    def test_studio_routes_fail_closed(self):
        x=self.x
        a=Application.__new__(Application)
        a.studio=True
        a.ai=x.ai
        a.ws=x.w
        for op in ("trial_start","trial_balance","check","enable","resume","rehearsal"):
            x.reject("studio_readonly",a.dispatch,op,{})
        x.transport.assert_not_called()

    def test_report_without_db_never_launches_an_experiment(self):
        x=self.x
        absent=x.root/"absent.sqlite3"
        self.assertIn("저장소가 없습니다",describe(absent)[0])
        self.assertFalse(absent.exists())
        x.transport.assert_not_called()

    def test_summary_no_raw_response_no_identifiers_no_extra_calls(self):
        x=self.x
        a=x.go("claude","E")
        x.book.confirm(a["id"],"unchanged",64)
        report="\n".join(describe(x.w.path))
        self.assertIn("JSON 수신 1건",report)
        self.assertIn("76% → 64%",report)
        self.assertIn("간접 대상",report)
        self.assertNotIn("통신 대역",report)
        self.assertNotIn(a["id"],report)
        self.assertNotIn(str(x.root),report)
        self.assertEqual(x.transport.call_count,1)

    def test_studio_uses_empty_workspace_and_only_reads_trial_data(self):
        x=self.x
        x.save("개인 원문 대역", "개인.txt", private=True)
        a=x.go()
        x.book.confirm(a["id"],"unchanged",72)
        original=x.w.path.read_bytes()
        studio=Application(x.root,studio=True)
        path=studio.ws.path
        self.assertEqual(path.parent.parent,x.root/"studio")
        try:
            pid=studio.dispatch("demo",{"group":"D"})["pid"]
            state=studio.dispatch("state",{"pid":pid})
            self.assertTrue(state["studio"])
            self.assertNotIn("개인.txt",dumps(state))
            studio.dispatch("change",dict(pid=pid,rev=state["project"]["rev"],text=state["project"]["draft"]))
            result=studio.dispatch("state",{"pid":pid,"origin":"ai"})
            self.assertTrue(result["experiment"]["stored"])
            self.assertTrue(all(f["state"]=="미검사" for f in result["files"]))
            self.assertTrue(all(f["trialOpinions"] for f in result["files"]))
            records=studio.dispatch("trials",{})
            self.assertEqual(records["cases"]["D"]["comparison"]["measured"],["codex"])
            self.assertNotIn("before_pct",dumps(records))
            self.assertNotIn("개인 원문 대역",dumps(records))
            self.assertEqual(x.w.path.read_bytes(),original)
            self.assertEqual(x.transport.call_count,1)
        finally:
            path.unlink(missing_ok=True)
            path.parent.rmdir()
            path.parent.parent.rmdir()

    def test_invalid_scope_does_not_appear_as_project_evidence(self):
        x=self.x
        record=x.go()
        with x.w.db() as db:
            source=json.loads(record["scope"])
            source["files"][0]["name"]="not-in-this-sample.txt"
            db.execute("UPDATE trials SET scope=? WHERE id=?",(dumps(source),record["id"]))
        view=x.load_case("D")
        x.book.attach_comparison(view)
        self.assertNotIn("experiment",view)
        self.assertFalse(x.book.reusable())


class ProgramVerification(TestCase):
    def test_equations(self):
        for eq in ("3 × 13 + 1 = 40","108 – 5","80 − 3 × 9 = 53","0.2 + 0.1 = 0.3","10,000 / 5 = 2,000"):
            self.assertTrue(postcheck.valid_math(eq))
        for eq in ("26 - 9 = 11","8 ÷ 0 = 0","2 + 4 × 5 = 30","5.3 * 4 = 21.4"):
            self.assertFalse(postcheck.valid_math(eq))

    def test_identifier_digit_is_not_a_quantity(self):
        c=dict(id="r",left="13",operator="+",right="1",result="14")
        r=dict(id="r",state="수정",quote="식별자 BX13",evidence=[],reason="합계")
        self.assertEqual(trials.review_paths([r],[],[c],"1개 추가")[0]["state"],"검토")
        self.assertEqual(trials.review_paths([dict(r,quote="13개")],[],[c],"1개 추가")[0]["state"],"수정")

    def test_second_opinion_only_on_a_reason(self):
        r=dict(id="u",state="수정",evidence=[],quote="거리 13미터",suggestion="13 → 17",reason="안내")
        items=[r]
        self.assertFalse(postcheck.needs_second("impact",items,items,[],items))
        self.assertTrue(postcheck.needs_second("impact",items,items,[],[dict(r,suggestion="13 → 22")]))
        bad=postcheck.inspect_impact([dict(r,reason="12 + 4 = 17")],[],items,"")
        self.assertEqual(bad[0]["state"],"검토")

    def test_correct_value_requires_the_new_target(self):
        self.assertFalse(target_in_proposal("18,000 → 19,000","18000"))
        self.assertFalse(target_in_proposal("17 → 175","75"))
        self.assertFalse(target_in_proposal("Q8=7 → Q8=88","Q8=8"))
        self.assertTrue(target_in_proposal("13,600 → 15,300원","15300"))
        self.assertTrue(target_in_proposal("정오 → 열두 시","12시|열두 시"))

    def test_evaluation_inputs_and_engine_still_sealed(self):
        verify_seals()
        verify_fresh()
