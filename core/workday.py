"""작업일보(GEO.작업일보 일일 탭)와 RCP 탭을 생산 확인표 값으로 읽는다.

생산 사건에서 ETM이 처리하는 것 (ETM.MAIN RBK '생산 사건', '생산일 필수 처리', '완제품 재고 인식')
- 성형량: 완제품 재고 증가 (양생 중이어도 생산일에 한 번)
- 배합별 MIX 수: 그날 적용한 RCP로 원자재 차감
- 생산팀 작업시간: 내부 채무 산정 근거 (금액은 지급 기준이 정해지면 계산)
- 큐빙량: 기록·조회용, 재고 증감 0
고정비(FXC)·NET MARGIN·점검표·요약은 이 확인표에 넣지 않는다(조회·원가 모듈 대상).
"""
from __future__ import annotations

import re

COLOR = {"GRY": "GRY", "BLK": "BLK", "WHT": "WHT", "IVR": "IVR", "BRN": "BRN", "ORG": "ORG", "RED": "RED"}


def _num(s):
    s = str(s or "").replace(",", "").replace("₩", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def _minutes(t):
    h, m = t.split(":")
    return int(h) * 60 + int(m)


def timeline(rows):
    """TIME LINE 줄(시각)과 아래 줄(가동·비가동·계획정지)로 상태별 시간을 센다. 칸 길이 = 다음 시각까지, 마지막 칸은 30분."""
    ti = next(i for i, r in enumerate(rows) if len(r) > 2 and str(r[2]).startswith("TIME LINE"))
    times, states = rows[ti], rows[ti + 1] if ti + 1 < len(rows) else []
    out = {}
    for j in range(3, len(times)):
        st = states[j].strip() if j < len(states) else ""
        if not st:
            continue
        dur = (_minutes(times[j + 1]) - _minutes(times[j])) if j + 1 < len(times) else 30
        out[st] = out.get(st, 0) + dur / 60
    return out


def spec_from(lv2, note):
    """출력 줄의 구분 '(PD) GEO226T.N'과 비고 '226T.N.GRY(재생)'에서 제품 SKU를 만든다.
    두 표기의 규격(226T·투수/보통)이 다르면 충돌로 보고 SKU를 비운다(사용자 확인)."""
    a = re.search(r"(\d{3})T\.([NP])", lv2 or "")
    b = re.search(r"(\d{3})T\.([NP])\.([A-Z]{3})", note or "")
    if not b:
        return None, "비고에 규격·색이 없음"
    if a and (a.group(1), a.group(2)) != (b.group(1), b.group(2)):
        return None, f"충돌: 구분 {a.group(1)}T.{a.group(2)} / 비고 {b.group(1)}T.{b.group(2)}"
    if "(X)" in (note or ""):
        return None, "비고에 (X) 표시"
    return f"P.PV.{b.group(1)}{b.group(2)}.{COLOR.get(b.group(3), b.group(3))}", None


def parse_workday(rows, line_default="GEO"):
    """일일 탭 → (원문값, 제안값). 원문값은 시트의 표기 그대로, 제안값은 SKU·시간 계산을 붙인 값."""
    cell = lambda r, j: (str(r[j]).strip() if j < len(r) else "")
    date = next(cell(r, 3) for r in rows if cell(r, 2) == "DATE:")
    line = next((cell(r, 3) for r in rows if cell(r, 2) == "LINE:"), line_default)
    raw = {"업무일": date, "라인": line, "입력": [], "출력": [], "부자재 입고": []}
    sec = None
    for r in rows:
        if cell(r, 2).startswith("INPUT"):
            sec = "입력"
            continue
        if cell(r, 2).startswith("OUTPUT"):
            sec = "출력"
            continue
        if sec is None or not cell(r, 3).isdigit() or not cell(r, 4):
            if sec == "입력" and cell(r, 20) and cell(r, 22) and cell(r, 19).isdigit():
                raw["부자재 입고"].append({"구분": cell(r, 20), "코드": cell(r, 22), "수량": _num(cell(r, 24)), "단위": cell(r, 25)})
            continue
        row = {"구분": cell(r, 4), "코드": cell(r, 6), "수량": _num(cell(r, 8)), "단위": cell(r, 9), "비고": cell(r, 15)}
        raw[sec].append(row)
        if sec == "입력" and cell(r, 20) and cell(r, 22) and cell(r, 19).isdigit():
            raw["부자재 입고"].append({"구분": cell(r, 20), "코드": cell(r, 22), "수량": _num(cell(r, 24)), "단위": cell(r, 25)})
    tl = timeline(rows)
    raw["시간"] = tl

    p = {"거래종류": "생산", "업무일": date, "라인": line, "전표번호": f"작업일보 {line} {date}"}
    i = m = k = q = 0
    for row in raw["출력"]:
        if row["구분"] == "생산":
            i += 1
            sku, why = spec_from(row["코드"], row["비고"])
            p[f"원문품목{i}"] = f"{row['코드']} / {row['비고']}"
            p[f"품목{i}"], p[f"수량{i}"], p[f"단위{i}"] = sku, row["수량"], row["단위"]
            if why:
                p[f"품목{i}_확인"] = why
        elif row["구분"] == "큐빙":
            q += 1
            sku, why = spec_from(row["코드"], row["비고"])
            p[f"큐빙원문{q}"] = f"{row['코드']} / {row['비고']}"
            p[f"큐빙품목{q}"], p[f"큐빙수량{q}"], p[f"큐빙단위{q}"] = sku, row["수량"], row["단위"]
    for row in raw["입력"]:
        code = row["코드"]
        if row["구분"] == "원자재" and code.startswith("G.MX"):
            m += 1
            p[f"배합{m}"], p[f"MIX수{m}"] = code, row["수량"]
        elif row["구분"] == "원자재":
            k += 1
            p[f"투입원문{k}"], p[f"투입품목{k}"], p[f"투입수량{k}"], p[f"투입단위{k}"] = code, code, row["수량"], row["단위"]
        elif code == "LBR.G.E":
            p["오버타임시간"] = row["수량"]
        elif code == "LBR.G.I":
            p["수당"] = row["수량"]
        elif code == "PLT.K":
            p["포장팔레트"] = row["수량"]
    for st, key in (("가동", "가동시간"), ("비가동", "비가동시간"), ("계획정지", "계획정지시간")):
        p[key] = tl.get(st, 0.0)
    # 확인표의 원문값 칸: 같은 칸 이름으로 시트 표기를 둔다
    shown = dict(p, 거래종류="작업일보", 전표번호=None)
    for k in list(p):
        if k.startswith(("품목", "큐빙품목")) and not k.endswith("_확인"):
            src = "원문품목" + k[2:] if k.startswith("품목") else "큐빙원문" + k[4:]
            shown[k] = p.get(src)
        if k.startswith("투입품목"):
            shown[k] = p.get("투입원문" + k[4:])
    for st, key in (("가동", "가동시간"), ("비가동", "비가동시간"), ("계획정지", "계획정지시간")):
        shown[key] = f"타임라인 '{st}' 칸 합계"
    shown["부자재 입고(별도 사건)"] = "; ".join(f"{x['코드']} {x['수량']:g} {x['단위']}" for x in raw["부자재 입고"]) or None
    raw["칸"] = shown
    return raw, p


def load_recipe(c, rows, valid_from="", source="RCP"):
    """RCP 탭 → recipe 표. 원자재 열과 MAT 코드의 대응은 탭 오른쪽 'RCP 원자재 열 / MAT 코드' 표를 쓴다."""
    col = {r[13]: r[14] for r in rows[1:] if len(r) > 14 and r[13] and r[14]}
    idx = {chr(ord("A") + j): j for j in range(26)}
    n = 0
    for r in rows[1:]:
        if len(r) < 2 or not str(r[1]).startswith("G.MX"):
            continue
        for letter, code in col.items():
            kg = _num(r[idx[letter]]) if idx[letter] < len(r) else None
            if kg:
                c.execute("INSERT OR REPLACE INTO recipe(mix_code,item_code,kg,valid_from,source) VALUES (?,?,?,?,?)",
                          (r[1], code, kg, valid_from, source))
                n += 1
    return n
