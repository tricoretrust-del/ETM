"""기록 → 확인 → 저장 → 조회 (매입·입고, 출하).

흐름
1. receive  : DEX 결과(붙여넣기) 또는 직접입력을 증빙(doc)으로 받는다. 원문값과 제안값을 만든다.
2. table    : 확인표. 칸마다 원문값 · 제안값 · 확정값을 보여 준다.
3. confirm  : 사용자가 바꾼 칸만 넘긴다. 핵심값이 비어 있으면 장부 반영을 보류한다.
              확정되면 거래(event)를 만들거나 찾아서 가치 이동(move)과 돈(money)을 맞춘다.
              이미 있는 거래면 달라진 줄만 바꾼다. 같은 증빙을 다시 처리해도 추가 반영은 없다.
4. detail   : 거래 상세. 품목 수량, 재고 증감, 청구·지급 상대와 미결·완료 상태.

규칙 근거 (ETM.MAIN RBK)
- DEX 제안값과 사용자 확정값을 구분한다(RBK-05). 사용자 확정값이 최종값이다.
- 부자재·재고관리 제외 품목은 매입 기록(채무)만 남기고 재고 이동을 만들지 않는다(RBK-34, 품목 식별과 재고 관리).
- 번호가 다른 송장이나 별도 배차는 각각 유지한다. 귀속이 불명확한 원문은 보류한다(출하 동일성).
- 출하 KPP 팔레트는 청구하지 않는다(RBK-15). 실출하 개수는 상차 기록으로 확인한 값만 쓴다(출하 필수 확인).
- 원자재 매입·제품 납품은 통상 거래월 다음 달 말 정산을 제안한다(정산 시점).
- 지마켓 구매는 NH기업카드·완료를 기본값으로 제안한다(지마켓 구매).
- 원자재 매입 단가는 같은 매입처·품목의 직전 확정 단가를 제안한다(원자재 매입 단가 제안).

실행: python3 -m core.entry --help
"""
from __future__ import annotations

import argparse
import calendar
import json
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql")

KIND = {"원자재 매입": "매입", "부자재·소모품 매입": "매입", "임대물품 입고": "매입", "서비스 매입": "매입", "출하": "출하"}
UNIT = {"톤": "TON", "TON": "TON", "m2": "M2", "M2": "M2", "㎡": "M2", "m3": "M3", "M3": "M3", "EA": "EA", "개": "EA",
        "포": "BAG", "BAG": "BAG", "Bag": "BAG", "톤백": "BAG"}
CARD_DEFAULT = {"지마켓": ("NH기업카드", "완료")}          # 사용자 확정: 지마켓 구매 기본값
# 확인표의 핵심값. 비어 있으면 해당 장부 반영을 보류한다
REQUIRED = {"매입": ["업무일", "지급상대"], "출하": ["업무일", "청구상대", "수요처", "현장", "관급"], "생산": ["업무일", "전표번호"]}
LINE_KEYS = ("품목", "수량", "단위", "단가")


