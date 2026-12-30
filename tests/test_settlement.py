"""Fictional allocation and net calculation checks. No hidden model state or network traffic."""
import unittest
from decimal import Decimal

from megafolder import reserve
from tests.test_reserve import make, run_case
from tests.common import LocalCase


def invoice(gross=30000,fee=700,old=8,new=5,name="밤나무 공방",code="SQ5",channel="회원 거래"):
    def payout(rate):
        return Decimal(gross)*(100-Decimal(str(rate)))/100-fee
    recorded=payout(old)
    updated=payout(new)
    docs=[
        f"‘{name}’의 {channel} 코드는 {code}이다. 직영 거래 코드는 RF7이다.",
        f"정산표\n{code} 중개 수수료 {old}%\nRF7 중개 수수료 {old}%",
        f"{name}의 {channel}는 판매가에서 중개 수수료를 공제한 뒤 검수비 {fee:,}원을 차감한다.",
        f"{name} {channel} 영수증. {gross:,}원에 팔면 정산액은 {recorded:,}원이다.",
        f"직영 거래 RF7의 공제율은 {old}%로 고정한다. 위탁 거래와 무관하다."]
    change=f"{name}의 {channel} 중개 수수료를 {old}%에서 {new}%로 바꾼다. 상품 가격과 검수비는 유지한다."
    return docs,change,f"{updated:,}원"


class Settlement(unittest.TestCase):
    def test_commission_then_fixed_deduction(self):
        for opt in ({},dict(gross=54000,fee=1100,old=14,new=20,name="가을 작업장",code="CT29",channel="특별 판매"),
                    dict(gross=27000,fee=50,old=5,new=9,name="아침 시장",code="K720",channel="주말 판매")):
            with self.subTest(case=opt):
                docs,request,new=invoice(**opt)
                rows=run_case(docs,request,shuffled=True)
                self.assertEqual(rows[1]["state"],"수정")
                self.assertEqual(rows[3]["state"],"수정")
                self.assertTrue(rows[3]["suggestion"].endswith(new))
                self.assertEqual([e["quote"] for e in rows[3]["evidence"]],docs[:3])
                self.assertEqual(rows[4]["state"],"유지")

    def test_evidence_chain_respects_manual_rejections(self):
        docs,change,_=invoice()
        for ids in [(0,1),(1,2),(2,3),(0,3)]:
            pair=["s"+str(a) for a in ids]
            row=run_case(docs,change,rejected=pair)[3]
            self.assertEqual(row["state"],"검토",ids)
            self.assertEqual(row["suggestion"],"")

    def test_no_user_approval_for_uncertain_link(self):
        docs,change,_=invoice()
        for issue in ("doubtful","removed"):
            row=run_case(docs,change,**{issue:["s1","s2"]})[3]
            self.assertEqual(row["state"],"검토")

    def test_mistyped_original_is_reviewed(self):
        docs,change,_=invoice()
        docs[3]=docs[3].replace("26,900원","26,910원")
        self.assertEqual(run_case(docs,change)[3]["state"],"검토")

    def test_no_deduction_twice(self):
        docs,change,new=invoice()
        docs[3]=docs[3].replace("26,900원",new)
        row=run_case(docs,change)[3]
        self.assertEqual(row["state"],"유지")
        self.assertFalse(row["suggestion"])

    def test_no_rounding_policy_invention(self):
        docs,change,_=invoice(gross=30225)
        self.assertEqual(run_case(docs,change)[3]["state"],"검토")

    def test_missing_schedule_or_rate_source(self):
        docs,change,_=invoice()
        for index in [0,1,2]:
            sample=docs[:index]+docs[index+1:]
            self.assertNotEqual(run_case(sample,change)[2]["state"],"수정")

    def test_homonym_amounts_do_not_mean_shared_terms(self):
        for i,old,new in [(3,"회원 거래","직영 거래"),(3,"밤나무 공방","큰밤나무 공방"),
                          (2,"밤나무 공방","큰밤나무 공방"),(1,"SQ5","Z503")]:
            docs,change,_=invoice()
            docs[i]=docs[i].replace(old,new)
            self.assertNotEqual(run_case(docs,change)[3]["state"],"수정")

    def test_two_eligible_fixed_deductions_block_edit(self):
        docs,change,_=invoice()
        docs.append(docs[2].replace("700원","900원"))
        self.assertEqual(run_case(docs,change)[3]["state"],"검토")

    def test_mixed_fees_negative_and_exceptions_do_not_trigger(self):
        for spec in ("세금 50원 별도.","부가세 포함.","할인 행사이다.","수수료 면제 가능.","수량별로 달라진다.",
                     "확인 필요.","소수점은 반올림한다.","두 건당 공제한다."):
            docs,change,_=invoice()
            docs[2]+=" "+spec
            self.assertNotEqual(run_case(docs,change)[3]["state"],"수정",spec)

    def test_order_is_not_assumed(self):
        docs,change,_=invoice()
        docs[2]="밤나무 공방의 회원 거래는 검수비 700원을 먼저 뺀 다음 남은 금액에 중개 수수료를 적용한다."
        self.assertNotEqual(run_case(docs,change)[3]["state"],"수정")

    def test_more_than_one_change_needs_review(self):
        docs,change,_=invoice()
        for other in (" 검수비도 없앤다."," 검수비가 1,000원으로 바뀐다."," 검수비도 조정한다."):
            self.assertNotEqual(run_case(docs,change.split(".")[0]+"."+other)[3]["state"],"수정",other)
        change=change.replace("바꾼다. 상품 가격과 검수비는 유지한다.","변경하면서 검수비도 없앤다.")
        self.assertNotEqual(run_case(docs,change)[3]["state"],"수정")

    def test_shared_prefix_cannot_bind_another_store(self):
        docs,change,_=invoice()
        for target in ("들밤나무 공방","밤나무 공방가","밤나무 공방 본점"):
            rows=run_case(docs,change.replace("밤나무 공방",target))
            self.assertNotEqual(rows[1]["state"],"수정")
            self.assertNotEqual(rows[3]["state"],"수정")

    def test_no_other_currency_guess_or_disguised_negative(self):
        for fee in ("7달러","-700원","700점","700원씩 두 번"):
            docs,change,_=invoice()
            docs[2]=docs[2].replace("700원",fee)
            self.assertNotEqual(run_case(docs,change)[3]["state"],"수정",fee)


