"""Independent unit tests for conservative handling of quantities and identifiers."""
from __future__ import annotations

import random
from unittest import TestCase

from megafolder import contracts, scoped
from tests.common import LocalCase


def exercise(contents, change, rejected=None):
    randomizer = random.Random(936)
    docs = [dict(id="s"+str(i), versionId="a"+str(i), projectId="p",
                 name=f"{randomizer.randrange(10000):04}.txt", text=text) for i,text in enumerate(contents)]
    links = scoped.discover(docs)
    for item in links:
        if {item["fromId"],item["toId"]}==rejected:
            item["decision"]="rejected"
    rows = scoped.impact(docs,change,links)
    request=contracts.make_request("impact","p",docs,change=change,links=links,live=False)
    return contracts.verify("impact",request,contracts.envelope(request,"impact",rows),docs)


def course(n=5, unit="권", total=15, name="새벽의 길"):
    return [
        f"작품 ‘{name}’은 연말 강좌의 대표작이다. 낭독자는 {n}명이다.",
        f"대표작을 읽는 참가자마다 하늘색 교재 세 {unit}을 배부한다.",
        f"창고에서 꺼낼 하늘색 교재는 총 {total}{unit}이다.",
        f"과거 기록. 낭독자는 {n}명이다. 보존용이다.",
    ]


def stage(owner="유자 원액", a=12, b=7, extra=4):
    return [
        f"{owner}의 1차 가열은 {a}분이다. 2차 가열은 {b}분이다.",
        f"{owner} 세척에 {extra}분을 쓴 직후 첫 가열을 하고 이어서 두 번째 가열을 진행한다.",
        f"{owner} 세척 시작부터 가열 완료까지의 총 시간은 {a+b+extra}분이다.",
        f"딸기 원액의 1차 가열은 {a}분이다. 다른 원액의 시간과 무관하다.",
    ]


class Scoped(TestCase):
    def test_per_person_variable_title_and_units(self):
        for people,title,unit in [(5,"긴 그림자","권"),(11,"기차의 꿈","개"),(19,"초록 섬","세트")]:
            with self.subTest(title=title):
                rows=exercise(course(people,unit,people*3,title),f"{title}의 낭독자를 {people}명에서 {people+2}명으로 늘린다.")
                self.assertEqual([r["state"] for r in rows],["수정","유지","수정","유지"])
                self.assertIn(f"{(people+2)*3}{unit}",rows[2]["suggestion"])
                self.assertEqual([e["id"] for e in rows[2]["evidence"]],["s0","s1"])

    def test_old_total_required(self):
        rows=exercise(course(total=16),"새벽의 길의 낭독자를 5명에서 7명으로 조정한다.")
        self.assertEqual(rows[2]["state"],"검토")

    def test_prior_count_no_double_increment(self):
        rows=exercise(course(n=7,total=21),"새벽의 길에 참여하는 낭독자를 5명에서 7명으로 늘린다.")
        self.assertEqual(rows[0]["state"],"유지")
        self.assertEqual(rows[2]["state"],"유지")

    def test_rejecting_any_used_edge_disables_quantity_chain(self):
        for pair in ({"s0","s1"},{"s1","s2"}):
            rows=exercise(course(),"새벽의 길의 낭독자를 5명에서 7명으로 조정한다.",pair)
            self.assertEqual(rows[2]["state"],"검토")

    def test_ratio_requires_a_documented_subject(self):
        data=course()
        data[1]=data[1].replace("대표작","다른 교재")
        rows=exercise(data,"새벽의 길의 낭독자를 5명에서 7명으로 조정한다.")
        self.assertNotEqual(rows[2]["state"],"수정")

    def test_multi_owner_same_stage_and_variable_durations(self):
        for name,a,b,z in [("유자 원액",12,7,4),("장미 시럽",41,6,3),("소형 시편",26,37,9)]:
            rows=exercise(stage(name,a,b,z),f"{name}의 1차 가열을 {a}분에서 {a+3}분으로 늘린다.")
            self.assertEqual([r["state"] for r in rows],["수정","유지","수정","유지"])
            self.assertIn(f"{a+b+z+3}분",rows[2]["suggestion"])
            self.assertEqual([e["id"] for e in rows[2]["evidence"]],["s0","s1"])

    def test_not_all_sequences_are_sums(self):
        for term in ("병렬 진행", "겹치는 대기 시간", "순서 미정"):
            data=stage()
            data[1]+=" "+term
            rows=exercise(data,"유자 원액의 1차 가열을 12분에서 14분으로 늘린다.")
            self.assertNotEqual(rows[2]["state"],"수정")

    def test_same_named_competing_sources_are_review(self):
        data=stage()
        data.append(data[0].replace("7분","14분"))
        rows=exercise(data,"유자 원액의 1차 가열을 12분에서 19분으로 변경한다.")
        self.assertEqual([rows[i]["state"] for i in (0,2,4)],["검토"]*3)

    def test_conflicting_owner_with_no_separation_is_not_edited(self):
        data=stage()
        data[3]=data[3].split(".")[0]+"."
        rows=exercise(data,"유자 원액의 1차 가열을 12분에서 19분으로 변경한다.")
        self.assertNotEqual(rows[3]["state"],"수정")


class ConfirmedInWorkspace(LocalCase):
    def test_current_database_uses_verified_chain_and_accepts_rejection(self):
        docs=stage()
        self.w.save(self.pid,[dict(name=f"{i}.txt",text=v) for i,v in enumerate(docs)],self.rev())
        self.w.change(self.pid,"유자 원액의 1차 가열을 12분에서 14분으로 늘린다.",self.rev())
        state=self.state()
        target=state["files"][2]
        self.assertEqual(target["state"],"수정")
        self.assertIn("25분",target["impact"]["suggestion"])
        rel=next(e for e in state["links"] if e["toId"]==target["id"] and e["type"]=="계산")
        self.w.vote(self.pid,self.rev(),rel["key"],"rejected")
        self.assertEqual(self.state()["files"][2]["state"],"검토")
