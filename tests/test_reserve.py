"""Guarded local reserve arithmetic. Fictional input, independent of the contest examples."""
from __future__ import annotations

import random
import unittest

from megafolder import contracts, reserve
from megafolder.meaning import native
from tests.common import LocalCase


def make(n=7, new=12, qty=3, buffer=4, unit="권", product="파랑 공책",
         title="작은 은하", ordinal="둘째 모둠", owner="해바라기반", written=None):
    total=n*qty+buffer if written is None else written
    suffix=product.split()[-1]
    topic="은" if (ord(suffix[-1])-0xac00)%28 else "는"
    docs=[f"‘{title}’은 {owner} 활동이다. {ordinal} 참가자는 {n}명이다.",
          f"{owner}의 {ordinal}은 한 명당 {product} {native(qty)} {unit}을 받는다. "
          f"공용 예비 {suffix}{topic} {native(buffer)} {unit} 더 둔다.",
          f"{owner} {ordinal}의 {product} 수량은 예비분까지 합해 총 {total}{unit}이다."]
    return docs,f"{title} {ordinal}의 인원을 {n}명에서 {new}명으로 조정한다."


def run_case(docs,change,rejected=(),doubtful=(),removed=(),shuffled=False):
    rng=random.Random(23472)
    files=[dict(id=f"s{i}",name=f"d{rng.randrange(99999)}.txt",text=body,projectId="p",versionId=f"v{i}")
           for i,body in enumerate(docs)]
    if shuffled:
        rng.shuffle(files)
    req=contracts.make_request("discovery","p",files,live=False)
    rels=reserve.discover(files)
    contracts.verify("discovery",req,contracts.envelope(req,"discovery",rels),files)
    edges=[]
    for e in rels:
        pair={e['fromId'],e['toId']}
        if pair==set(removed):
            continue
        if pair==set(rejected):
            e["decision"]="rejected"
        if pair==set(doubtful):
            e["uncertain"]=True
        edges.append(e)
    if rejected and set(rejected) not in [{e['fromId'],e['toId']} for e in edges]:
        a,b=rejected
        edges.append(dict(fromId=a,toId=b,decision="rejected",type="계산",uncertain=False,
                          fromQuote=docs[int(a[1:])],toQuote=docs[int(b[1:])],reason="수동 연결 거절"))
    req=contracts.make_request("impact","p",files,change=change,links=edges,live=False)
    rows=reserve.impact(files,change,edges)
    checked=contracts.verify("impact",req,contracts.envelope(req,"impact",rows),files)
    return sorted(checked,key=lambda r:r["id"])