class Cohorts(unittest.TestCase):
    def test_group_number_before_the_rule_is_not_a_quantity(self):
        docs,change=make(ordinal="제6조")
        for i in (1,2):
            docs[i]=docs[i].replace("제6조","6조")
        row=run_case(docs,change)[2]
        self.assertEqual(row["state"],"수정")
        self.assertEqual(row["suggestion"],"25권 → 40권")

    def test_individual_rules_inside_the_document(self):
        docs,change=make()
        for phrase,count in [("하나씩",1),("한 개씩",1),("세 개씩",3)]:
            notes=f"작은 은하 둘째 모둠에서 한 사람마다 배지를 {phrase} 지급한다. 배지 수량은 {count*7}개다."
            result=run_case([docs[0],notes],change)[1]
            self.assertEqual(result["state"],"수정")
            self.assertTrue(result["suggestion"].endswith(f"{count*12}개"))
            self.assertEqual([a["id"] for a in result["evidence"]],["s0"])

    def test_single_document_cannot_add_undeclared_reserve(self):
        docs,change=make()
        note="작은 은하 둘째 모둠에는 1명마다 공책을 두 권씩 지급한다. 공책 수량은 16권이다."
        self.assertEqual(run_case([docs[0],note],change)[1]["state"],"검토")

    def test_within_document_rejected_evidence(self):
        docs,change=make()
        note="작은 은하 둘째 모둠에는 1명마다 공책을 두 권씩 지급한다. 공책 수량은 14권이다."
        self.assertEqual(run_case([docs[0],note],change,rejected=["s0","s1"])[1]["state"],"검토")

    def test_one_per_person_is_not_input_for_different_item(self):
        docs,change=make()
        phrase="작은 은하 둘째 모둠에서 한 명마다 공책을 두 권씩 지급한다. 그림책 수량은 14권이다."
        self.assertNotEqual(run_case([docs[0],phrase],change)[1]["state"],"수정")

    def test_preserve_explicit_historical_attendance_only(self):
        docs,change=make()
        note="작년 출석 기록. 둘째 모둠에 7명이 참여했다."
        self.assertEqual(run_case(docs+[note],change)[3]["state"],"유지")
        self.assertFalse(reserve.HISTORICAL.search("올해 출석 기록. 둘째 모둠에 7명이 참여한다."))


class FeeInWorkspace(LocalCase):
    def test_saved_receipt_opinion_and_veto(self):
        docs,change,new=invoice()
        self.w.save(self.pid,[dict(name=f"p{i}.txt",text=y) for i,y in enumerate(docs)],self.rev())
        self.w.change(self.pid,change,self.rev())
        state=self.state()
        keys={v["name"]:v for v in state["files"]}
        target=keys["p3.txt"]
        self.assertEqual(target["state"],"수정")
        self.assertIn(new,target["impact"]["suggestion"])
        rule=keys['p2.txt']
        link=next(e for e in state["links"] if {e["fromId"],e["toId"]}=={target["id"],rule["id"]})
        self.w.vote(self.pid,self.rev(),link["key"],"rejected")
        latest=next(r for r in self.state()["files"] if r["id"]==target["id"])
        self.assertEqual(latest["state"],"검토")
