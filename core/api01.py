"""API-01 비교 시험: 처음 보는 부자재·소모품·서비스 품목에 분류·계정 후보를 미리 채우면 사용자 입력·수정이 줄어드는가.

세 방식의 확인표를 같은 사례로 비교한다.
  기존      : 분류·계정 칸이 비어 있다 (지금 ETM).
  확정 기억 : 같은 공급자의 지난 확정값을 채운다 (API 없음).
  API       : 당시 원문·사용 목적과, 그 전에 확정된 사례만 힌트로 주고 후보를 받는다. 모르면 '보류'.
정답(최종 확정 분류·계정)은 채점에만 쓰고 API에 주지 않는다. 사례는 날짜 순으로 처리한다(미래 사례를 힌트로 쓰지 않음).

채점 (칸마다): 맞게 채움 = 사용자 확인만 / 틀리게 채움 = 사용자 수정 / 빈칸·보류 = 사용자 입력.

실행: python3 -m core.api01 [--runs 3] [--model gpt-5.4-mini-2026-03-17]
API 호출은 api.openai.com (환경에 저장된 키를 프록시가 넣는다).
"""
from __future__ import annotations

import argparse
import json
import os
import time
import urllib.request
from pathlib import Path

FIX = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "api01_cases.json"
MODEL = os.environ.get("ETM_OPENAI_MODEL", "gpt-5.4-mini-2026-03-17")
KINDS = {"SUB": "부자재(제품에 직접 들어가지 않는 물품: 포장재·오일·공구·수리 부품·사무·생활용품 등)",
         "CHG": "용역·서비스·요금(물건이 아님: 가공 의뢰, 통신요금, 사용료 등)",
         "MAT": "원자재(제품에 들어가는 시멘트·골재·안료 등)"}

SYSTEM = """너는 블록 제조 회사의 매입 확인표에 '분류'와 '계정' 후보를 채운다. 사용자가 확인하고 확정한다.
규칙:
- 주어진 원문·공급자·사용 목적·과거 확정 사례만 근거로 쓴다. 근거가 부족하면 '보류'로 답한다. 추측으로 채우지 않는다.
- 분류는 SUB, CHG, MAT, 보류 중 하나. 계정은 주어진 계정 목록 중 하나 또는 보류.
- 과거 확정 사례와 같은 공급자·비슷한 품목이면 그 판단을 따른다.
- 근거는 한 문장."""


def schema(accounts):
    return {"type": "json_schema", "json_schema": {"name": "suggestion", "strict": True, "schema": {
        "type": "object", "additionalProperties": False, "required": ["분류", "계정", "근거"],
        "properties": {"분류": {"type": "string", "enum": ["SUB", "CHG", "MAT", "보류"]},
                       "계정": {"type": "string", "enum": accounts + ["보류"]},
                       "근거": {"type": "string"}}}}}


def ask_api(case, history, accounts, model=MODEL):
    hints = [{"공급자": h["공급자"], "원문": h["원문"], "사용목적": h["사용목적"],
              "확정 분류": h["정답"]["분류"], "확정 계정": h["정답"]["계정"]} for h in history]
    user = {"분류 뜻": KINDS, "계정 목록": accounts, "과거 확정 사례": hints,
            "이번 확인표": {"공급자": case["공급자"], "원문": case["원문"], "사용목적": case["사용목적"]}}
    body = {"model": model, "response_format": schema(accounts),
            "messages": [{"role": "system", "content": SYSTEM},
                         {"role": "user", "content": json.dumps(user, ensure_ascii=False)}]}
    req = urllib.request.Request("https://api.openai.com/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + os.environ.get("OPENAI_API_KEY", "proxy-injected")})
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            out = json.loads(json.loads(r.read())["choices"][0]["message"]["content"])
    except Exception as e:          # API가 실패해도 확인표는 빈칸으로 남고 흐름은 이어진다
        out = {"분류": "보류", "계정": "보류", "근거": f"API 실패: {type(e).__name__}"}
    out["초"] = round(time.time() - t, 2)
    return out


def ask_classify(text, supplier, history, model=MODEL):
    """확인표 연결용: 분류 후보와 근거만 돌려준다(계정 후보는 쓰지 않는다)."""
    out = ask_api({"공급자": supplier, "원문": text, "사용목적": None}, history, [], model)
    return out.get("분류"), out.get("근거")


def score(pred, truth):
    """칸 하나: 맞음 / 틀림(수정) / 빈칸(입력)."""
    if pred in (None, "", "보류"):
        return "입력"
    return "맞음" if pred == truth else "수정"


def run(runs=1, model=MODEL, log=print):
    d = json.loads(FIX.read_text(encoding="utf-8"))
    cases, accounts = sorted(d["cases"], key=lambda x: x["date"]), d["계정목록"]
    rows, tally = [], {}
    for arm in ["기존", "확정 기억"] + [f"API {k + 1}회" for k in range(runs)]:
        tally[arm] = {"맞음": 0, "수정": 0, "입력": 0, "초": 0.0}
    for n, case in enumerate(cases):
        history = cases[:n]
        truth = case["정답"]
        preds = {"기존": {"분류": None, "계정": None}}
        mem = [h for h in history if h["공급자"] and h["공급자"] == case["공급자"]]
        preds["확정 기억"] = {"분류": mem[-1]["정답"]["분류"], "계정": mem[-1]["정답"]["계정"]} if mem else {"분류": None, "계정": None}
        for k in range(runs):
            preds[f"API {k + 1}회"] = ask_api(case, history, accounts, model)
        line = {"사례": case["id"], "정답": f"{truth['분류']}/{truth['계정']}"}
        for arm, p in preds.items():
            res = [score(p.get(f), truth[f]) for f in ("분류", "계정")]
            for r in res:
                tally[arm][r] += 1
            tally[arm]["초"] += p.get("초", 0)
            line[arm] = f"{p.get('분류') or '-'}/{p.get('계정') or '-'} ({','.join(res)})"
            if arm.startswith("API"):
                line[arm + " 근거"] = p.get("근거")
        rows.append(line)
        log(json.dumps(line, ensure_ascii=False))
    return rows, tally, model


def main(argv=None):
    ap = argparse.ArgumentParser(description="API-01 비교 시험")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--out", default=None, help="결과 JSON 저장 경로")
    a = ap.parse_args(argv)
    rows, tally, model = run(a.runs, a.model)
    print(f"\n모델 {model}, 사례 {len(rows)}건 × 칸 2개(분류·계정)")
    print("방식 | 맞게 채움 | 사용자 수정 | 사용자 입력 | 사용자 손댄 칸 | API 시간(초)")
    for arm, t in tally.items():
        print(f"{arm} | {t['맞음']} | {t['수정']} | {t['입력']} | {t['수정'] + t['입력']} | {t['초']:.1f}")
    if a.out:
        Path(a.out).write_text(json.dumps({"model": model, "rows": rows, "tally": tally}, ensure_ascii=False, indent=1),
                               encoding="utf-8")


if __name__ == "__main__":
    main()
