"""Read just the two synthetic experiments. Never run, authenticate or retry a model."""
from __future__ import annotations

import argparse
from pathlib import Path
import sqlite3
from megafolder import __version__
from megafolder.safety import BASE, MESSAGES, Problem, local_dir, strict_json
from megafolder.trials import CASES, compare_trial, saved_trials, trial_inputs
from tools.transfer import FIX, score, summarize, verify_seals

PROVIDERS={"codex":"GPT · Codex","claude":"Claude Code"}
SCENARIOS={"D":"A · 드라마","E":"B · 공연"}
CREDIT={"changed":"유료 차감 신고 · 중지","unchanged":"유료 차감 없음으로 직접 확인",
        "unknown":"유료 차감 미확인","unverified":"유료 차감 미확인"}


def describe(db_path):
    verify_seals()
    if not db_path.is_file():
        return ["이 폴더에는 실험 저장소가 없습니다. 다른 폴더에서 실행했다면 그곳의 기록을 확인하세요.",
                "다른 폴더에서 이미 실행한 실험은 다시 보내지 마세요."]
    records=saved_trials(local_dir(db_path))
    gold=strict_json((FIX/"transfer.json").read_bytes())
    report=[f"MegaFolder AI {__version__} · 독립 실험 결과", "",
            "이 명령은 기존 기록만 읽습니다. 새 모델 요청은 0회입니다.",
            "요청은 CLI 실행 직전의 시도 횟수입니다. 실제 전송 도달이나 과금 단위를 보장하지 않습니다.",
            "백분율과 유료 차감 여부는 본인이 확인한 값이며 사업자 청구 내역을 조회하지 않습니다.",""]
    for tool,provider in PROVIDERS.items():
        subset=[r for r in records if r["tool"]==tool]
        report.append(f"{provider}  |  시도 {sum(r['requests'] for r in subset)}회  ·  JSON 수신 {sum(r['received'] for r in subset)}건")
        for key in CASES:
            label=SCENARIOS[key]
            item=next((r for r in subset if r["scenario"]==key),None)
            if not item:
                report.append(f"  {label}  요청 기록 없음 · 미측정")
                continue
            mark=CREDIT.get(item["balance"],"미확인")
            if item["after_pct"] is not None:
                mark+=f" · 잔여 {item['before_pct']}% → {item['after_pct']}%"
            report.append(f"  {label}  {item['elapsed']} ms · {mark}")
            comparison=compare_trial(key,records)
            if tool not in comparison["measured"]:
                detail=MESSAGES.get(item["code"],"진행 중이거나 현재 원문과 다른 기록입니다.")
                report.append("    미채택 · "+detail)
                continue
            docs,_=trial_inputs(key)
            votes=[row["opinions"][tool] for row in comparison["items"]]
            decisions=score(docs,votes,gold[key])
            metric=summarize([dict(group=key,decisions=decisions)])
            report.append(f"    원문·형식 검증 통과 · 판정 일치 {metric['matched']}/{metric['files']} · "
                          f"수정 탐지 {metric['trueEdits']}/{metric['expectedEdits']} · "
                          f"인용 {metric['validQuotes']}/{metric['quotes']}")
            for decision in decisions:
                if decision["indirect"]:
                    value="목표값 확인" if decision["correctValue"] else "목표값 미확인"
                    path="근거 인용 있음" if decision["evidence"] else "다른 자료 인용 없음"
                    report.append(f"    간접 대상 {decision['name']} · {decision['predicted']} · {value} · {path}")
        report.append("")
    report+=["같은 자료의 실험은 다시 실행하지 않습니다.",
             "각 모델의 근거와 프로그램의 최종 검증은 ‘독립 실험 보기’에서 대조하세요."]
    return report


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ledger",type=Path,default=BASE/"_local"/"workspace.sqlite3")
    args=ap.parse_args()
    try:
        print("\n".join(describe(local_dir(args.ledger))))
        return 0
    except (Problem,ValueError,KeyError,TypeError,OSError,sqlite3.Error):
        print("기록을 확인할 수 없습니다. 실험한 폴더와 예제 버전을 확인하세요. 새 요청은 보내지 않았습니다.")
        return 1


if __name__=="__main__":
    raise SystemExit(main())
