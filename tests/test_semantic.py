"""Publicly described failures + perturbations. Answers live in tests only."""
import random
import unittest
from pathlib import Path

from megafolder import contracts, engine, graph
from tools.measure_local import material

ROOT = Path(__file__).resolve().parents[1]


def evaluate(group, *, replace=(), change=None, remove=(), extra=(), rename=False, reject=None):
    files, base = material(ROOT, group)
    change = change or base
    files = [f for f in files if f["name"] not in remove]
    for i, (name, text) in enumerate(extra, 10):
        files.append(dict(projectId=files[0]["projectId"], id="f"+str(i), versionId="v"+str(i),
                          name=name, text=text))
    names = {f["id"]:f["name"] for f in files}
    rng = random.Random(678241)
    for f in files:
        if rename:
            f["name"] = str(rng.getrandbits(60))+".md"
        for old, new in replace:
            f["text"] = f["text"].replace(old, new)
    rng.shuffle(files)
    pid = files[0]["projectId"]
    discovery = contracts.make_request("discovery", pid, files, live=False)
    links = graph.discover(files)
    contracts.verify("discovery", discovery, contracts.envelope(discovery,"discovery",links),files)
    if reject:
        for r in links:
            if {names[r["fromId"]], names[r["toId"]]} == set(reject):
                r["decision"]="rejected"
    req = contracts.make_request("impact",pid,files,change=change,links=links,live=False)
    rows = engine.impact(files,change,links)
    contracts.verify("impact",req,contracts.envelope(req,"impact",rows),files)
    return {names[r["id"]]:{**r,"path":[names[ev["id"]] for ev in r["evidence"]]} for r in rows}


class Age(unittest.TestCase):
    def check(self, rows, corrected=False):
        self.assertEqual(rows["인물설정.txt"]["state"],"수정")
        self.assertIn("75",rows["인물설정.txt"]["suggestion"])
        self.assertEqual(rows["장면지시서.txt"]["state"],"수정")
        self.assertEqual(rows["배경설정.txt"]["state"],"유지")
        r = rows["대본.txt"]
        self.assertEqual(r["state"],"유지" if corrected else "수정")
        if not corrected:
            self.assertIn("두 살",r["suggestion"])
            self.assertIn("인물설정.txt",r["path"])
            self.assertRegex(r["reason"],r"75\s*[-−]\s*73\s*=\s*2")

    def test_requested(self):
        self.check(evaluate("D"))

    def test_name_as_change_subject(self):
        self.check(evaluate("D",change="순영의 나이를 78세에서 75세로 바꾼다. 동생은 그대로다."))

    def test_unseen_person_names(self):
        self.check(evaluate("D",replace=[("순영","정서림"),("은주","오현")],rename=True))

    def test_already_correct(self):
        self.check(evaluate("D",replace=[("다섯 살","두 살")]),True)

    def test_missing_identity(self):
        out = evaluate("D",remove=["인물설정.txt"])
        self.assertEqual(out["대본.txt"]["state"],"검토")
        self.assertTrue(out["대본.txt"]["question"])
        self.assertEqual(out["장면지시서.txt"]["state"],"수정")
        self.assertEqual(out["배경설정.txt"]["state"],"유지")

    def test_flashbacks_and_present(self):
        out = evaluate("D",extra=[("과거.txt","과거 회상 장면. 그때 주인공은 78세다."),
                                 ("혼합.txt","회상 장면에서 주인공은 78세였다.\n현재 장면. 주인공은 78세다.")])
        self.check(out)
        self.assertEqual(out["과거.txt"]["state"],"유지")
        self.assertEqual(out["혼합.txt"]["state"],"수정")
        self.assertIn("현재",out["혼합.txt"]["suggestion"])

    def test_homonym(self):
        out = evaluate("D",extra=[("소개.txt","동명이인인 이웃 순영은 현재 78세다.")])
        self.assertEqual(out["인물설정.txt"]["state"],"수정")
        self.assertNotEqual(out["소개.txt"]["state"],"수정")
        self.assertEqual(out["대본.txt"]["state"],"검토")

    def test_random_names(self):
        self.check(evaluate("D",rename=True))

    def test_new_numbers(self):
        out=evaluate("D",replace=[("78세","63세"),("73세","58세")],
                     change="주인공의 나이를 63세에서 66세로 변경한다.")
        self.assertIn("여덟 살",out["대본.txt"]["suggestion"])

    def test_rejected_identity_is_not_used(self):
        out=evaluate("D",reject=("인물설정.txt","대본.txt"))
        self.assertEqual(out["대본.txt"]["state"],"검토")


class Cue(unittest.TestCase):
    def check(self,out,key="Z9",end=11):
        self.assertEqual(out["N4.txt"]["state"],"유지")
        self.assertEqual(out["X1.txt"]["state"],"유지")
        r=out["T5.txt"]
        self.assertEqual(r["state"],"수정")
        self.assertIn(key+"=8",r["suggestion"])
        self.assertEqual(r["path"],["N4.txt"])
        k=out["K8.txt"]
        self.assertEqual(k["state"],"수정")
        self.assertIn(str(end)+"초",k["suggestion"])
        self.assertEqual(k["path"],["N4.txt","T5.txt"])

    def test_requested(self):
        self.check(evaluate("E"))

    def test_new_code_and_random_filenames(self):
        self.check(evaluate("E",replace=[("Z9","MX-647")],rename=True),"MX-647")

    def test_offset(self):
        self.check(evaluate("E",replace=[("3초","12초"),("9초","18초")]),end=20)

    def test_swap_mapping(self):
        self.check(evaluate("E",replace=[("큐 Z9","큐 D2"),("D2로 처리","Z9로 처리")]),"D2")

    def test_missing_reference(self):
        out=evaluate("E",remove=["N4.txt"])
        self.assertEqual(out["T5.txt"]["state"],"검토")
        self.assertEqual(out["K8.txt"]["state"],"검토")
        self.assertEqual(out["X1.txt"]["state"],"유지")

    def test_changed_distractor(self):
        self.check(evaluate("E",replace=[("기념품 추첨","경품 접수"),("기념 키링","온라인 쿠폰"),
                                         ("안내문","로비 화면")]))
    def test_already_applied(self):
        out=evaluate("E",replace=[("Z9=6","Z9=8"),("9초","11초")])
        self.assertEqual({r["state"] for r in out.values()},{"유지"})

    def test_ambiguous_mapping(self):
        out=evaluate("E",extra=[("다른.txt","마지막 종이 울릴 때는 음향 큐 G7을 실행한다.")])
        self.assertEqual(out["T5.txt"]["state"],"검토")
        self.assertNotEqual(out["K8.txt"]["state"],"수정")

    def test_rejected_edge(self):
        out=evaluate("E",reject=("N4.txt","T5.txt"))
        self.assertEqual(out["T5.txt"]["state"],"검토")
        self.assertEqual(out["K8.txt"]["state"],"검토")

    def test_altered_event_and_count(self):
        out=evaluate("E",replace=[("마지막 종","퇴장 신호"),("한 번","두 번"),("9초","15초")],
                     change="퇴장 신호의 재생 길이만 8초로 변경한다.")
        self.check(out,end=19)
