"""Behavioral checks on the starter, new material and different identifiers and amounts."""
import random
import unittest
from unittest.mock import patch

from megafolder import engine, graph
from megafolder.reading import Doc
from megafolder.safety import dumps, strict_json
from megafolder.workspace import DEMO
from tests.common import LocalCase
from tools import evaluate


class ReferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runs = [evaluate.run_condition(g, v) for v in evaluate.CONDITIONS for g in evaluate.GROUPS]
        cls.scores = evaluate.score(cls.runs)

    def test_all_four_conditions_independent(self):
        self.assertEqual(len({r["inputs"] for r in self.runs}), len(self.runs))
        for row in self.scores:
            with self.subTest(group=row["group"], variant=row["variant"]):
                self.assertEqual(row["mismatches"], [])
                self.assertEqual(row["judgments"], row["matched"])

    def test_required_additional_evidence(self):
        for row in self.scores:
            with self.subTest(group=row["group"], variant=row["variant"]):
                self.assertEqual(row["incompleteEvidence"], [])

    def test_required_pairs_covered_where_both_present(self):
        for row in self.scores:
            with self.subTest(group=row["group"], variant=row["variant"]):
                self.assertEqual(row["requiredLinks"], row["localLinks"])

    def test_visible_evidence_comes_from_current_raw_input(self):
        for run in self.runs:
            items = {x["name"]: x["text"] for x in evaluate.inputs(run["group"], run["variant"])}
            for name, row in run["rows"].items():
                self.assertIn(row["quote"], items[name])
                self.assertTrue(row["reason"])
                if row["state"] == "수정":
                    self.assertTrue(row["suggestion"])
                if row["state"] == "검토":
                    self.assertTrue(row["question"])

    def test_search_has_identical_candidate_budget(self):
        for row in self.runs:
            self.assertEqual(len(row["simple"]), len(row["edges"]))


def documents(items):
    return [dict(item, id=str(i), versionId="v"+str(i)) for i, item in enumerate(items)]


def run(items, change):
    files = documents(items)
    return engine.impact(files, change, graph.discover(files))


class ExtraProject(unittest.TestCase):
    def setUp(self):
        self.items = evaluate.inputs("C", "base")
        self.change = DEMO["C"]["change"]

    def test_rename_order_and_extensions(self):
        before = run(self.items, self.change)
        masked = [dict(item, name=f"x{i}.txt") for i, item in enumerate(reversed(self.items))]
        after = run(masked, self.change)
        self.assertEqual([r["state"] for r in before], [r["state"] for r in reversed(after)])
        self.assertTrue(any("113" in r["suggestion"] for r in after))

    def test_remove_and_swap_clue(self):
        orig = run(self.items, self.change)
        which = next(i for i, f in enumerate(self.items) if "등록된다" in f["text"])
        table = next(i for i, f in enumerate(self.items) if Doc(dict(f, id="doc")).prices)
        self.assertIn("W17", orig[table]["suggestion"])
        self.items[which]["text"] = "정원 체험에 참여하는 방문객은 활동을 등록합니다."
        self.assertEqual(run(self.items, self.change)[table]["state"], "검토")
        self.items[which]["text"] = "‘해설 산책’ 참가자는 P62로 등록된다. 다른 활동은 W17로 등록된다."
        altered = run(self.items, self.change)
        self.assertIn("P62", altered[table]["suggestion"])
        self.assertTrue(any("72" in r["suggestion"] for r in altered))
        self.assertFalse(any("113" in r["suggestion"] for r in altered))

    def test_new_amount_and_unchanged_display(self):
        for target, total, state in ((21, 131, "수정"), (13, 83, "유지")):
            rows = run(self.items, self.change.replace("18점", f"{target}점"))
            badge = next(r for r in rows if "미달" in r["quote"])
            self.assertEqual(badge["state"], state)
            self.assertIn(str(total), badge["reason"])

    def test_calculation_with_new_identifiers_and_amounts(self):
        rng = random.Random(11357)
        for i in range(20):
            code, case = f"V{rng.randrange(100,999)}", f"J{rng.randrange(100,999)}"
            old, new, n, start = rng.randrange(1,20), rng.randrange(22,77), rng.randrange(2,8), rng.randrange(1,15)
            raw = [f"주간 반납 활동은 {code}로 등록합니다.",
                   dumps({code: old, "UNUSED": old}),
                   dumps({case: dict(label=code, count=n)}),
                   "def sum_up(b, pack, mapping):\n    return b + mapping[pack.label] * pack.count",
                   f"trial,initial,expected\n{case},{start},{start + old*n}\n"]
            items = [dict(name=f"new{i}_{j}.txt", text=t) for j, t in enumerate(raw)]
            rows = run(items, f"‘주간 반납’ 활동은 {old}원에서 {new}원으로 수정한다.")
            self.assertEqual(rows[-1]["state"], "수정")
            self.assertIn(f"→ {start+new*n}", rows[-1]["suggestion"])
            self.assertIn(code, rows[1]["suggestion"])
            self.assertEqual(len(rows[-1]["evidence"]), 4)

    def test_ambiguous_mapping_keeps_table_under_review(self):
        items = [{"name": f"{i}.txt", "text": t} for i, t in enumerate((
            "비누 만들기 활동은 Q86로 등록.", "비누 만들기 활동은 H55로 등록.", '{"Q86":6,"H55":6}'))]
        self.assertEqual(run(items, "비누 만들기 6점에서 11점으로 변경")[-1]["state"], "검토")

    def test_long_products_keep_their_last_digit(self):
        # Maximum supported factor count and exact integer arithmetic, even in a low-precision context.
        from decimal import localcontext
        factor = 999_999_999_989
        raw = [dumps({"F91": 4}), dumps({"T24": {"slot": "F91", "units": factor}}),
               "return base + prices[pack.slot]" + " * pack.units" * 5,
               "trial,initial,expected\nT24,7,29\n"]
        with localcontext(prec=12):
            rows = run([dict(name=f"{i}.txt", text=t) for i, t in enumerate(raw)],
                       "F91 지급량을 4원에서 5원으로 변경")
        self.assertEqual(rows[-1]["state"], "수정")
        self.assertIn(f"→ {7 + 5 * factor**5}", rows[-1]["suggestion"])

    def test_malformed_grouping_never_silently_multiplies_amount(self):
        from megafolder.reading import number
        self.assertEqual(number("1,234,567"), 1234567)
        for value in ("4,7", "1,,240", ",200", "10,"):
            self.assertIsNone(number(value))

    def test_alias_discovery_without_mapping_table(self):
        items = [dict(name="가.md", text="도윤의 별명은 ‘잔물결’이다."),
                 dict(name="나.txt", text="잔물결은 강변 무대에서 공연한다.")]
        links = graph.discover(documents(items))
        self.assertEqual(links[0]["type"], "동일 인물·별칭")
        change = "도윤의 장소를 강변에서 숲길로 변경한다."
        r = run(items, change)[-1]
        self.assertEqual(r["state"], "수정")
        self.assertIn("잔물결", r["reason"])
        items[0]["text"] = "도윤의 별명은 ‘산구름’이다."
        self.assertEqual(run(items, change)[-1]["state"], "검토")
        items[0]["text"] = "도윤의 별명은 ‘잔물결’이다. 미주의 별명은 ‘잔물결’이다."
        self.assertEqual(run(items, change)[-1]["state"], "검토")

    def test_conflict_and_same_setting(self):
        docs = documents([dict(name=str(i)+".txt", text=s) for i, s in enumerate(
            ("운영시간: 낮", '{"운영시간":"밤"}', "운영시간=낮"))])
        links = graph.discover(docs)
        self.assertEqual({r["type"] for r in links}, {"충돌", "설정·결정"})
        self.assertTrue(all(r["uncertain"] for r in links if r["type"] == "충돌"))

    def test_general_unclear_request_requires_review(self):
        rows = run([dict(name="일반.md", text="행사 일정은 비어 있습니다.")], "잘 정리해줘")
        self.assertEqual(rows[0]["state"], "검토")