# -- 공통 -------------------------------------------------------------------------
def connect(db_path):
    """시험용 DB. 없으면 보관 구조를 만든다. 기존 DB에 증빙 표가 없으면 더한다."""
    new = not Path(db_path).exists()
    c = sqlite3.connect(db_path)
    if new:
        c.executescript(SCHEMA.read_text(encoding="utf-8"))
    else:      # 이전 구조의 DB(이관 DB 등): 증빙·기록값 표와 배합 적용 시작일을 더한다
        ddl = SCHEMA.read_text(encoding="utf-8")
        part = ddl[ddl.index("CREATE TABLE fact"):ddl.index("-- 이관 시험 기록")]  # fact, covered, bill_spec, doc
        part += ddl[ddl.index("CREATE TABLE same_site"):ddl.index("-- 사건과 그 결과")]
        c.executescript(part.replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS "))
        cols = [r[1] for r in c.execute("PRAGMA table_info(recipe)")]
        for col in ("valid_from", "source"):
            if col not in cols:
                c.execute(f"ALTER TABLE recipe ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
    return c


def norm_party(s):
    s = re.sub(r"주식회사|\(주\)|㈜", "", s or "").strip()
    return re.sub(r"\s+", "", s) if len(s.replace(" ", "")) <= 4 else s      # '성 신' → '성신'


def month_end_next(d):
    y, m = int(d[:4]), int(d[5:7]) + 1
    if m == 13:
        y, m = y + 1, 1
    return f"{y:04d}-{m:02d}-{calendar.monthrange(y, m)[1]:02d}"


def party_id(c, name, role=""):
    if not name:
        return None
    r = c.execute("SELECT id FROM party WHERE name=?", (name,)).fetchone()
    return r[0] if r else c.execute("INSERT INTO party(name,roles) VALUES (?,?)", (name, role)).lastrowid


def site_id(c, bill, demand, site, contact=None):
    """출하처 3단계: 채무자 → 사업(수요처) → 하차지."""
    pb = party_id(c, bill, "채무자")
    pj = c.execute("SELECT id FROM project WHERE bill_party_id=? AND name=?", (pb, demand)).fetchone()
    pj = pj[0] if pj else c.execute("INSERT INTO project(bill_party_id,name) VALUES (?,?)", (pb, demand)).lastrowid
    s = c.execute("SELECT id, contact FROM site WHERE project_id=? AND name=?", (pj, site)).fetchone()
    if not s:
        return c.execute("INSERT INTO site(project_id,name,contact) VALUES (?,?,?)", (pj, site, contact)).lastrowid
    if contact and not s[1]:
        c.execute("UPDATE site SET contact=? WHERE id=?", (contact, s[0]))
    return s[0]


def item_row(c, code):
    return c.execute("SELECT code, name, type, base_unit, conv FROM item WHERE code=?", (code,)).fetchone()


def ensure_item(c, code, name):
    """확정값에 처음 보는 부자재(SUB)·용역(CHG) 코드가 오면 등록한다(재고 관리 안 함). 그 밖의 미등록 코드는 오류."""
    if item_row(c, code):
        return
    if code.startswith(("SUB.", "CHG.")):
        c.execute("INSERT INTO item(code,name,type,base_unit) VALUES (?,?,?,'EA')", (code, name or code, code.split(".")[0]))
    else:
        raise ValueError(f"기준정보에 없는 품목 코드: {code}")


def remember_alias(c, code, raw, party):
    """사용자가 확정한 원문 품명을 그 상대에 한정한 별칭으로 기억한다. 다음 같은 원문은 바로 채워진다."""
    if not raw or not party or raw == code:
        return
    al = json.loads(c.execute("SELECT aliases FROM item WHERE code=?", (code,)).fetchone()[0] or "[]")
    key = f"{party}:{raw}"
    if key not in al:
        al.append(key)
        c.execute("UPDATE item SET aliases=? WHERE code=?", (json.dumps(al, ensure_ascii=False), code))


def find_item(c, raw, supplier=None):
    """원문 품명 → 품목 코드. 공급처 한정 별칭('성신:SDC08')을 먼저 본다. 후보가 없거나 여럿이면 None(확인)."""
    if not raw:
        return None
    if re.match(r"^(P|C|S|MAT|SUB|CHG|RNT)\.", raw):
        return raw.split()[0]
    keys = ([f"{supplier}:{raw}"] if supplier else []) + [raw]
    for k in keys:
        hits = [code for code, al in c.execute("SELECT code, aliases FROM item") if k in json.loads(al or "[]")]
        if len(hits) == 1:
            return hits[0]
    return None


COLOR = {"그레이": "GRY", "회색": "GRY", "블랙": "BLK", "흑색": "BLK", "검정": "BLK", "화이트": "WHT", "백색": "WHT",
         "아이보리": "IVR", "브라운": "BRN", "갈색": "BRN", "오렌지": "ORG", "레드": "RED", "적색": "RED"}


def spec_item(c, text):
    """고객 표현의 제품명 → 제품 SKU 후보. 종류·크기·두께·투수/보통·색이 모두 읽히고 그 SKU가 있을 때만 제안한다.
    예: '인조화강블록(투수) 그레이 200*200*80T' → P.PV.228P.GRY, '인터로킹블록 200*100*80T 레드(보통)' → P.ILP.I80N.RED"""
    t = text or ""
    color = next((v for k, v in COLOR.items() if k in t), None)
    th = re.search(r"\*\s*(60|80)\s*T", t, re.I)
    perm = "P" if "투수" in t else ("N" if "보통" in t else None)
    if not (color and th and perm):
        return None
    if re.search(r"인터로킹|소형고압", t):
        code = f"P.ILP.I{th.group(1)}{perm}.{color}"
    elif re.search(r"인조화강|지오프리미엄", t):
        size = "2" if re.search(r"200\s*\*\s*200", t) else ("1" if re.search(r"(100\s*\*\s*200|200\s*\*\s*100)", t) else None)
        if not size:
            return None
        code = f"P.PV.{size}2{th.group(1)[0]}{perm}.{color}"
    else:
        return None
    return code if item_row(c, code) else None


def bill_of(c, demand):
    """수요처(사업)의 채무자: 지난 출하에서 그 사업이 한 채무자 밑에만 있으면 제안한다."""
    rows = c.execute("SELECT DISTINCT p.name FROM project pj JOIN party p ON p.id=pj.bill_party_id WHERE pj.name=?",
                     (demand,)).fetchall()
    return rows[0][0] if len(rows) == 1 else None


# -- 1. 받기: DEX v0.3 결과 → 원문값 · 제안값 ------------------------------------------
ITEM_RE = re.compile(r"^(?P<name>.*?)\s*(?P<qty>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>톤백|톤|TON|m2|M2|㎡|m3|M3|EA|개|포|BAG|Bag)?"
                     r"(?:\s*\(\d+P\))?$")


def parse_item(seg):
    left, _, right = (x.strip() for x in seg.partition("→"))
    text = right or left
    m = ITEM_RE.match(text.strip())
    if m and m.group("unit"):
        name, qty, unit = m.group("name").strip(), float(m.group("qty").replace(",", "")), UNIT[m.group("unit")]
    else:
        name, qty, unit = text.strip(), None, None
    return {"원문": left.strip(), "품명": name, "수량": qty, "단위": unit}


def parse_dex(text):
    """DEX v0.3 처리결과 한 줄을 칸으로 나눈다. 판독한 그대로이며 판단은 하지 않는다."""
    segs = [s.strip() for s in text.split(" | ")]
    head = re.search(r"\[(.+?) · (.+?)\]", segs[0])
    v = {"거래종류": head.group(1) if head else None, "문서종류": head.group(2) if head else None, "품목들": []}
    tags = {"업무일": "업무일", "번호": "전표번호", "지급": "지급", "청구": "청구", "현장담당": "현장담당", "현장": "현장",
            "차량": "차량", "기사": "기사", "팔레트": "팔레트", "근거:": "근거"}
    for s in segs[1:]:
        if s.startswith("확인:"):
            v["확인요청"] = s[3:].strip()
            continue
        if s.startswith("문서 ") and " → 상대 " in s:
            v["문서상업체"], v["상대"] = s[3:].split(" → 상대 ", 1)
            continue
        if s.startswith("상대 "):
            v["상대"] = s[3:]
            continue
        for t, k in tags.items():
            if s.startswith(t + " ") or (t.endswith(":") and s.startswith(t)):
                val = s[len(t):].strip()
                if k == "업무일":
                    val = val[:10]
                v[k] = val
                break
        else:
            it = parse_item(s)
            if re.search(r"팔레트|파레트", it["원문"]) or it["품명"].startswith("C.PLT"):
                v["송장팔레트"] = it["수량"]          # 송장의 팔레트 수 = 포장 예상량(실출하는 상차 기록으로 확인)
            else:
                v["품목들"].append(it)
    return v


def propose(c, raw):
    """원문값에 기준정보와 과거 확정 거래를 붙여 제안값을 만든다. 확정은 사용자가 한다."""
    kind = KIND.get(raw.get("거래종류"))
    p = {"거래종류": kind, "업무일": raw.get("업무일"), "전표번호": raw.get("전표번호"), "차량": raw.get("차량")}
    party = norm_party(raw.get("상대"))
    if kind == "매입":
        p["문서상업체"] = norm_party(raw.get("문서상업체") or raw.get("상대"))
        p["지급상대"] = norm_party(raw.get("지급")) or party
        p["부가세"] = "별도"
        p["지급상태"], p["결제수단"], p["결제금액"] = "미결", None, None
        p["지급예정일"] = month_end_next(p["업무일"]) if p["업무일"] else None
        note(p, "지급예정일", "규칙: 거래월 다음 달 말")
        if p["지급상대"] in CARD_DEFAULT:
            p["결제수단"], p["지급상태"] = CARD_DEFAULT[p["지급상대"]]
            p["지급예정일"] = p["업무일"]
            for k in ("결제수단", "지급상태", "지급예정일"):
                note(p, k, f"{p['지급상대']} 구매 기본값(사용자 확정)")
        counter = p["지급상대"]
    elif kind == "출하":
        p["수요처"] = party
        p["청구상대"] = norm_party(raw.get("청구")) or bill_of(c, party)
        p["현장"], p["현장담당"] = raw.get("현장"), raw.get("현장담당")
        p["송장팔레트"] = raw.get("송장팔레트") or (float(raw["팔레트"]) if str(raw.get("팔레트", "")).isdigit() else None)
        p["KPP실출하"] = None                      # 송장의 팔레트 수는 포장 예상. 상차 후 실수량으로 확인
        if not raw.get("청구") and p["청구상대"]:
            note(p, "청구상대", f"수요처 {party}의 지난 청구상대")
        p["청구예정일"] = month_end_next(p["업무일"]) if p["업무일"] else None
        note(p, "청구예정일", "규칙: 거래월 다음 달 말")
        p["관급"] = last_answer(c, "관급", p["청구상대"])   # 관급 여부는 사용자에게 묻는다. 같은 청구상대의 지난 답이 있으면 미리 채운다
        note(p, "KPP실출하", "상차 기록으로 확인한 개수만 적는다. 빈칸이면 기존 이동을 그대로 둔다")
        if p["관급"]:
            note(p, "관급", f"같은 청구상대({p['청구상대']})의 지난 확정 답")
        ask_public(p)
        counter = p["청구상대"]
    else:
        counter = party
    for i, it in enumerate(raw.get("품목들", []), 1):
        code = find_item(c, it["품명"], party) or find_item(c, it["원문"], party)
        if not code and kind == "출하":
            code = spec_item(c, it["원문"] or it["품명"])
        p[f"원문품목{i}"] = it["원문"] or it["품명"]
        p[f"품목{i}"], p[f"수량{i}"], p[f"단위{i}"] = code, it["수량"], it["단위"]
        if code:
            hit = next((x for x in (it["품명"], it["원문"]) if find_item(c, x, party)), None)
            note(p, f"품목{i}", (f"코드 그대로" if hit and hit.startswith(code) else f"별칭 '{hit}' ({party} 한정 또는 공통)")
                 if hit else "규격 표기(종류·크기·두께·투수·색)로 찾음")
        if code and counter:
            p[f"단가{i}"], why = last_price(c, counter, code, p.get("업무일"), basis=True)
            note(p, f"단가{i}", why)
        else:
            p[f"단가{i}"] = None
        if kind == "매입" and not code:          # 처음 보는 품목: 분류 후보만 API로 채운다(계정은 채우지 않는다)
            cls = classify(c, p[f"원문품목{i}"], party)
            p[f"분류{i}"], p[f"분류근거{i}"] = cls
            if cls[0]:
                note(p, f"분류{i}", "API 분류 후보: " + (cls[1] or ""))
    if kind == "매입":
        p.setdefault("용도", None)              # 계정 판단에 필요하면 "어디에 쓰는 물품인가요?"를 묻는다
        p.setdefault("계정", None)
    return p


CLASSIFIER = None      # 시험에서 바꿔 끼운다. None이면 API(core.api01) 사용, ETM_NO_API=1이면 쓰지 않는다


def classify(c, text, supplier):
    """처음 보는 품목의 분류 후보(SUB 부자재 / CHG 용역·서비스 / MAT 원자재). 근거가 없거나 API가 실패하면 빈칸."""
    import os
    if os.environ.get("ETM_NO_API") and CLASSIFIER is None:
        return None, None
    history = []
    for (x,) in c.execute("SELECT confirmed FROM doc WHERE status='확정' AND confirmed IS NOT NULL ORDER BY id"):
        v = json.loads(x)
        for i in lines_of(v):
            code = v.get(f"품목{i}") or ""
            if code.split(".")[0] in ("SUB", "CHG", "MAT"):
                history.append({"공급자": v.get("지급상대"), "원문": v.get(f"원문품목{i}"), "사용목적": v.get("용도"),
                                "정답": {"분류": code.split(".")[0], "계정": None}})
    fn = CLASSIFIER
    if fn is None:
        from .api01 import ask_classify as fn
    try:
        k, why = fn(text, supplier, history)
    except Exception as e:
        return None, f"분류 후보 실패: {type(e).__name__}"
    return (k if k in ("SUB", "CHG", "MAT") else None), why


def last_price(c, party, code, until=None, basis=False):
    """같은 상대·품목의 직전 확정 단가. until(거래일)이 있으면 그날 이전 거래만 본다(과거 거래에 나중 단가를 쓰지 않는다).
    basis=True면 (단가, 근거 문장)."""
    q = ("SELECT m.unit_price, e.date, e.id, e.no, e.source, b.price_vat_incl FROM money m JOIN event e ON e.id=m.event_id"
         " JOIN party p ON p.id=m.party_id LEFT JOIN bill_spec b ON b.money_id=m.id"
         " WHERE p.name=? AND m.item_code=? AND m.price_state='확정' AND m.unit_price IS NOT NULL")
    args = [party, code]
    if until:
        q += " AND e.date<=?"
        args.append(until)
    r = c.execute(q + " ORDER BY e.date DESC, m.id DESC LIMIT 1", args).fetchone()
    if not r:
        return (None, f"{party}·{code}의 확정 단가 없음" + (f"({until} 이전)" if until else "")) if basis else None
    price = r[5] if r[5] else r[0]           # 관급은 VAT 포함 단가로 제안한다
    if not basis:
        return price
    return price, f"{r[1]} 거래 {r[2]}" + (f" (번호 {r[3]})" if r[3] else "") + f" · {r[4]}"


def note(v, key, why):
    """제안값의 근거를 확인표에 함께 둔다(칸 이름 → 문장). 확정값 계산에는 쓰지 않는다."""
    v.setdefault("_근거", {})[key] = why


def receive(c, doc_key, raw_text=None, source="DEX v0.3", values=None, raw_values=None, event_id=None):
    """증빙을 받는다. 같은 doc_key가 이미 있으면 그대로 둔다(재처리해도 새 증빙을 만들지 않음).
    values: 직접입력·시트 행처럼 이미 칸으로 된 값(원문값 = 제안값)."""
    r = c.execute("SELECT id FROM doc WHERE doc_key=?", (doc_key,)).fetchone()
    if r:
        return r[0]
    if values is not None:
        raw_v, prop = (raw_values if raw_values is not None else values), dict(values)
        if prop.get("거래종류") == "생산":
            prefill_candidates(c, prop)
        if prop.get("거래종류") == "출하":
            if prop.get("관급") is None and last_answer(c, "관급", prop.get("청구상대")):
                prop["관급"] = last_answer(c, "관급", prop.get("청구상대"))
                note(prop, "관급", f"같은 청구상대({prop['청구상대']})의 지난 확정 답")
            prop.setdefault("KPP실출하", None)
            note(prop, "KPP실출하", prop.get("_근거", {}).get("KPP실출하")
                 or "상차 기록으로 확인한 개수만 적는다. 빈칸이면 기존 이동을 그대로 둔다")
            ask_public(prop)
        raw_text = raw_text or json.dumps(values, ensure_ascii=False)
    else:
        raw_v = parse_dex(raw_text)
        prop = propose(c, raw_v)
    return c.execute("INSERT INTO doc(doc_key,source,raw,raw_values,proposal,event_id) VALUES (?,?,?,?,?,?)",
                     (doc_key, source, raw_text, json.dumps(raw_v, ensure_ascii=False),
                      json.dumps(prop, ensure_ascii=False), event_id)).lastrowid


# -- 2. 확인표 ----------------------------------------------------------------------
def _doc(c, key):
    r = c.execute("SELECT id, source, raw_values, proposal, confirmed, status, hold_reason, event_id FROM doc"
                  " WHERE doc_key=?", (key,)).fetchone()
    if not r:
        raise KeyError(f"증빙 없음: {key}")
    return {"id": r[0], "source": r[1], "raw": json.loads(r[2]), "proposal": json.loads(r[3]),
            "confirmed": json.loads(r[4]) if r[4] else None, "status": r[5], "hold": r[6], "event_id": r[7]}


def _raw_for(raw, key):
    """확인표 원문값 칸: 원문에서 그 칸에 해당하는 값."""
    if "칸" in raw:                     # 시트 원문(작업일보): 칸 이름으로 정리된 원문값
        return raw["칸"].get(key)
    m = re.match(r"^(원문품목|품목|수량|단위|단가)(\d+)$", key)
    if m:
        items = raw.get("품목들")
        if items is None:
            return raw.get(key)
        i = int(m.group(2)) - 1
        if i >= len(items) or m.group(1) == "단가":
            return None
        return {"원문품목": items[i]["원문"], "품목": items[i]["품명"], "수량": items[i]["수량"],
                "단위": items[i]["단위"]}[m.group(1)]
    alias = {"지급상대": "지급", "청구상대": "청구", "수요처": "상대", "문서상업체": "문서상업체"}
    return raw.get(key, raw.get(alias.get(key, ""), None))


def apply_changes(c, base, changes):
    """확정값 = 기준값 + 바뀐 칸. 품목을 바꾸고 단가는 그대로 두었으면, 이전 품목의 미확정 단가 제안을 지우고
    새 품목에 근거(같은 상대·품목의 직전 확정 단가)가 있을 때만 다시 제안한다."""
    final = dict(base)
    final.update(changes or {})
    for i in lines_of(final):
        code = final.get(f"품목{i}")
        if f"품목{i}" in (changes or {}) and code != base.get(f"품목{i}") and f"단가{i}" not in changes:
            cp = counterparty(final) if final.get("거래종류") in REQUIRED else None
            final[f"단가{i}"], why = last_price(c, cp, code, final.get("업무일"), basis=True) if code and cp else (None, None)
            final.setdefault("_근거", {})
            final["_근거"] = {**final["_근거"], f"단가{i}": why}
    if final.get("거래종류") == "출하":
        ask_public(final)
    if final.get("거래종류") == "매입" and not final.get("계정") and final.get("용도"):
        final["계정후보"] = account_case(c, final)
        if final["계정후보"]:
            note(final, "계정후보", f"같은 품목 + 같은 용도({final['용도']})로 확정한 계정")
    return final


def account_case(c, v):
    """계정 후보: 같은 품목 + 같은 실제 용도로 사용자가 확정한 계정. 공급자만 같다는 이유로는 가져오지 않는다."""
    mine = {v.get(f"품목{i}") or item_code_for(v, i) for i in lines_of(v)}
    for (x,) in c.execute("SELECT confirmed FROM doc WHERE status='확정' AND confirmed IS NOT NULL ORDER BY id DESC"):
        u = json.loads(x)
        if u.get("거래종류") == "매입" and u.get("계정") and u.get("용도") == v.get("용도") and \
                mine & {u.get(f"품목{i}") for i in lines_of(u)}:
            return u["계정"]
    return None


def item_code_for(v, i):
    """품목 코드가 비어 있고 분류가 확정되면 분류 + 품명으로 코드를 만든다(예: SUB.벽시계)."""
    name = (v.get(f"품명{i}") or v.get(f"원문품목{i}") or "").strip()
    return f"{v[f'분류{i}']}.{name[:30]}" if v.get(f"분류{i}") in ("SUB", "CHG") and name else None


def show(v):
    return "" if v is None else (f"{v:,.0f}" if isinstance(v, float) and v.is_integer() and abs(v) >= 1000 else str(v))


def sheet(c, key, changes=None):
    """확인표 내용(화면·명령줄 공용): 칸마다 원문값 · 제안값 · 제안 근거 · 확정값, 같은 거래 후보, 수행한 대조."""
    d = _doc(c, key)
    final = apply_changes(c, d["confirmed"] or d["proposal"], changes)
    keys = list(dict.fromkeys(list(d["proposal"]) + list(final) + [k for k in d["raw"].get("칸", {}) if k not in final]))
    keys = [k for k in keys if not k.startswith("_")]
    why = {**d["proposal"].get("_근거", {}), **final.get("_근거", {})}
    ev = d["event_id"] or (find_event(c, final) if final.get("거래종류") in REQUIRED else None)
    if final.get("거래종류") == "출하" and final.get("KPP실출하") in (None, "") and ev:
        n = c.execute("SELECT SUM(qty) FROM move WHERE event_id=? AND item_code='PLT.KPP'", (ev,)).fetchone()[0]
        if n:
            src = c.execute("SELECT source FROM event WHERE id=?", (ev,)).fetchone()[0]
            why["KPP실출하"] = f"기존 이동 {n:g}개({kpp_state(c, ev)[1] or src}) — 빈칸이면 그대로 둔다"
    missing = set(missing_keys(final))
    rows = []
    for k in keys:
        mark = "*" if final.get(k) != d["proposal"].get(k) else ("!" if k in missing else "")
        rows.append({"칸": k, "표시": mark, "질문": "어디에 쓰는 물품인가요?" if k == "용도" and not final.get(k) else "",
                     "원문값": _raw_for(d["raw"], k), "제안값": d["proposal"].get(k), "근거": why.get(k),
                     "확정값": final.get(k)})
    return {"doc": d, "final": final, "rows": rows, "missing": sorted(missing),
            "same": dup_candidates(c, final, d["id"], d["event_id"]), "checks": checks(c, d, final, ev)}


def table(c, key, changes=None):
    """확인표: 칸 | 원문값 | 제안값 | 확정값. 바꾼 칸은 *, 비어 있는 핵심값은 ! 로 표시한다."""
    t = sheet(c, key, changes)
    d = t["doc"]
    rows = [("칸", "원문값", "제안값", "확정값")]
    for r in t["rows"]:
        rows.append((r["표시"] + r["칸"] + (f" — {r['질문']}" if r["질문"] else ""), show(r["원문값"]), show(r["제안값"]),
                     show(r["확정값"]) + (f"   ← {r['근거']}" if r["근거"] else "")))
    w = [max(len(r[i]) for r in rows) for i in range(3)]
    out = [f"증빙 {key} · {d['source']} · {d['status']}" + (f" ({d['hold']})" if d["hold"] else "")]
    out += [" | ".join(r[i].ljust(w[i]) if i < 3 else r[i] for i in range(4)) for r in rows]
    for ev, why in t["same"]:
        out.append(f"같은 거래 후보: 거래 {ev} — {why}")
    if t["missing"]:
        out.append("핵심값 미확정 → 장부 반영 보류: " + ", ".join(t["missing"]))
    return "\n".join(out)


def dup_candidates(c, v, doc_id=None, linked=None):
    """저장 전에 보여 줄 같은 거래 후보: (거래 번호, 근거). 같은 종류·상대·번호면 같은 거래,
    번호가 다르거나 없어도 같은 날·상대·품목·수량이면 후보로만 알린다(별도 배차일 수 있음)."""
    kind = v.get("거래종류")
    if kind not in REQUIRED:
        return []
    out = []
    if linked:
        out.append((linked, "이 확인표는 이 거래의 정정용으로 열렸습니다"))
    ev = find_event(c, v)
    if ev and ev != linked:
        src = c.execute("SELECT source FROM event WHERE id=?", (ev,)).fetchone()[0]
        out.append((ev, f"같은 종류·상대·번호({v.get('전표번호')}) — 저장하면 이 거래에 증빙으로 연결, 바뀐 줄만 반영 · 출처 {src}"))
    if kind == "생산" or not v.get("업무일"):
        return out
    seen = {e for e, _ in out}
    for i in lines_of(v):
        code, qty = v.get(f"품목{i}"), v.get(f"수량{i}")
        if not code or qty in (None, ""):
            continue
        for e, no, src in c.execute(
                "SELECT DISTINCT e.id, e.no, e.source FROM event e JOIN party p ON p.id=e.party_id JOIN money m ON m.event_id=e.id"
                " WHERE e.kind=? AND e.date=? AND p.name=? AND m.item_code=? AND ABS(m.qty-?)<1e-6",
                (kind, v["업무일"], counterparty(v), code, float(qty))):
            if e not in seen:
                seen.add(e)
                out.append((e, f"같은 날·상대·품목·수량({code} {float(qty):g}), 번호 {no or '없음'} — 별도 배차인지 확인 · 출처 {src}"))
    return out


def checks(c, d, v, ev):
    """확인표에서 ETM이 수행한 대조와 수행하지 않은(확인되지 않은) 항목."""
    kind = v.get("거래종류")
    out = []
    if v.get("전표번호"):
        out.append(("같은 전표 검색(종류·상대·번호)", f"거래 {ev}와 같음" if ev else "없음 → 새 거래"))
    else:
        out.append(("같은 전표 검색", "번호 없음 → 확인 안 됨(같은 날·품목·수량 후보만 봄)"))
    for i in lines_of(v):
        if kind in ("매입", "출하") and v.get(f"품목{i}"):
            out.append((f"단가{i} 후보", (v.get("_근거") or {}).get(f"단가{i}") or d["proposal"].get("_근거", {}).get(f"단가{i}")
                        or "후보 없음 → 사용자 입력"))
    if kind == "생산":
        out.append(("시트 생산 기록(같은 날·품목)", "연결 후보를 칸에 채움 — 연결/별도는 사용자 선택"))
    if kind == "출하":
        out.append(("KPP 실출하", "상차 기록과 연결 안 됨 → 확인 대기" if v.get("KPP실출하") in (None, "") else "사용자 입력값"))
        if v.get("관급") == "예":
            out.append(("관급 주문 증빙", f"{v['주문증빙']}" if v.get("주문증빙") else "없음 → 청구 명세 확인 대기"))
    out.append(("시트 원장과 수량·금액 대조", "수행 안 함 — 확인되지 않음(월 정산 조회에서 시트와 비교)"))
    return out


def kpp_state(c, ev):
    """출하의 KPP 팔레트: (개수, 상태 문장). 확인표에서 실출하를 적은 적이 있으면 확인, 없으면 출처의 값."""
    n = c.execute("SELECT SUM(qty) FROM move WHERE event_id=? AND item_code='PLT.KPP'", (ev,)).fetchone()[0]
    said = [json.loads(x).get("KPP실출하") for (x,) in c.execute(
        "SELECT confirmed FROM doc WHERE event_id=? AND status='확정' AND confirmed IS NOT NULL ORDER BY id", (ev,))]
    said = [x for x in said if x not in (None, "")]
    if said:
        return n or 0, "실출하 확인"
    if n:
        src = c.execute("SELECT source FROM event WHERE id=?", (ev,)).fetchone()[0]
        return n, ("시트 이관값" if "!" in (src or "") else f"{src} 값") + " · 실출하 확인 대기"
    return 0, None


def event_values(c, ev):
    """정정용 확인표 값: 거래에 연결된 마지막 확정값. 확인표를 거치지 않은 거래(시트 이관)는 장부 기록에서 다시 만든다."""
    v = _event_values(c, ev, -1)
    if v:
        v.pop("_근거", None)
        return v, {}
    kind, date, no, party, site, source = c.execute(
        "SELECT e.kind, e.date, e.no, p.name, e.site_id, e.source FROM event e LEFT JOIN party p ON p.id=e.party_id"
        " WHERE e.id=?", (ev,)).fetchone()
    src = f"거래 {ev} 기록({source})"
    v, why = {"거래종류": kind, "업무일": date, "전표번호": no}, {}
    if kind not in ("매입", "출하"):
        raise ValueError(f"{kind} 거래는 정정 확인표를 아직 만들지 않습니다")
    units = {code: u for code, u in c.execute("SELECT item_code, unit FROM move WHERE event_id=? AND unit<>''", (ev,))}
    if kind == "출하":
        b, pj, s, ct = c.execute("SELECT pb.name, pj.name, s.name, s.contact FROM site s JOIN project pj ON pj.id=s.project_id"
                                 " JOIN party pb ON pb.id=pj.bill_party_id WHERE s.id=?", (site,)).fetchone()
        v.update({"청구상대": party or b, "수요처": pj, "현장": s, "현장담당": ct})
    else:
        v.update({"지급상대": party, "부가세": "별도"})
    lines = c.execute("SELECT m.id, m.item_code, m.qty, m.unit_price, m.price_state, m.due, m.method, m.vat, b.price_vat_incl, b.trim,"
                      " b.g2b_id, b.basis, (SELECT COUNT(*) FROM settle x WHERE x.money_id=m.id AND NOT x.cancelled)"
                      " FROM money m LEFT JOIN bill_spec b ON b.money_id=m.id WHERE m.event_id=? ORDER BY m.id", (ev,)).fetchall()
    public = any(r[11] is not None for r in lines)
    for i, (mid, code, qty, price, st, due, method, vat, pvi, trim, g2b, basis, paid) in enumerate(lines, 1):
        v[f"품목{i}"], v[f"수량{i}"], v[f"단위{i}"] = code, qty, units.get(code) or item_row(c, code)[3]
        v[f"단가{i}"] = (pvi if public else price) if st == "확정" else None
        if public:
            v[f"청구트림{i}"], v[f"식별번호{i}"] = trim, g2b
        if kind == "출하":
            v["청구예정일"] = due
        else:
            v["지급예정일"], v["결제수단"] = due, method
            v["지급상태"] = "완료" if paid else "미결"
            if not vat:
                v["부가세"] = "포함"
    for (code, qty, unit) in c.execute(           # 돈 줄이 없는 재고 이동(KPP 팔레트 제외)
            "SELECT item_code, qty, unit FROM move WHERE event_id=? AND item_code<>'PLT.KPP' AND item_code NOT IN"
            " (SELECT item_code FROM money WHERE event_id=? AND item_code IS NOT NULL)", (ev, ev)).fetchall():
        i = len(list(lines_of(v))) + 1
        v[f"품목{i}"], v[f"수량{i}"], v[f"단위{i}"], v[f"단가{i}"] = code, qty, unit or item_row(c, code)[3], None
    for k in list(v):
        why[k] = src
    if kind == "출하":
        v["관급"] = "예" if public else last_answer(c, "관급", v["청구상대"])
        if public:
            why["관급"] = "이관 기록의 청구 명세: " + next(r[11] for r in lines if r[11] is not None)
        elif v["관급"]:
            why["관급"] = f"같은 청구상대({v['청구상대']})의 지난 확정 답"
        v["KPP실출하"] = None
        if public:
            v.setdefault("주문증빙", None)
    return v, why


def drop_empty_lines(v):
    """직접입력에서 채우지 않은 마지막 품목 줄은 없는 줄로 본다."""
    n = list(lines_of(v))
    for i in reversed(n):
        if any(v.get(f"{k}{i}") not in (None, "") for k in ("품목", "수량", "단가", "원문품목", "품명")):
            break
        for k in [k for k in v if re.match(rf"^\D+{i}$", k)]:
            del v[k]


def lines_of(v, item="품목", qty="수량"):
    n = 1
    while f"{item}{n}" in v or f"{qty}{n}" in v:
        yield n
        n += 1


def missing_keys(v):
    kind = v.get("거래종류")
    if kind not in REQUIRED:
        return ["거래종류"]
    miss = [k for k in REQUIRED[kind] if not v.get(k)]
    for i in lines_of(v):
        if v.get(f"품목{i}") in (None, "") and item_code_for(v, i):
            pass                               # 분류 + 품명으로 코드를 만든다
        elif v.get(f"품목{i}") in (None, ""):
            miss.append(f"품목{i}")
        miss += [f"수량{i}"] if v.get(f"수량{i}") in (None, "") else []
        if kind == "매입" and v.get(f"단가{i}") is None and v.get("결제금액") is None:
            miss.append(f"단가{i}")
    if not list(lines_of(v)):
        miss.append("품목1")
    if kind == "생산":
        miss += [f"MIX수{i}" for i in lines_of(v, "배합", "MIX수") if v.get(f"MIX수{i}") in (None, "")]
        miss += [f"투입품목{i}" for i in lines_of(v, "투입품목", "투입수량") if not v.get(f"투입품목{i}")]
        miss += [f"배합기준({m})" for m in v.get("배합없음", [])]
    return miss


# -- 3. 확정 · 반영 -----------------------------------------------------------------
def confirm(c, key, changes=None, link_event=None, hold=None):
    """확인표를 확정한다. 반환: 반영 결과(추가·삭제된 줄 수). 핵심값이 비면 보류로 남기고 반영하지 않는다."""
    d = _doc(c, key)
    with c:
        if hold:
            c.execute("UPDATE doc SET status='보류', hold_reason=? WHERE id=?", (hold, d["id"]))
            return {"status": "보류", "hold": hold}
        if link_event:     # 사용자가 같은 거래로 확인한 원문: 증빙만 연결하고 장부는 건드리지 않는다
            c.execute("UPDATE doc SET status='확정', hold_reason=NULL, event_id=?, confirmed=? WHERE id=?",
                      (link_event, json.dumps(d["confirmed"] or d["proposal"], ensure_ascii=False), d["id"]))
            return {"status": "확정", "event_id": link_event, "linked": True, **_zero()}
        final = apply_changes(c, d["confirmed"] or d["proposal"], changes)
        drop_empty_lines(final)
        if final.get("거래종류") == "생산":
            snap_recipe(c, final)
        for i in lines_of(final):              # 분류 + 품명으로 만든 품목 코드를 확정값에 남긴다
            if not final.get(f"품목{i}") and item_code_for(final, i):
                final[f"품목{i}"] = item_code_for(final, i)
        miss = missing_keys(final)
        c.execute("UPDATE doc SET confirmed=? WHERE id=?", (json.dumps(final, ensure_ascii=False), d["id"]))
        if miss:
            reason = "핵심값 미확정: " + ", ".join(miss)
            c.execute("UPDATE doc SET status='보류', hold_reason=? WHERE id=?", (reason, d["id"]))
            return {"status": "보류", "hold": reason}
        ev = d["event_id"] or find_event(c, final)
        if ev:     # 이미 있는 거래: 이번 증빙에 없는 값(빈칸)은 기존 확정값을 지우지 않는다
            base = _event_values(c, ev, d["id"])
            final = {**base, **{k: x for k, x in final.items() if x not in (None, "")}}
            miss = missing_keys(final)
            if miss:
                raise ValueError("핵심값 미확정: " + ", ".join(miss))
        ev, rep = post(c, ev, final, key)
        wait = [f"{code} {memo}" for code, memo in c.execute(
            "SELECT item_code, memo FROM covered WHERE event_id=? AND state='확인 대기'", (ev,))]
        if wait:
            rep["확인 대기"] = wait
        for i in lines_of(final):      # DEX가 판독한 원문 품명도 기억한다(다음 판독에 같은 표기로 나온다)
            remember_alias(c, final.get(f"품목{i}") or item_code_for(final, i), d["proposal"].get(f"원문품목{i}"),
                           counterparty(final))
        c.execute("UPDATE doc SET status='확정', hold_reason=NULL, event_id=? WHERE id=?", (ev, d["id"]))
        return {"status": "확정", "event_id": ev, **rep}


def last_answer(c, key, bill):
    """같은 청구상대로 사용자가 지난번에 확정한 답(예: 관급 여부). 없으면 None — 확인표에서 묻는다."""
    if not bill:
        return None
    for (x,) in c.execute("SELECT confirmed FROM doc WHERE status='확정' AND confirmed IS NOT NULL ORDER BY id DESC"):
        v = json.loads(x)
        if v.get("거래종류") == "출하" and v.get("청구상대") == bill and v.get(key):
            return v[key]
    return None


def ask_public(v):
    """관급이면 확인표에 청구 명세 칸(트림·나라장터 식별번호·주문 증빙)을 빈칸으로 연다. 값은 사용자가 주문 증빙을 보고 채운다."""
    if v.get("관급") == "예":
        for i in lines_of(v):
            v.setdefault(f"청구트림{i}", None)
            v.setdefault(f"식별번호{i}", None)
        v.setdefault("주문증빙", None)


def prefill_candidates(c, v, ev=None):
    """생산: 같은 날 다른 출처의 같은 품목 생산을 '연결후보{줄}'로 미리 채운다. 자동 연결은 하지 않는다.
    사용자는 확인표에서 연결{줄} = 연결(후보 승인) 또는 별도만 고르면 된다."""
    for i in lines_of(v):
        code = v.get(f"품목{i}")
        if not code or not v.get("업무일"):
            continue
        found = other_source(c, "생산", v["업무일"], ev, code, "in")
        if found:
            unit = item_row(c, code)[3] if item_row(c, code) else ""
            v[f"연결후보{i}"] = "; ".join(f"{src} · {q:g}{'㎡' if unit == 'M2' else unit}" for _, src, q in found)
            v.setdefault(f"연결{i}", None)


def recipe_on(c, mix, date):
    """그날 적용한 배합: 적용 시작일이 생산일 이전인 것 중 가장 늦은 것."""
    r = c.execute("SELECT MAX(valid_from) FROM recipe WHERE mix_code=? AND valid_from<=?", (mix, date)).fetchone()
    if r[0] is None:
        return None
    return {code: kg for code, kg in c.execute("SELECT item_code, kg FROM recipe WHERE mix_code=? AND valid_from=?",
                                                (mix, r[0]))}


def snap_recipe(c, v):
    """확정할 때 그날의 배합을 확정값에 함께 남긴다. 나중에 RCP가 바뀌어도 이 생산의 차감량은 바뀌지 않는다."""
    snap, none = dict(v.get("배합기준") or {}), []
    for i in lines_of(v, "배합", "MIX수"):
        mix = v.get(f"배합{i}")
        if mix and mix not in snap:
            r = recipe_on(c, mix, v["업무일"])
            if r:
                snap[mix] = r
            else:
                none.append(mix)
    v["배합기준"] = snap
    if none:
        v["배합없음"] = none
    else:
        v.pop("배합없음", None)


def _event_values(c, ev, except_doc):
    """거래에 이미 연결된 증빙 중 가장 최근 확정값."""
    r = c.execute("SELECT confirmed FROM doc WHERE event_id=? AND id<>? AND status='확정' AND confirmed IS NOT NULL"
                  " ORDER BY id DESC LIMIT 1", (ev, except_doc)).fetchone()
    return json.loads(r[0]) if r else {}


def _zero():
    return {"moves_added": 0, "moves_removed": 0, "money_added": 0, "money_removed": 0, "settle_added": 0, "facts_added": 0, "covers_added": 0}


def counterparty(v):
    return {"매입": v.get("지급상대"), "출하": v.get("청구상대")}.get(v["거래종류"])


def find_event(c, v):
    """같은 거래 = 같은 종류·상대·전표(송장)번호. 번호가 없으면 새 거래로 본다(별도 배차는 각각 유지)."""
    if not v.get("전표번호"):
        return None
    if v["거래종류"] == "생산":       # 생산 = 같은 라인·날짜의 작업일보 하나
        r = c.execute("SELECT id FROM event WHERE kind='생산' AND no=?", (v["전표번호"],)).fetchone()
        return r[0] if r else None
    r = c.execute("SELECT e.id FROM event e JOIN party p ON p.id=e.party_id WHERE e.kind=? AND e.no=? AND p.name=?",
                  (v["거래종류"], v["전표번호"], counterparty(v))).fetchone()
    return r[0] if r else None


def base_qty(c, code, qty, unit):
    _, _, _, bu, conv = item_row(c, code)
    if not unit or unit == bu:
        return qty
    f = json.loads(conv or "{}").get(unit)
    return qty * f if f else None


def desired(c, v, site, ev=None):
    """확정값이 뜻하는 가치 이동과 돈, 기록값."""
    if v["거래종류"] == "생산":
        return production(c, v, ev)
    moves, money, settle = [], [], None
    kind, cp = v["거래종류"], party_id(c, counterparty(v), "지급상대" if v["거래종류"] == "매입" else "채무자")
    for i in lines_of(v):
        code = v.get(f"품목{i}") or item_code_for(v, i)
        qty, unit, price = float(v[f"수량{i}"]), v.get(f"단위{i}"), v.get(f"단가{i}")
        ensure_item(c, code, v.get(f"원문품목{i}"))
        remember_alias(c, code, v.get(f"원문품목{i}"), counterparty(v))
        typ = item_row(c, code)[2]
        stocked = typ not in ("SUB", "CHG", "S")             # 부자재·용역·비용은 재고 이동 없음
        if kind == "매입":
            if stocked:
                moves.append((code, qty, unit or "", base_qty(c, code, qty, unit), f"supplier:{cp}", "factory",
                              "KPP" if typ == "RNT" else "own"))
            if price is not None:
                amt = round(qty * float(price))
            else:                                           # 결제금액만 있는 구매(카드 등)
                amt = float(v["결제금액"]) if len(list(lines_of(v))) == 1 else 0
            vat = round(amt * 0.1) if v.get("부가세") == "별도" else 0
            money.append((cp, "AP", code, qty, price, "확정", None, amt, vat, v.get("지급예정일"), v.get("결제수단")))
        else:
            if stocked:     # 기본 단위와 같으면 단위 칸은 비워 둔다(시트 이관 기록과 같은 모양)
                u = "" if unit in (None, "", item_row(c, code)[3]) else unit
                moves.append((code, qty, u, base_qty(c, code, qty, unit), "factory", f"site:{site}", "own"))
            if code == "PLT.KPP":
                continue
            state, pending = ("확정", None) if price is not None else ("미결", "단가")
            if v.get("관급") == "예" and price is not None:   # 관급 단가는 VAT 포함: VAT를 다시 더하지 않는다
                total = round(qty * float(price))
                amt = round(total / 1.1)
                money.append((cp, "AR", code, qty, round(float(price) / 1.1, 4), state, pending, amt, total - amt,
                              v.get("청구예정일"), None))
                continue
            amt = round(qty * float(price)) if price is not None else 0
            money.append((cp, "AR", code, qty, price, state, pending, amt, round(amt * 0.1), v.get("청구예정일"), None))
    if kind == "출하":
        kpp = v.get("KPP실출하")
        if kpp not in (None, ""):          # 사용자가 실출하 개수를 적었을 때만 팔레트 이동을 그 값으로 맞춘다(0 = 이동 없음)
            if float(kpp):
                moves.append(("PLT.KPP", float(kpp), "EA", float(kpp), "factory", f"site:{site}", "KPP"))
        elif ev:                           # 빈칸 = 아직 확인 전: 기존 이동(시트 이관값 등)을 그대로 둔다
            moves += [(code, q, u, bq, fr, f"site:{site}", ow) for code, q, u, bq, fr, ow in c.execute(
                "SELECT item_code, qty, unit, base_qty, from_loc, owner FROM move WHERE event_id=? AND item_code='PLT.KPP'"
                " ORDER BY id", (ev,))]
    if kind == "매입" and v.get("지급상태") == "완료":
        settle = (v.get("결제일") or v["업무일"], v.get("결제수단"))
    return moves, money, settle, [], []


def other_source(c, kind, date, ev, item, direction):
    """같은 날 다른 출처(확인표를 거치지 않은 시트 이관 등)로 들어온 같은 품목의 가치 이동. 다른 거래가 이미 연결한 것은 뺀다.
    반환: [(거래 id, 출처, 기본 단위 수량)]"""
    to_f = direction == "in"
    return c.execute(
        "SELECT e.id, e.source, SUM(m.base_qty) FROM event e JOIN move m ON m.event_id=e.id"
        " WHERE e.kind=? AND e.date=? AND e.id<>? AND m.item_code=? AND " +
        ("m.to_loc='factory'" if to_f else "m.from_loc='factory'") +
        " AND e.source NOT IN (SELECT doc_key FROM doc)"
        " AND NOT EXISTS (SELECT 1 FROM covered x WHERE x.by_event_id=e.id AND x.item_code=m.item_code AND x.event_id<>?)"
        " GROUP BY e.id ORDER BY e.id", (kind, date, ev or -1, item, ev or -1)).fetchall()


def production(c, v, ev=None):
    """생산 1건: 완제품 증가(성형량), 배합 × MIX 수만큼 원자재 차감, 직접 투입 원자재 차감.
    작업시간·큐빙·포장 팔레트는 기록값(재고·돈 변화 없음)."""
    moves, facts, covers = [], [], []
    day = v["업무일"]
    used, hold = set(), False
    lines = list(lines_of(v))
    for i in lines:
        code, qty, unit = v[f"품목{i}"], float(v[f"수량{i}"]), v.get(f"단위{i}")
        ensure_item(c, code, v.get(f"원문품목{i}"))
        bq = base_qty(c, code, qty, unit)
        # 같은 날 다른 출처(시트 4.생산매입)의 같은 품목 생산은 대조 후보다. 날짜·품목·수량만으로는 같은 생산이라고 단정하지 않는다
        found = [f for f in other_source(c, "생산", day, ev, code, "in") if f[0] not in used]
        choice = v.get(f"연결{i}")          # 사용자 확인: '연결'(미리 채운 후보 승인), 원천 행(예: '4.생산매입!588'), '별도'
        if choice == "연결":
            cand = [x.split(" · ")[0] for x in (v.get(f"연결후보{i}") or "").split("; ") if x]
            choice = cand[0] if len(cand) == 1 else None
        if choice == "별도" or (not choice and not found):
            moves.append((code, qty, unit or "", bq, "production", "factory", "own"))
        elif choice:
            hit = [f for f in found if f[1] == choice]
            if hit and abs((hit[0][2] or 0) - bq) < 1e-6:
                used.add(hit[0][0])
                covers.append((code, bq, hit[0][0], "연결", f"{choice}에 이미 반영(사용자 확인)"))
            else:
                hold = True
                covers.append((code, bq, hit[0][0] if hit else None, "확인 대기",
                               f"지정한 원천 {choice}: " + ("수량 다름" if hit else "후보에 없음")))
        else:
            hold = True
            covers.append((code, bq, found[0][0], "확인 대기",
                           f"같은 날 같은 품목 후보: {', '.join(f'{f[1]} {f[2]:g}' for f in found)}. "
                           f"같은 생산인지 확인 필요(연결{i} = 연결 또는 별도)"))
    use = Counter()
    for i in lines_of(v, "배합", "MIX수"):
        n = float(v[f"MIX수{i}"])
        for code, kg in v["배합기준"][v[f"배합{i}"]].items():
            use[code] += kg * n
    for i in lines_of(v, "투입품목", "투입수량"):
        code = find_item(c, v[f"투입품목{i}"]) or v[f"투입품목{i}"]
        ensure_item(c, code, v.get(f"투입원문{i}"))
        use[code] += base_qty(c, code, float(v[f"투입수량{i}"]), v.get(f"투입단위{i}")) or 0
    for code, kg in sorted(use.items()):
        kg = round(kg, 6)
        if hold:      # 완제품 대조가 끝나지 않으면 그 생산 범위의 원자재 차감도 보류한다
            covers.append((code, kg, None, "확인 대기", "완제품 대조 확인 대기 중이라 차감 보류"))
            continue
        # 같은 날 시트(2.비용 원가용 등)로 들어온 차감과 대조: 같으면 연결, 없으면 누락이므로 한 번 추가, 다르면 확인 대기
        found = other_source(c, "사용", day, ev, code, "out")
        have = sum(f[2] or 0 for f in found)
        srcs = ", ".join(f[1] for f in found)
        if not found:
            moves.append((code, kg, "KG", kg, "factory", "consumed", "own"))
        elif abs(have - kg) <= max(0.005 * kg, 0.5):
            covers.append((code, kg, found[0][0], "연결", f"{srcs}에 이미 반영"))
        else:
            covers.append((code, kg, found[0][0], "확인 대기", f"수량 충돌: {srcs} {have:g}KG / 작업일보 {kg:g}KG"))
    for key, name, unit in (("가동시간", "작업시간(가동)", "HR"), ("비가동시간", "작업시간(비가동)", "HR"),
                            ("계획정지시간", "작업시간(계획정지)", "HR"), ("오버타임시간", "작업시간(오버타임)", "HR"),
                            ("수당", "수당", "건"), ("포장팔레트", "포장 팔레트", "EA")):
        if v.get(key) not in (None, ""):
            facts.append((name, None, float(v[key]), unit, ""))
    for i in lines_of(v, "큐빙품목", "큐빙수량"):
        facts.append(("큐빙", v.get(f"큐빙품목{i}"), float(v[f"큐빙수량{i}"]), v.get(f"큐빙단위{i}") or "",
                      v.get(f"큐빙원문{i}") or ""))
    return moves, [], None, facts, covers


def post(c, ev, v, key):
    site = site_id(c, v["청구상대"], v["수요처"], v["현장"], v.get("현장담당")) if v["거래종류"] == "출하" else None
    cp = party_id(c, counterparty(v))
    if ev is None:
        ev = c.execute("INSERT INTO event(no,date,kind,party_id,site_id,source,memo) VALUES (?,?,?,?,?,?,?)",
                       (v.get("전표번호"), v["업무일"], v["거래종류"], cp, site, key,
                        " ".join(f"{k} {v[k]}" for k in ("차량",) if v.get(k)))).lastrowid
    else:
        c.execute("UPDATE event SET no=?, date=?, party_id=?, site_id=? WHERE id=?",
                  (v.get("전표번호"), v["업무일"], cp, site, ev))
    moves, money, settle, facts, covers = desired(c, v, site, ev)
    rep = _zero()
    old_basis = c.execute("SELECT b.basis FROM bill_spec b JOIN money m ON m.id=b.money_id WHERE m.event_id=? LIMIT 1",
                          (ev,)).fetchone()
    old_basis = re.sub(r"^(주문 증빙 없음|주문 증빙 .*?)( · |$)", "", old_basis[0]) if old_basis else ""
    # 가치 이동: 바뀐 줄만 지우고 더한다. 청구 정보만 고치면 재고는 그대로다
    have = {}
    for mid, *t in c.execute("SELECT id, item_code, qty, unit, base_qty, from_loc, to_loc, owner FROM move WHERE event_id=?", (ev,)):
        have.setdefault(tuple(t), []).append(mid)
    want = Counter(tuple(m) for m in moves)
    for t, ids in have.items():
        extra = len(ids) - want.get(t, 0)
        for mid in ids[:max(extra, 0)]:
            c.execute("DELETE FROM move WHERE id=?", (mid,)); rep["moves_removed"] += 1
    for t, n in want.items():
        for _ in range(n - len(have.get(t, []))):
            c.execute("INSERT INTO move(event_id,item_code,qty,unit,base_qty,from_loc,to_loc,owner) VALUES (?,?,?,?,?,?,?,?)",
                      (ev, *t)); rep["moves_added"] += 1
    # 돈: 완결 기록이 없는 줄만 맞춘다
    cols = "party_id, dir, item_code, qty, unit_price, price_state, pending, amount, vat, due, method"
    have = {}
    for mid, *t in c.execute(f"SELECT id, {cols} FROM money WHERE event_id=?", (ev,)):
        have.setdefault(tuple(t), []).append(mid)
    want = Counter(tuple(m) for m in money)
    for t, ids in have.items():
        for mid in ids[:max(len(ids) - want.get(t, 0), 0)]:
            if c.execute("SELECT 1 FROM settle WHERE money_id=? AND NOT cancelled", (mid,)).fetchone():
                raise ValueError(f"완결된 돈 줄은 고칠 수 없습니다(money {mid}). 완결 취소 후 다시 확정하세요.")
            c.execute("DELETE FROM bill_spec WHERE money_id=?", (mid,))
            c.execute("DELETE FROM money WHERE id=?", (mid,)); rep["money_removed"] += 1
    for t, n in want.items():
        for _ in range(n - len(have.get(t, []))):
            c.execute(f"INSERT INTO money(event_id,{cols}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (ev, *t))
            rep["money_added"] += 1
    # 관급 청구 명세: 돈 줄(내부 SKU)마다 트림·식별번호·VAT 포함 단가. 주문 증빙이 없으면 확인 대기
    c.execute("DELETE FROM bill_spec WHERE money_id NOT IN (SELECT id FROM money)")
    if v.get("관급") != "예":       # 관급이 아니면 청구 명세가 없다
        c.execute("DELETE FROM bill_spec WHERE money_id IN (SELECT id FROM money WHERE event_id=?)", (ev,))
    if v["거래종류"] == "출하" and v.get("관급") == "예":
        spec = {}
        for i in lines_of(v):
            spec.setdefault(v[f"품목{i}"], []).append(i)
        for mid, code in c.execute("SELECT id, item_code FROM money WHERE event_id=? AND dir='AR' ORDER BY id", (ev,)).fetchall():
            i = (spec.get(code) or [None]).pop(0) if spec.get(code) else None
            if i is None:
                continue
            trim, g2b = v.get(f"청구트림{i}"), v.get(f"식별번호{i}")
            proof = v.get("주문증빙")
            st = "확정" if proof and trim and g2b else "확인 대기"
            basis = (f"주문 증빙 {proof}" if proof else "주문 증빙 없음") + (f" · {old_basis}" if old_basis else "")
            c.execute("INSERT OR REPLACE INTO bill_spec(money_id,trim,g2b_id,price_vat_incl,state,basis) VALUES (?,?,?,?,?,?)",
                      (mid, trim, g2b, v.get(f"단가{i}"), st, basis))
    # 기록값: 바뀐 줄만 맞춘다
    have = {}
    for fid, *t in c.execute("SELECT id, name, item_code, qty, unit, memo FROM fact WHERE event_id=?", (ev,)):
        have.setdefault(tuple(t), []).append(fid)
    want = Counter(tuple(f) for f in facts)
    rep.setdefault("facts_added", 0)
    for t, ids in have.items():
        for fid in ids[:max(len(ids) - want.get(t, 0), 0)]:
            c.execute("DELETE FROM fact WHERE id=?", (fid,))
    for t, n in want.items():
        for _ in range(n - len(have.get(t, []))):
            c.execute("INSERT INTO fact(event_id,name,item_code,qty,unit,memo) VALUES (?,?,?,?,?,?)", (ev, *t))
            rep["facts_added"] += 1
    # 다른 출처 연결: 바뀐 줄만 맞춘다
    have = {}
    for cid, *t in c.execute("SELECT id, item_code, qty, by_event_id, state, memo FROM covered WHERE event_id=?", (ev,)):
        have.setdefault(tuple(t), []).append(cid)
    want = Counter(tuple(x) for x in covers)
    for t, ids in have.items():
        for cid in ids[:max(len(ids) - want.get(t, 0), 0)]:
            c.execute("DELETE FROM covered WHERE id=?", (cid,))
    for t, n in want.items():
        for _ in range(n - len(have.get(t, []))):
            c.execute("INSERT INTO covered(event_id,item_code,qty,by_event_id,state,memo) VALUES (?,?,?,?,?,?)", (ev, *t))
            rep["covers_added"] += 1
    if settle:
        for mid, total in c.execute("SELECT id, amount+vat FROM money WHERE event_id=? AND dir='AP'", (ev,)).fetchall():
            if not c.execute("SELECT 1 FROM settle WHERE money_id=? AND NOT cancelled", (mid,)).fetchone():
                c.execute("INSERT INTO settle(money_id,date,amount,method,memo) VALUES (?,?,?,?,?)",
                          (mid, settle[0], total, settle[1], "확정 시 결제 완료")); rep["settle_added"] += 1
    return ev, rep


# -- 4. 거래 상세 --------------------------------------------------------------------
def detail(c, ev):
    """거래 상세를 몇 줄의 문장으로."""
    e = c.execute("SELECT e.kind, e.date, e.no, p.name, e.site_id FROM event e LEFT JOIN party p ON p.id=e.party_id"
                  " WHERE e.id=?", (ev,)).fetchone()
    if not e:
        return f"거래 {ev} 없음"
    kind, date, no, party, site = e
    out = [f"거래 {ev} · {kind} · {date}" + (f" · 번호 {no}" if no else "") + (f" · {party}" if party else "")]
    if site:
        b, pj, s, ct = c.execute("SELECT pb.name, pj.name, s.name, s.contact FROM site s JOIN project pj ON pj.id=s.project_id"
                                 " JOIN party pb ON pb.id=pj.bill_party_id WHERE s.id=?", (site,)).fetchone()
        out.append(f"출하처: {b} / {pj} / {s}" + (f" · 현장담당 {ct}" if ct else ""))
    docs = c.execute("SELECT doc_key, source FROM doc WHERE event_id=? ORDER BY id", (ev,)).fetchall()
    out.append("증빙: " + ", ".join(f"{k} ({s})" for k, s in docs))
    acct = [json.loads(x)["계정"] for (x,) in c.execute("SELECT confirmed FROM doc WHERE event_id=? AND confirmed IS NOT NULL", (ev,))
            if json.loads(x).get("계정")]
    if acct:
        out.append(f"계정: {acct[-1]}")
    for code, name, typ, qty, unit, bq, bu, owner, src in c.execute(
            "SELECT m.item_code, i.name, i.type, m.qty, m.unit, m.base_qty, i.base_unit, m.owner, m.from_loc FROM move m"
            " JOIN item i ON i.code=m.item_code WHERE m.event_id=? ORDER BY m.id", (ev,)):
        own = f" (소유 {owner})" if owner != "own" else ""
        sign = "−" if src == "factory" else "+"
        word = "원자재 차감" if kind == "생산" and src == "factory" else ("완제품" if kind == "생산" else "품목")
        out.append(f"{word}: {name} ({code}) {qty:,.6g} {unit or bu} → 공장 재고 {sign}{bq:,.6g} {bu}{own}")
    for code, name, q, st, memo in c.execute(
            "SELECT x.item_code, i.name, x.qty, x.state, x.memo FROM covered x JOIN item i ON i.code=x.item_code"
            " WHERE x.event_id=? ORDER BY x.id", (ev,)):
        tail = "추가 반영 0" if st == "연결" else "반영 보류(확인 대기)"
        out.append(f"{'완제품' if q and item_row(c, code)[2] != 'MAT' else '원자재'}: {name} ({code}) {q:,.6g} → {memo}, {tail}")
    if kind == "생산":
        conf = [json.loads(x) for (x,) in c.execute("SELECT confirmed FROM doc WHERE event_id=? AND status='확정'", (ev,))]
        if conf:
            v = conf[-1]
            mixes = ", ".join(f"{v[f'배합{i}']} × {v[f'MIX수{i}']:g}" for i in lines_of(v, "배합", "MIX수"))
            out.append(f"배합 근거: {mixes} (확정 시점의 RCP: " + "; ".join(
                f"{m} " + ", ".join(f"{k.split('.')[-1]} {kg:g}" for k, kg in r.items()) for m, r in v["배합기준"].items()) + " KG/MIX)")
        hours = {n: q for n, q in c.execute("SELECT name, qty FROM fact WHERE event_id=? AND name LIKE '작업시간%'", (ev,))}
        if hours:
            out.append("생산팀 작업시간: " + ", ".join(f"{n[5:-1]} {q:g}시간" for n, q in hours.items()) + " (내부 채무 산정 근거, 금액은 지급 기준 확정 후)")
        for n, code, q, u, memo in c.execute("SELECT name, item_code, qty, unit, memo FROM fact WHERE event_id=?"
                                             " AND name NOT LIKE '작업시간%' ORDER BY id", (ev,)):
            what = code or f"품목 미확인({memo})"
            out.append(f"{n}: {what + ' ' if n == '큐빙' else ''}{q:g} {u} → 재고 증감 0")
    for code, name, qty in c.execute(
            "SELECT m.item_code, i.name, m.qty FROM money m JOIN item i ON i.code=m.item_code WHERE m.event_id=?"
            " AND NOT EXISTS (SELECT 1 FROM move x WHERE x.event_id=m.event_id AND x.item_code=m.item_code)", (ev,)):
        out.append(f"품목: {name} ({code}) {qty:g} → 재고 이동 없음(재고 관리 제외)")
    if kind == "출하":
        n, st = kpp_state(c, ev)
        out.append(f"KPP 팔레트: {n:g}개 · {st}" if st else "KPP 팔레트: 실출하 개수 확인 대기(상차 기록)")
    for mid, d, name, amt, vat, due, state, pending, method in c.execute(
            "SELECT m.id, m.dir, p.name, m.amount, m.vat, m.due, m.price_state, m.pending, m.method FROM money m"
            " LEFT JOIN party p ON p.id=m.party_id WHERE m.event_id=? ORDER BY m.id", (ev,)):
        paid = c.execute("SELECT COALESCE(SUM(amount),0), MAX(date), MAX(method) FROM settle WHERE money_id=? AND NOT cancelled",
                         (mid,)).fetchone()
        st = "완료" if paid[0] >= amt + vat - 0.5 else ("일부 완료" if paid[0] else "미결")
        word = "채권" if d == "AR" else "채무"
        line = f"{word}: {name} {amt:,.0f}원" + (f" + 부가세 {vat:,.0f}원" if vat else "") + f" · {st}"
        if st == "완료":
            line += f" ({paid[1]} {paid[2] or ''})".rstrip()
        elif due:
            line += f" · 예정일 {due}"
        if state == "미결":
            line += f" · 단가 미결({pending})"
        out.append(line)
        b = c.execute("SELECT trim, g2b_id, price_vat_incl, state, basis FROM bill_spec WHERE money_id=?", (mid,)).fetchone()
        if b:
            out.append(f"  청구 명세: 트림 {b[0] or '-'} · 식별번호 {b[1] or '-'} · VAT 포함 단가 {b[2] or 0:,.0f}원 · {b[3]} ({b[4]})")
    return "\n".join(out)


def same_site(c, main, other, memo):
    """같은 하차지로 확인된 표기를 대표 하차지에 묶는다(조회에서 한 줄). 같은 사업 안에서만."""
    a = c.execute("SELECT id, project_id FROM site WHERE name=?", (main,)).fetchall()
    b = c.execute("SELECT id, project_id FROM site WHERE name=?", (other,)).fetchall()
    pairs = [(x, y) for x, px in a for y, py in b if px == py and x != y]
    if len(pairs) != 1:
        raise ValueError(f"같은 사업 안의 하차지 한 쌍을 찾지 못함: {main} / {other}")
    with c:
        c.execute("INSERT OR REPLACE INTO same_site(site_id, main_site_id, memo) VALUES (?,?,?)", (pairs[0][1], pairs[0][0], memo))
    return pairs[0]


# -- CLI ---------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(description="ETM 기록 → 확인표 → 저장 → 거래 상세")
    ap.add_argument("--db", required=True, help="시험용 SQLite 경로(없으면 새로 만든다)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("receive", help="DEX 결과 붙여넣기 또는 직접입력(JSON)")
    s.add_argument("--key", required=True)
    s.add_argument("--dex", help="DEX v0.3 처리결과 한 줄 (- 이면 표준입력)")
    s.add_argument("--json", help="직접입력 값 JSON")
    s.add_argument("--source", default=None)
    s = sub.add_parser("table", help="확인표 보기")
    s.add_argument("--key", required=True)
    s = sub.add_parser("confirm", help="확정(바뀐 칸만 --set 칸=값)")
    s.add_argument("--key", required=True)
    s.add_argument("--set", action="append", default=[], metavar="칸=값")
    s.add_argument("--link", type=int, help="같은 거래로 확인한 원문: 거래 번호에 증빙만 연결")
    s.add_argument("--hold", help="보류 사유")
    s = sub.add_parser("show", help="거래 상세")
    s.add_argument("event", type=int)
    s = sub.add_parser("month", help="월 정산 조회 (상차월·청구상대)")
    s.add_argument("--month", required=True)
    s.add_argument("--bill", required=True)
    a = ap.parse_args(argv)
    c = connect(a.db)
    if a.cmd == "receive":
        dex = sys.stdin.read().strip() if a.dex == "-" else a.dex
        with c:
            receive(c, a.key, dex, a.source or ("직접입력" if a.json else "DEX v0.3"),
                    json.loads(a.json) if a.json else None)
        print(table(c, a.key))
    elif a.cmd == "table":
        print(table(c, a.key))
    elif a.cmd == "confirm":
        ch = {}
        for kv in a.set:
            k, _, val = kv.partition("=")
            try:
                ch[k] = json.loads(val)
            except ValueError:
                ch[k] = val
        r = confirm(c, a.key, ch, a.link, a.hold)
        print(json.dumps(r, ensure_ascii=False))
        if r.get("event_id"):
            print(detail(c, r["event_id"]))
    elif a.cmd == "show":
        print(detail(c, a.event))
    elif a.cmd == "month":
        from .queries import month_bill_text
        print(month_bill_text(c, a.month, a.bill))


if __name__ == "__main__":
    main()
