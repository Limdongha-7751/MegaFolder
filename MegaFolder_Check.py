"""No arguments = signed CLI, capabilities and authentication checks only."""
import argparse
import json
import sys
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
    # The legacy smoke CLI has no durable reservation. Live checks now go through TrialBook.
    report["status"] = "verification_required"
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--test", action="store_true", help="이전 명령 안내만 표시합니다. 실제 실험은 MegaFolder_Connect.cmd 사용")
    ap.add_argument("--only", choices=cli.TOOLS)
    ap.add_argument("--work", type=Path, default=BASE / "_local" / "scratch")
    ap.add_argument("--report", type=Path, help="덮어쓰기 없이 새 JSON 작성")
    args = ap.parse_args()
    if args.test:
        print("실제 분석은 MegaFolder_Connect.cmd에서만 시작하세요. 이 명령은 모델을 호출하지 않습니다.")
        return 2
    rows = []
    for tool in ([args.only] if args.only else cli.TOOLS):
        row = check(tool, args.work)
        rows.append(row)
        print(json.dumps(row, ensure_ascii=False, indent=2), flush=True)
        if row["modelRequests"] and row["creditChange"] != "none_observed_by_user":
            break
    if args.report:
        with local_dir(args.report).open("x", encoding="utf8") as f:
            json.dump({"at": now(), "steps": rows}, f, ensure_ascii=False, indent=2)
    good = "preflight_only"
    return 0 if all(r["status"] == good for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