class GraphAndRevision(LocalCase):
    def test_cache_only_for_same_scope_and_policy(self):
        with patch.object(graph, "discover", wraps=graph.discover) as find:
            self.load_case()
            self.assertEqual(find.call_count, 1)
            self.w.change(self.pid, "일정 재확인", self.rev())
            self.assertEqual(find.call_count, 1)
            self.save("새 보조 자료")
            self.assertEqual(find.call_count, 2)
            f = self.file("노트.md")
            self.approve(f["versionId"])
            self.assertEqual(find.call_count, 3)
            self.w.set_scope(self.pid, self.rev(), [f["versionId"]])
            self.assertEqual(find.call_count, 4)

    def test_vote_reject_restore_and_stale_removal(self):
        s = self.load_case()
        a, b = self.file("보상.json"), self.file("정산.py")
        link = next(e for e in s["links"] if {e["fromId"], e["toId"]} == {a["id"], b["id"]})
        for way, state in (("rejected", "검토"), ("accepted", "수정")):
            self.w.vote(self.pid, self.rev(), link["key"], way)
            self.assertEqual(self.file("정산시험.csv")["state"], state)
        self.save("현장 기록에서 대상이 사라졌습니다.", "현장일지.md")
        self.assertEqual(self.file("보상.json")["state"], "검토")
        self.assertFalse(any(r["decision"] == "accepted" for r in self.state()["links"]))

    def test_manual_link_requires_two_real_quotes(self):
        self.save("새벽", "일.txt")
        self.save("아침", "이.txt")
        a, b = self.state()["files"]
        edge = dict(fromId=a["id"], toId=b["id"], type="조건·선행", fromQuote="새벽", toQuote="잘못된 인용",
                    reason="시간 순서", uncertain=False)
        self.reject("evidence_validation_failed", self.w.vote, self.pid, self.rev(), edge, "accepted", manual=True)
        edge["toQuote"] = "아침"
        self.w.vote(self.pid, self.rev(), edge, "accepted", manual=True)
        link = self.state()["links"][0]
        self.assertEqual((link["decision"], link["origin"]), ("accepted", "user"))
        self.w.vote(self.pid, self.rev(), link["key"], "rejected")
        self.assertEqual(self.state()["links"][0]["decision"], "rejected")

    def test_original_and_corrected_copy_remain_separate(self):
        self.load_case()
        old = self.file("보상.json")
        text = self.w.body(self.pid, old["versionId"])["body"]
        modified = strict_json(text)
        modified["K3"] = 60
        self.save(dumps(modified), "보상.json")
        self.assertEqual(self.file("보상.json")["state"], "유지")
        self.assertEqual(self.file("정산시험.csv")["state"], "수정")
        self.assertEqual(self.w.body(self.pid, old["versionId"])["body"], text)
