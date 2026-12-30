"""No arguments = signed CLI, capabilities and authentication checks only."""
import argparse
import json
import sys
import time
from pathlib import Path

from megafolder import cli
from megafolder.safety import BASE, Problem, local_dir, now, require, strict_json

VERIFY = BASE / "verification"


def grade(answer):
    """Called *after* the response. The grading file never enters a CLI directory."""
    reference = strict_json((VERIFY / "grading.json").read_bytes())
    data = strict_json((VERIFY / "task.txt").read_text("utf8").splitlines()[-1])
    try:
        if not isinstance(answer, dict) or set(answer) != {"cue", "seconds", "rows"}:
            raise ValueError()
        if (answer["cue"] != reference["cue"] or type(answer["seconds"]) is not int
                or answer["seconds"] != reference["seconds"] or type(answer["rows"]) is not list):
            raise ValueError()
        seen = set()
        for r in answer["rows"]:
            if type(r) is not dict or set(r) != {"id", "state", "quote", "reason"}:
                raise ValueError()
            if not all(type(v) is str and v.strip() for v in r.values()):
                raise ValueError()
            fid, q = r["id"], r["quote"]
            if (fid in seen or r["state"] != reference["states"][fid] or not 4 <= len(q) <= 60
                    or "\n" in q or "\r" in q or q not in data["files"][fid]):
                raise ValueError()
            seen.add(fid)
        if seen != data["files"].keys():
            raise ValueError()
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        raise Problem("evidence_validation_failed") from exc
    return {"rows": len(seen), "quotes": len(seen), "calculation": "verified"}


def smoke(tool, root, permit, started):
    prompt = (VERIFY / "task.txt").read_bytes().decode("utf-8-sig")
    schema = strict_json((VERIFY / "answer.schema.json").read_bytes())
    return grade(cli.invoke(tool, permit.project, root, permit, prompt, schema, started))


def check(tool, root, live=False):
    report = cli.probe(tool, root)
    if not live or report["status"] != "preflight_only":
        return report
    if report["networkRestricted"]:
        report["status"] = "network_restricted"
        return report
    report["status"] = "billing_unverified"
    if not sys.stdin.isatty():
        return report
    print("공식 사용량 화면을 지금 확인하세요. 모르는 항목은 Enter로 중단합니다.")
    print("Codex는 개인 ChatGPT, Claude는 개인 Pro만 허용합니다. 유료 모델·고속 모드 금지.")
    print("구독 포함량이 충분하고 크레딧 잔액 0, 추가 사용과 자동 충전이 모두 꺼져 있어야 합니다.")
    if input("같은 개인 계정과 위 조건 및 가상 자료 4건 전송을 확인하면 YES > ").strip() != "YES":
        return report
    report["billing"] = "user_observation"
    permit = cli.Permit(tool, "smoke", time.monotonic() + 120, report["version"])

    def start():
        report.update(modelRequests=1, startedAt=now())
    try:
        report["validation"] = smoke(tool, root, permit, start)
        report["status"] = "analysis_verified"
    except Problem as exc:
        report.update(status=exc.code, stage=exc.stage)
    if report["modelRequests"]:
        post = input("공식 화면에서 전후 유료 잔액 변동 없음 SAME / 변동 CHANGED / 미확인 Enter > ")
        report["creditChange"] = {"SAME": "none_observed_by_user",
                                  "CHANGED": "changed_by_user"}.get(post.strip(), "unverified")
    report["blockers"] = [] if report["status"] == "analysis_verified" else [report["status"]]
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--test", action="store_true", help="가상 4건, 사용자 확인 후 조건부 1회")
    ap.add_argument("--only", choices=cli.TOOLS)
    ap.add_argument("--work", type=Path, default=BASE / "_local" / "scratch")
    ap.add_argument("--report", type=Path, help="덮어쓰기 없이 새 JSON 작성")
    args = ap.parse_args()
    rows = []
    for tool in ([args.only] if args.only else cli.TOOLS):
        row = check(tool, args.work, args.test)
        rows.append(row)
        print(json.dumps(row, ensure_ascii=False, indent=2), flush=True)
        if row["modelRequests"] and row["creditChange"] != "none_observed_by_user":
            break
    if args.report:
        with local_dir(args.report).open("x", encoding="utf8") as f:
            json.dump({"at": now(), "steps": rows}, f, ensure_ascii=False, indent=2)
    good = "analysis_verified" if args.test else "preflight_only"
    return 0 if all(r["status"] == good for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
