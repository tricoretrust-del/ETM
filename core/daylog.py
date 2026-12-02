"""하루 업무 시험 기록 요약: 담당자 화면이 남긴 <DB>.usage.jsonl을 읽어 세 가지 단서를 센다.
자동 집계는 불편이 있었을 가능성을 찾는 단서일 뿐이다. 지난 값과 같아도 이번 전표에서 다시 확인해야 하는 값일 수 있고,
확인표를 벗어난 것도 정상 조회일 수 있다. 반복되는 구간을 찾고 담당자 한 줄 메모로 이유를 확인한다.

1. 같은 정보를 다시 입력한 곳: 저장할 때 직접 넣은 값이 같은 상대의 지난 확정 확인표에 이미 있던 칸 + 담당자 불편 기록
2. 근거를 찾아 다른 화면으로 나간 곳: 확인표를 연 뒤 저장 전에 거래 상세·검색·월 정산으로 나간 경우
3. 보류 후 다시 찾기 어려웠던 건: 보류한 확인표를 다시 열기까지 걸린 시간과 경로, 다시 열지 않은 보류

실행: python3 -m core.daylog <DB>.usage.jsonl
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from datetime import datetime


def load(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


def summary(rows):
    t = lambda r: datetime.fromisoformat(r["t"])
    out = {}
    what = Counter(r["what"] for r in rows)
    saves = [r for r in rows if r["what"] == "저장"]
    out["처리"] = {"받기": what["받기"], "정정 열기": sum(1 for r in rows if r["what"] == "확인표 열기" and r["key"].startswith("정정")
                                                      and r.get("status") == "확인 대기" and not r.get("via", "").startswith("/doc")),
                 "저장(확정)": sum(1 for r in saves if r["status"] == "확정"), "저장 후 보류": sum(1 for r in saves if r["status"] != "확정"),
                 "보류": what["보류"], "증빙만 연결": what["증빙만 연결"]}
    fields = Counter(k for r in saves for k in r.get("changed", []))
    out["바꾼 칸"] = {"확인표당 평균": round(sum(len(r.get("changed", [])) for r in saves) / len(saves), 1) if saves else 0,
                    "칸별": dict(fields.most_common())}
    notes = [r for r in rows if r["what"] == "불편 기록"]
    again = Counter(k for r in saves for k in r.get("again", []))
    out["1 같은 정보 다시 입력"] = {"단서: 지난 확정값과 같은 값을 직접 넣은 칸(이번 전표에서 다시 확인할 값일 수 있음)": dict(again.most_common()),
                               "담당자 기록": [f"{r.get('here')}: {r.get('text')}" for r in notes if r["kind"] == "같은 정보를 다시 입력"]}
    # 2. 확인표 → 저장 전 다른 화면
    trips, open_key = Counter(), None
    detail = []
    for n, r in enumerate(rows):
        prev = rows[n - 1] if n else {}
        if r["what"] == "확인표 열기" and r.get("status") != "확정":
            open_key = r["key"]
        elif r["what"] in ("저장", "보류", "증빙만 연결") and r.get("key") == open_key:
            open_key = None
        elif open_key and r["what"] in ("거래 상세", "검색", "월 정산") and not (
                r["what"] == "거래 상세" and prev.get("what") == "검색" and prev.get("hits") == 1):   # 검색 결과 한 건 → 바로 상세
            trips[open_key] += 1
            detail.append(f"{open_key} → {r['what']} " + (str(r.get("event") or r.get("q") or r.get("bill") or "")))
    out["2 근거 찾으러 나감"] = {"주의": "단서: 저장 전 다른 화면 이동(정상 조회일 수 있음)", "확인표 수": len(trips), "나간 횟수": sum(trips.values()), "경로": detail,
                             "담당자 기록": [f"{r.get('here')}: {r.get('text')}" for r in notes if r["kind"] == "근거를 찾으러 다른 화면으로 나감"]}
    # 3. 보류 → 다시 열기
    held, back = {}, []
    for r in rows:
        if r["what"] == "보류" or (r["what"] == "저장" and r["status"] != "확정"):
            held[r["key"]] = r
        elif r["what"] == "확인표 열기" and r["key"] in held and "/doc" not in (r.get("via") or ""):
            h = held.pop(r["key"])
            via = r.get("via") or ""
            how = "첫 화면 목록" if via in ("/", "") or via.startswith("/?") else ("검색" if via.startswith("/find") else via)
            back.append(f"{r['key']}: {int((t(r) - t(h)).total_seconds() // 60)}분 뒤 · {how}")
    out["3 보류 다시 찾기"] = {"주의": "단서: 오래 걸렸거나 검색으로 찾은 보류를 메모와 맞춰 본다", "다시 연 보류": back, "다시 열지 않은 보류": sorted(held),
                           "담당자 기록": [f"{r.get('here')}: {r.get('text')}" for r in notes if r["kind"] == "보류 건을 다시 찾기 어려움"]}
    out["그 밖의 기록"] = [f"[{r['kind']}] {r.get('here')}: {r.get('text')}" for r in notes
                       if r["kind"] in ("판단이 막힘", "기타")]
    return out


def main(argv=None):
    path = (argv or sys.argv[1:])[0]
    print(json.dumps(summary(load(path)), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
