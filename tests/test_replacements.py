"""Offline regression for numerical edits and durable trial display.

All subprocesses are excluded from the receipt tests by tests.test_trials.Trials.
"""
from unittest import TestCase
import json
from copy import deepcopy
from megafolder import postcheck as checks
from megafolder.safety import dumps
from tests import test_trials as isolated
from tests.test_integration11 import create_case


def item(text):
    return dict(state="수정", suggestion=text, quote="현행 기록의 값", reason="변경 내용",
                id="b", versionId="vb", evidence=[])


def check_target(local_text, proposed):
    remote=item(proposed)
    reference=item(local_text)
    before=deepcopy(remote)
    result=checks.inspect_impact([remote], [], [reference], "승인 변경")[0]
    assert remote == before
    return result


def chain(suggestion, *, last="7", old="기준은 41세다."):
    step=dict(id="b", left="48", operator="-", right="41", result=last)
    row=dict(item(suggestion), reason="두 수치의 차이를 계산합니다.",
             evidence=[dict(id="a",versionId="va",quote=old)])
    link=dict(fromId="a",toId="b",uncertain=False,type="계산")
    return checks.review_paths([row],[link],[step],"48세로 바꾼다.",strict=True)[0]


class TargetChecks(TestCase):
    def test_spelled_out_age_must_agree_with_local_value(self):
        result=check_target("나이 차 ‘네 살’ → ‘일곱 살’로 변경", "네 살을 여덟 살로 바꾼다.")
        self.assertEqual(result["state"],"검토")
        self.assertIn("verification",result)

    def test_korean_equivalent_decimal_target(self):
        self.assertEqual(check_target("열한 살 → 아홉 살", "나이 차를 9세로 줄인다.")["state"],"수정")

    def test_number_in_later_explanation_is_not_the_edit(self):
        result=check_target("12초 → 17초", "17초로 변경합니다. 유지되는 시작 시각은 4초입니다.")
        self.assertEqual(result["state"],"수정")

    def test_distractor_cannot_hide_a_wrong_value(self):
        self.assertEqual(check_target("12초 → 17초", "18초로 바꾼다. 다른 종의 길이는 17초다.")["state"],"검토")

    def test_other_fixed_person_in_entire_replacement(self):
        result=check_target("나이 차 여섯 살 → 일곱 살", "41세인 형제보다 여섯 살 많다 → 41세인 형제보다 일곱 살 많다")
        self.assertEqual(result["state"],"수정")

    def test_same_number_different_unit(self):
        self.assertEqual(check_target("14분 → 21분", "14분 → 21초")["state"],"검토")

    def test_same_number_different_entry(self):
        self.assertEqual(check_target("‘MX-642=7’ → ‘MX-642=13’", "AB80=13")["state"],"검토")

    def test_unchanged_id_and_a_quote(self):
        self.assertEqual(check_target("‘MX-642=7’ → ‘MX-642=13’", "‘MX-642=13’으로 조정")["state"],"수정")

    def test_compare_entire_clock_not_only_minutes(self):
        self.assertEqual(check_target("16시 40분 → 17시 50분","18시 50분")["state"],"검토")
        self.assertEqual(check_target("16시 40분 → 17시 50분","17:50")["state"],"수정")

    def test_two_explicit_targets_are_ambiguous(self):
        self.assertEqual(check_target("14원 → 20원","14원 → 20원, 16원 → 23원")["state"],"검토")

    def test_identifiers_cannot_substitute_for_a_quantity(self):
        self.assertEqual(check_target("70초 → 38초","새 코드 PX38을 참고")["state"],"검토")

    def test_money_and_thousands_separator(self):
        self.assertEqual(check_target("7,100원 → 9,900원", "9900원으로 수정")["state"],"수정")

    def test_correct_calculation_but_wrong_proposal(self):
        self.assertEqual(chain("네 살 → 여덟 살")["state"],"검토")
        self.assertEqual(chain("네 살 → 일곱 살")["state"],"수정")

    def test_missing_calculated_value_or_unclear_target(self):
        self.assertEqual(chain("변경 사항을 반영한다.")["state"],"검토")
        self.assertEqual(chain("일곱 살 또는 여덟 살")["state"],"검토")

    def test_multiple_steps_require_last_value_not_an_intermediate_one(self):
        steps=[dict(id="b",left="4",operator="*",right="6",result="24"),
               dict(id="b",left="24",operator="+",right="7",result="31")]
        def analyze(val):
            row=dict(item(val),quote="6장씩 나누고 7장을 더한다.")
            return checks.review_paths([row],[],steps,"4명으로 변경",strict=True)[0]
        self.assertEqual(analyze("31장으로 조정")["state"],"수정")
        self.assertEqual(analyze("24장으로 조정")["state"],"검토")

    def test_conditional_review_can_see_a_spelled_out_mismatch(self):
        a=item("열두 살")
        b=item("열네 살")
        inspected=checks.inspect_impact([a],[],[b],"")
        self.assertTrue(checks.needs_second("impact",[a],inspected,[],[b]))

    def test_spelled_out_input_has_a_numeric_value(self):
        row=dict(item("21벌로 변경"),quote="한 사람당 세 벌을 배분한다.")
        step=dict(id="b",left="7",operator="*",right="3",result="21")
        self.assertEqual(checks.review_paths([row],[],[step],"7명으로 변경",strict=True)[0]["state"],"수정")


class ReceiptChecks(TestCase):
    def setUp(self):
        self.x=create_case(self,isolated.Trials)
        self.record=self.x.go()

    def test_recheck_retains_raw_and_does_not_write_or_send_again(self):
        book=self.x.book
        altered=deepcopy(self.record["payload"])
        altered["validated"][0]["reason"]="검증 결과 복사본만 변형"
        with self.x.w.db() as db:
            db.execute("UPDATE trials SET payload=? WHERE id=?",(dumps(altered),self.record["id"]))
        v=book.status()["history"][0]
        self.assertEqual(v["payload"]["original"],altered["original"])
        self.assertNotEqual(v["payload"]["validated"],altered["validated"])
        with self.x.w.db(False) as db:
            saved=db.execute("SELECT payload FROM trials WHERE id=?",(self.record["id"],)).fetchone()[0]
        self.assertEqual(json.loads(saved),altered)
        self.assertEqual(self.x.transport.call_count,1)

    def test_recording_rejects_out_of_scope_metadata(self):
        req=json.loads(self.record["scope"])
        req["other"]="This field is not in the approved request."
        with self.x.w.db() as db:
            db.execute("UPDATE trials SET scope=? WHERE id=?",(dumps(req),self.record["id"]))
        view=self.x.book.status(self.x.w.path)
        self.assertEqual(view["history"][0]["scope"],"{}")
        self.assertIsNone(view["history"][0]["payload"])
        self.assertEqual(view["history"][0]["state"],"failed")
        self.assertNotIn(req["other"],dumps(view))
        self.assertFalse(view["cases"]["D"]["comparison"]["measured"])
        self.assertEqual(self.x.transport.call_count,1)

    def test_no_showing_or_replaying_a_stale_payload(self):
        with self.x.w.db() as db:
            db.execute("UPDATE trials SET revision='old' WHERE id=?",(self.record["id"],))
        record=self.x.book.status()["history"][0]
        self.assertIsNone(record["payload"])
        self.assertFalse(record["current"])
        self.assertEqual(record["requests"],1)
        self.assertEqual(self.x.transport.call_count,1)