class SharedReserve(unittest.TestCase):
    def test_value_path_exact_quotes_and_file_order(self):
        for args in ({},dict(n=17,new=8,qty=2,buffer=1,unit="장",product="연습 카드",ordinal="첫 팀"),
                     dict(n=3,new=22,qty=5,buffer=9,unit="세트",product="목공 공구",ordinal="제3조"),
                     dict(n=2,new=15,qty=8,buffer=6,unit="켤레",product="장갑",ordinal="4그룹")):
            with self.subTest(values=args):
                docs,change=make(**args)
                results=run_case(docs,change,shuffled=True)
                self.assertEqual([r["state"] for r in results],["수정","유지","수정"])
                result=args.get("new",12)*args.get("qty",3)+args.get("buffer",4)
                self.assertTrue(results[2]["suggestion"].endswith(f"{result}"+args.get("unit","권")))
                self.assertEqual([e["quote"] for e in results[2]["evidence"]],docs[:2])

    def test_same_group_across_ordinal_spellings(self):
        docs,change=make()
        docs[1]=docs[1].replace("둘째 모둠","두 번째 모둠")
        docs[2]=docs[2].replace("둘째 모둠","제2모둠")
        self.assertEqual(run_case(docs,change)[2]["state"],"수정")

    def test_explicit_counters_and_elliptical_stock(self):
        docs,change=make()
        docs[1]=docs[1].replace("한 명당","수강생마다").replace("세 권","3권")
        docs[1]=docs[1].replace("공용 예비 공책은 네 권 더 둔다","공동 여분은 4권 따로 놓는다")
        self.assertIn("40권",run_case(docs,change)[2]["suggestion"])

    def test_already_changed_is_not_incremented_again(self):
        docs,change=make(written=40)
        self.assertEqual(run_case(docs,change)[2]["state"],"유지")
        docs[0]=docs[0].replace("7명","12명")
        self.assertEqual([r["state"] for r in run_case(docs,change)],["유지","유지","유지"])

    def test_already_changed_source_catches_stale_total(self):
        docs,change=make()
        docs[0]=docs[0].replace("7명","12명")
        self.assertEqual(run_case(docs,change)[2]["state"],"수정")

    def test_reject_either_edge_or_the_destination(self):
        docs,change=make()
        for pair in (("s0","s1"),("s1","s2"),("s0","s2")):
            self.assertEqual(run_case(docs,change,rejected=pair)[2]["state"],"검토")

    def test_missing_edge_or_uncertain_is_not_assumed(self):
        docs,change=make()
        for pair in (("s0","s1"),("s1","s2")):
            for issue in ("removed","doubtful"):
                self.assertEqual(run_case(docs,change,**{issue:pair})[2]["state"],"검토")

    def test_damaged_original_total_is_review(self):
        docs,change=make(written=26)
        self.assertEqual(run_case(docs,change)[2]["state"],"검토")

    def test_grouped_digits_never_match_the_suffix_of_a_larger_total(self):
        for mixed in ("1,025권","7.25권","-25권","- 25권","7/25권","+25권","1, 25권","1,02,025권"):
            docs,change=make()
            docs[2]=docs[2].replace("25권",mixed)
            target=run_case(docs,change)[2]
            self.assertEqual(target["state"],"검토",mixed)
            self.assertFalse(target["suggestion"],mixed)

    def test_correctly_grouped_input_preserves_separator(self):
        docs,change=make(n=210,new=220,qty=5,buffer=8)
        docs[2]=docs[2].replace("1058권","1,058권")
        target=run_case(docs,change)[2]
        self.assertEqual(target["state"],"수정")
        self.assertEqual(target["suggestion"],"1,058권 → 1,108권")

    def test_invalid_rates_are_not_partially_applied(self):
        for mixed in ("+3권","−3권","1,003권","2.3권","5/3권"):
            docs,change=make()
            docs[1]=docs[1].replace("세 권",mixed)
            self.assertEqual(run_case(docs,change)[2]["state"],"검토",mixed)

    def test_plain_earlier_rates_reject_a_partial_number(self):
        docs=["동화 ‘눈사람의 꿈’은 겨울 축제의 공식작이다. 참가자는 5명이다.",
              "공식작의 참가자마다 기념 카드 세 장을 나눠 준다.",
              "기념 카드 총 1,015장이다."]
        self.assertNotEqual(run_case(docs,"눈사람의 꿈의 참가자를 5명에서 7명으로 조정한다.")[2]["state"],"수정")

    def test_ambiguous_rule_even_when_values_fit(self):
        docs,change=make()
        docs.append(docs[1])
        self.assertEqual(run_case(docs,change)[2]["state"],"검토")

    def test_two_roots_do_not_borrow_each_others_amounts(self):
        docs,change=make()
        docs.append(docs[0].replace("7명","9명"))
        self.assertEqual(run_case(docs,change)[2]["state"],"검토")

    def test_other_persons_or_other_items_never_mixed(self):
        for bad in ("둘째 모둠|첫 모둠","해바라기반|큰해바라기반","파랑 공책|주황 공책","공책은|필통은",
                    "공용 예비|공용 예비 초록","세 권|세 장","네 권|네 장"):
            docs,change=make()
            docs[1]=docs[1].replace(*bad.split("|"))
            with self.subTest(bad=bad):
                self.assertEqual(run_case(docs,change)[2]["state"],"검토")

    def test_per_person_share_not_extra_on_top_of_existing_reserve(self):
        docs,change=make()
        docs[1]=docs[1].replace("공용 예비 공책은 네 권 더 둔다","이 중 한 권은 예비분이다")
        self.assertNotEqual(run_case(docs,change)[2]["state"],"수정")

    def test_hypothesis_old_version_negative_or_per_group_not_shared(self):
        for bad in ("과거 기록.","확인 필요.","일부 인원에게만 지급한다.","두 번씩 배부한다.",
                    "각 조마다 지급한다.","확정하지 않았다.","검토 중이다."):
            docs,change=make()
            docs[1]+=" "+bad
            self.assertEqual(run_case(docs,change)[2]["state"],"검토",bad)

    def test_missing_rate_rule_or_source(self):
        docs,change=make()
        self.assertEqual(run_case([docs[0],docs[2]],change)[1]["state"],"검토")
        self.assertNotEqual(run_case(docs[1:],change)[1]["state"],"수정")

    def test_other_group_same_title_not_a_positive(self):
        docs,change=make()
        docs[0]=docs[0].replace("둘째 모둠","넷째 모둠")
        r=run_case(docs,change)
        self.assertNotEqual(r[0]["state"],"수정")
        self.assertNotEqual(r[2]["state"],"수정")

    def test_no_group_no_implicit_selection(self):
        docs,change=make()
        result=run_case(docs,change.replace("둘째 모둠",""))
        self.assertNotEqual(result[2]["state"],"수정")

    def test_limit_to_a_single_change(self):
        docs,change=make()
        for add in (" 공용 예비는 없앤다."," 수량도 조정한다."," 예비 수량도 4개에서 7개로 바꾼다."):
            self.assertNotEqual(run_case(docs,change+add)[2]["state"],"수정",add)

    def test_fixed_unrelated_and_nonparticipation(self):
        docs,change=make()
        docs+=["안내판은 7개로 고정한다. 인원과는 별개다.",
               "바깥 놀이 첫 모둠은 7명이다. 이번 활동에 참가하지 않는다."]
        self.assertEqual([r["state"] for r in run_case(docs,change)[3:]],["유지","유지"])

    def test_no_unrelated_inference_from_a_conflicting_clause(self):
        for extra in ("기준과 무관하게 유지하지 않는다.","대상과 별개다. 다만 다시 수정할 계획이다.",
                      "별개로 고정한다. 확인 필요.","별개로 고정한다. 다른 기준은 12명이다."):
            d=reserve.Doc(dict(id="b",text="다른 모임의 인원은 7명이다. "+extra))
            self.assertEqual(reserve.unrelated(d,{"일정","인원"},None),"")


class InWorkspace(LocalCase):
    def test_confirmed_project_and_user_rejection(self):
        docs,change=make()
        self.w.save(self.pid,[dict(name=f"x{i}.txt",text=y) for i,y in enumerate(docs)],self.rev())
        self.w.change(self.pid,change,self.rev())
        state=self.state()
        keys={v["name"]:v for v in state["files"]}
        target=keys["x2.txt"]
        self.assertEqual(target["state"],"수정")
        self.assertIn("40권",target["impact"]["suggestion"])
        via=keys['x1.txt']
        link=next(e for e in state["links"] if {e["fromId"],e["toId"]}=={target["id"],via["id"]})
        self.w.vote(self.pid,self.rev(),link["key"],"rejected")
        latest=next(r for r in self.state()["files"] if r["id"]==target["id"])
        self.assertEqual(latest["state"],"검토")
        self.assertEqual(latest["impact"]["suggestion"],"")
