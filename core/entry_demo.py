"""착수 지시서의 통과 기준 세 사례를 시험용 DB에서 재현한다.

실행: python3 -m core.entry_demo --db /tmp/etm_entry.db     (DB는 새로 만든다)

입력은 ETM.MAIN LOG 탭의 DEX v0.3 실제 데이터와 GEO 통합관리 최신본 3.출고 행이다.
전화번호는 가렸다(판독 결과의 다른 값은 그대로).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import entry as E
from . import workday as W

FIX = Path(__file__).resolve().parent.parent / "tests" / "fixtures"

# 기준정보 (ETM.MAT, SKU). 성신 SDC08은 성신에 한정한 별칭이다
ITEMS = [
    ("MAT.AGG.SIL4", "규사#4", "MAT", "KG", {"TON": 1000}, ["규사#4", "규사 4호", "SLC4", "성신:SDC08"]),
    ("P.ILP.I80N.RED", "소형고압 I80T 레드", "P", "M2", {}, []),
    ("P.ILP.I80N.GRY", "소형고압 I80T 그레이", "P", "M2", {}, []),
    ("PLT.KPP", "KPP 팔레트 P10", "RNT", "EA", {}, ["P10"]),
    ("P.PV.226N.GRY", "인조화강 226T.보통 그레이", "P", "M2", {}, []),
    ("P.PV.226P.GRY", "인조화강 226T.투수 그레이", "P", "M2", {}, []),
    ("C.PV.126P.GRY", "인조화강 126T.투수 그레이(상품)", "C", "M2", {}, []),
] + [(code, name, "MAT", "KG", {"TON": 1000}, []) for code, name in (
    ("MAT.CEM.OPC", "OPC"), ("MAT.CEM.WHC", "백시멘트"), ("MAT.AGG.RCA", "순환골재"), ("MAT.AGG.SAND", "모래"),
    ("MAT.AGG.8MM", "8MM"), ("MAT.AGG.SIL5", "규사#5"), ("MAT.AGG.PLS", "미장사"), ("MAT.PIG.IVR", "아이보리 안료"))]

DEX = {
    # DATA.거래 2026.11.11 탭 2번째 (LOG: DEX 2026.11.11 탭 2번째 · 성신 규사 4호)
    "DEX 2026.11.11#2": "DEX v0.3 처리결과: [원자재 매입 · 거래명세서] 돈 채무 · 가치 소모 | 업무일 2026-11-11(입고일) | "
                        "번호 20261110100448478737 26 | 문서 주식회사 성 신 → 상대 성신 | 지급 성신 | SDC08 30.33톤 | 차량 2618 | "
                        "기사 010-****-5973 | 확인: 품목1 SKU 확인, 번호 확인, 차량번호 확인",
    # DATA.거래 2026.11.10 탭 1번째: 20261110-02 귀속 미확정 (LOG: 11/10 탭 1번째)
    "DEX 2026.11.10#1": "DEX v0.3 처리결과: [판단 불가 · 거래명세서] 돈 해당없음 · 가치 해당없음 | 근거: 블록·팔레트 품목의 명세서이나 "
                        "발행처가 우리 회사가 아니고, 수요처(주식회사 수지씨엔에스)가 출하 이력에 없어 우리 출하로 단정 불가. | "
                        "업무일 2026-11-10(거래일) | 상대 주식회사 수지씨엔에스 | 현장 평택시 송탄로 170 (롯데캐슬아파트) | "
                        "현장담당 010-****-7021 | 인터로킹블록 보통 / 200*100*80T 200*100*80T 169 | 팔레트 13EA | 기사 010-****-9869",
    # DATA.거래 2026.11.10 탭 2번째 (LOG: 11/10 탭 2번째 · 출고 시트 3561~3562행 연결 사용자 확정)
    "DEX 2026.11.10#2": "DEX v0.3 처리결과: [출하 · 거래명세서] 돈 채권 · 가치 판매한 것 | 업무일 2026-11-10(상차일) | "
                        "문서 주식회사 그린더블에스 → 상대 주식회사 수지씨엔에스 | 현장 용인시 송담로 170 (롯데캐슬아파트) | "
                        "현장담당 010-****-7021 | 인터로킹블록 200*100*80T → P.ILP.I80N.RED 169m2 | 파레트상차 13EA | 팔레트 13 | "
                        "차량 1824 | 기사 010-****-8820",
    # DATA.거래 2026.11.16 탭 1·2번째 (LOG 25 지마켓 벽시계)
    "DEX 2026.11.16#1": "DEX v0.3 처리결과: [부자재·소모품 매입 · 기타] 돈 해당없음 · 가치 소모 | 업무일 2026-11-16(결제일) | "
                        "번호 1727189869 | 상대 주식회사 지마켓 | 지급 주식회사 지마켓 | 와이마 무소음 벽시계 사무실 거실 교실 인테리어 국산 원형 | "
                        "확인: 품목1 수량 입력",
    "DEX 2026.11.16#2": "DEX v0.3 처리결과: [부자재·소모품 매입 · 기타] 돈 채무 · 가치 소모 | 상대 (주)에스에스지닷컴 | "
                        "지급 (주)에스에스지닷컴 | 와이드 무소음 벽시계 사무실 거실 교실 인테리어 국산 원형 | 확인: 업무일 입력, 품목1 수량 입력",
}

SITE = "평택시 송탄로 170 (롯데캐슬아파트)"
# GEO.통합관리.ETM.최신.xlsx 3.출고 3561~3564행 (송장 팔레트 13은 포장 예상량이라 KPP 실출하로 쓰지 않는다)
SHEET = {
    "3.출고!3561-3562": {"거래종류": "출하", "업무일": "2026-11-10", "전표번호": "20261110-01", "청구상대": "반석건업",
                         "수요처": "수지씨엔에스", "현장": SITE, "차량": "1824", "품목1": "P.ILP.I80N.RED", "수량1": 169,
                         "단위1": "M2", "단가1": 7300, "송장팔레트": 13, "KPP실출하": None, "청구예정일": "2026-12-31", "관급": "아니오"},
    "3.출고!3563-3564": {"거래종류": "출하", "업무일": "2026-11-10", "전표번호": "20261110-02", "청구상대": "반석건업",
                         "수요처": "수지씨엔에스", "현장": SITE, "차량": "7107", "품목1": "P.ILP.I80N.GRY", "수량1": 169,
                         "단위1": "M2", "단가1": 7300, "송장팔레트": 13, "KPP실출하": None, "청구예정일": "2026-12-31", "관급": "아니오"},
}


def seed(c):
    with c:
        for code, name, typ, unit, conv, al in ITEMS:
            c.execute("INSERT OR IGNORE INTO item(code,name,type,base_unit,conv,aliases) VALUES (?,?,?,?,?,?)",
                      (code, name, typ, unit, json.dumps(conv), json.dumps(al, ensure_ascii=False)))


def stock(c, code):
    return c.execute("SELECT COALESCE(SUM(CASE WHEN to_loc='factory' THEN base_qty ELSE 0 END)"
                     " - SUM(CASE WHEN from_loc='factory' THEN base_qty ELSE 0 END),0) FROM move WHERE item_code=?",
                     (code,)).fetchone()[0]


def money_of(c, ev):
    return [(d, p, amt, vat, "완료" if s else "미결", m) for d, p, amt, vat, s, m in c.execute(
        "SELECT m.dir, p.name, m.amount, m.vat, (SELECT COUNT(*) FROM settle s WHERE s.money_id=m.id AND NOT s.cancelled),"
        " (SELECT s.method FROM settle s WHERE s.money_id=m.id) FROM money m JOIN party p ON p.id=m.party_id"
        " WHERE m.event_id=? ORDER BY m.id", (ev,))]


def run(db_path, log=print):
    """세 사례를 처리하고 [(사례, 항목, 기대, 실제, 통과)]를 돌려준다."""
    Path(db_path).unlink(missing_ok=True)
    if E.CLASSIFIER is None:          # 재현 시험은 API를 부르지 않는다(분류 후보 칸은 빈칸)
        E.CLASSIFIER = lambda text, supplier, history: (None, "재현 시험: API 사용 안 함")
    c = E.connect(db_path)
    seed(c)
    checks = []
    ok = lambda case, what, exp, act: checks.append((case, what, exp, act, exp == act))

    # 1. 성신 규사 4호 ---------------------------------------------------------------
    k = "DEX 2026.11.11#2"
    with c:
        E.receive(c, k, DEX[k])
    log(E.table(c, k, {"전표번호": "2026111010044847837 26", "단가1": 53000}))
    r1 = E.confirm(c, k, {"전표번호": "2026111010044847837 26", "단가1": 53000})
    ev1 = r1["event_id"]
    log(E.detail(c, ev1))
    ok("성신", "품목 매핑", "MAT.AGG.SIL4", json.loads(c.execute("SELECT confirmed FROM doc WHERE doc_key=?", (k,)).fetchone()[0])["품목1"])
    ok("성신", "재고 증감(KG)", 30330.0, stock(c, "MAT.AGG.SIL4"))
    ok("성신", "채무(상대·공급가·부가세·상태)", [("AP", "성신", 1607490.0, 160749.0, "미결", None)], money_of(c, ev1))
    with c:
        E.receive(c, k, DEX[k])                                    # 같은 증빙을 다시 받음
    r1b = E.confirm(c, k)
    with c:
        E.receive(c, "DEX 2026.11.12#9 (재촬영)", DEX[k])          # 같은 전표를 다른 사진으로 다시 받음
    r1c = E.confirm(c, "DEX 2026.11.12#9 (재촬영)", {"전표번호": "2026111010044847837 26", "단가1": 53000})
    added = lambda r: r["moves_added"] + r["money_added"] + r["settle_added"]
    ok("성신", "같은 증빙 재처리 추가 반영", 0, added(r1b))
    ok("성신", "같은 전표 다른 증빙 추가 반영", 0, added(r1c))
    ok("성신", "재처리 후 거래 수·재고", (1, 30330.0), (c.execute("SELECT COUNT(*) FROM event").fetchone()[0], stock(c, "MAT.AGG.SIL4")))

    # 2. 수지씨엔에스 별도 배차 ---------------------------------------------------------
    evs = {}
    for k, v in SHEET.items():
        with c:
            E.receive(c, k, source="시트", values=v)
        evs[v["전표번호"]] = E.confirm(c, k)["event_id"]
    k = "DEX 2026.11.10#2"
    with c:
        E.receive(c, k, DEX[k])
    fix = {"전표번호": "20261110-01", "청구상대": "반석건업", "현장": SITE}     # 사용자 확정(실제 납품지·시트 연결)
    log(E.table(c, k, fix))
    r2 = E.confirm(c, k, fix)
    k0 = "DEX 2026.11.10#1"
    with c:
        E.receive(c, k0, DEX[k0])
    E.confirm(c, k0, hold="20261110-02 귀속과 기사 연락처 정정 미확정")
    log(E.table(c, k0))
    ok("수지", "별도 배차 거래 수", 2, len(set(evs.values())))
    ok("수지", "DEX 11/10#2 → 20261110-01 연결", evs["20261110-01"], r2["event_id"])
    ok("수지", "DEX 11/10#2 추가 반영", 0, added(r2))
    ok("수지", "DEX 11/10#1 상태", ("보류", None), c.execute("SELECT status, event_id FROM doc WHERE doc_key=?", (k0,)).fetchone())
    ok("수지", "재고(레드·그레이 ㎡)", (-169.0, -169.0), (stock(c, "P.ILP.I80N.RED"), stock(c, "P.ILP.I80N.GRY")))
    corr = [E.confirm(c, "3.출고!3561-3562", {"단가1": p}) for p in (7500, 7300)]    # 청구 정보만 정정 후 되돌림
    ok("수지", "청구 정정 시 재고 이동 추가·삭제", [(0, 0), (0, 0)], [(r["moves_added"], r["moves_removed"]) for r in corr])
    ok("수지", "청구 정정 시 채권 교체", [(1, 1), (1, 1)], [(r["money_added"], r["money_removed"]) for r in corr])
    ok("수지", "정정 후 재고(레드 ㎡)", -169.0, stock(c, "P.ILP.I80N.RED"))
    ok("수지", "20261110-01 채권", [("AR", "반석건업", 1233700.0, 123370.0, "미결", None)], money_of(c, evs["20261110-01"]))
    for v in evs.values():
        log(E.detail(c, v))

    # 3. 지마켓 벽시계 ----------------------------------------------------------------
    k = "DEX 2026.11.16#1"
    with c:
        E.receive(c, k, DEX[k])
    fix = {"품목1": "SUB.벽시계", "원문품목1": "와이드 무소음 벽시계", "수량1": 2, "단위1": "EA",
           "결제금액": 44240, "부가세": "포함", "계정": "복리후생"}
    log(E.table(c, k, fix))
    r3 = E.confirm(c, k, fix)
    k2 = "DEX 2026.11.16#2"
    with c:
        E.receive(c, k2, DEX[k2])
    r3b = E.confirm(c, k2, link_event=r3["event_id"])
    ev3 = r3["event_id"]
    log(E.detail(c, ev3))
    ok("지마켓", "거래 1건에 연결된 원문", 2, c.execute("SELECT COUNT(*) FROM doc WHERE event_id=?", (ev3,)).fetchone()[0])
    ok("지마켓", "SSG 원문 연결 추가 반영", 0, added(r3b))
    ok("지마켓", "채무·결제", [("AP", "지마켓", 44240.0, 0.0, "완료", "NH기업카드")], money_of(c, ev3))
    ok("지마켓", "수량", 2.0, c.execute("SELECT qty FROM money WHERE event_id=?", (ev3,)).fetchone()[0])
    ok("지마켓", "재고 이동", 0, c.execute("SELECT COUNT(*) FROM move WHERE event_id=?", (ev3,)).fetchone()[0])
    # 4. 생산: 작업일보 하루치 (GEO 2026-08-13) ------------------------------------------
    rcp = json.loads((FIX / "rcp_2026-12-02.json").read_text(encoding="utf-8"))
    day = json.loads((FIX / "workday_G26.08.13.json").read_text(encoding="utf-8"))
    with c:
        W.load_recipe(c, rcp["values"], source=rcp["source"])
        raw, prop = W.parse_workday(day["values"])
        E.receive(c, "작업일보 G26.08.13", json.dumps(day["values"], ensure_ascii=False), "작업일보", prop, raw)
    log(E.table(c, "작업일보 G26.08.13"))
    r4 = E.confirm(c, "작업일보 G26.08.13")
    ev4 = r4["event_id"]
    log(E.detail(c, ev4))
    mv = lambda: dict(c.execute("SELECT item_code, SUM(CASE WHEN to_loc='factory' THEN base_qty ELSE -base_qty END)"
                                " FROM move WHERE event_id=? GROUP BY 1", (ev4,)).fetchall())
    ok("생산", "완제품 재고 증가(㎡)", 530.0, mv().get("P.PV.226N.GRY"))
    ok("생산", "원자재 차감(KG): OPC·순환골재·모래·규사#4",
       (-9680.0, -33604.0, -13330.0, -6120.0),
       tuple(mv().get(k) for k in ("MAT.CEM.OPC", "MAT.AGG.RCA", "MAT.AGG.SAND", "MAT.AGG.SIL4")))
    ok("생산", "시트 RMC와 대조(톤, 소수 둘째)", (9.68, 33.60, 13.33, 6.12),
       tuple(round(-mv()[k] / 1000, 2) for k in ("MAT.CEM.OPC", "MAT.AGG.RCA", "MAT.AGG.SAND", "MAT.AGG.SIL4")))
    facts = {(n, code): q for n, code, q in c.execute("SELECT name, item_code, qty FROM fact WHERE event_id=?", (ev4,))}
    ok("생산", "작업시간(가동·비가동·계획정지·오버타임)", (5.0, 1.0, 6.0, 5.0),
       tuple(facts.get((n, None)) for n in ("작업시간(가동)", "작업시간(비가동)", "작업시간(계획정지)", "작업시간(오버타임)")))
    ok("생산", "큐빙 기록(PL)", (31.0, 25.0), (facts.get(("큐빙", "P.PV.226N.GRY")), facts.get(("큐빙", None))))
    ok("생산", "큐빙·작업시간의 재고 이동", 5, c.execute("SELECT COUNT(*) FROM move WHERE event_id=?", (ev4,)).fetchone()[0])
    r4b = E.confirm(c, "작업일보 G26.08.13")                       # 같은 작업일보 다시 확정
    with c:
        E.receive(c, "작업일보 G26.08.13 (재입력)", json.dumps(day["values"], ensure_ascii=False), "작업일보", prop, raw)
    r4c = E.confirm(c, "작업일보 G26.08.13 (재입력)")            # 같은 날 작업일보를 다시 입력
    added4 = lambda r: r["moves_added"] + r["money_added"] + r["facts_added"]
    ok("생산", "같은 작업일보 재처리 추가 반영", (0, 0), (added4(r4b), added4(r4c)))
    ok("생산", "재입력 후 생산 거래 수·완제품", (1, 530.0),
       (c.execute("SELECT COUNT(*) FROM event WHERE kind='생산'").fetchone()[0], mv().get("P.PV.226N.GRY")))
    with c:                                                          # 나중에 RCP가 바뀌어도
        c.execute("UPDATE recipe SET kg=999 WHERE mix_code='G.MX.11' AND item_code='MAT.CEM.OPC'")
    r4d = E.confirm(c, "작업일보 G26.08.13")
    ok("생산", "RCP 변경 후 재확정: 확정 당시 배합 유지", (0, 0, -9680.0),
       (r4d["moves_added"], r4d["moves_removed"], mv().get("MAT.CEM.OPC")))
    c.close()
    checks += run_overlap(str(db_path) + ".overlap", log)
    checks += run_repeat(str(db_path) + ".repeat", log)
    checks += run_public(str(db_path) + ".public", log)
    return checks


def run_overlap(db_path, log=print):
    """이관 DB처럼 같은 날 시트 기록이 이미 있을 때: 같은 생산은 두 출처를 연결해 한 번만 센다."""
    Path(db_path).unlink(missing_ok=True)
    c = E.connect(db_path)
    seed(c)
    checks = []
    ok = lambda what, exp, act: checks.append(("이관 중복", what, exp, act, exp == act))
    rcp = json.loads((FIX / "rcp_2026-12-02.json").read_text(encoding="utf-8"))
    day = json.loads((FIX / "workday_G26.08.13.json").read_text(encoding="utf-8"))
    with c:
        c.execute("INSERT OR IGNORE INTO item(code,name,type,base_unit) VALUES ('P.PV.228N.GRY','인조화강 228T.보통 그레이','P','M2')")
        sheet = lambda src, kind, code, q, frm, to: c.execute(
            "INSERT INTO move(event_id,item_code,qty,unit,base_qty,from_loc,to_loc) VALUES (?,?,?,?,?,?,?)",
            (c.execute("INSERT INTO event(date,kind,source) VALUES ('2026-08-13',?,?)", (kind, src)).lastrowid,
             code, q, "", q, frm, to))
        sheet("4.생산매입!588", "생산", "P.PV.226N.GRY", 530, "production", "factory")      # 이관 DB와 같은 행
        sheet("시험: 같은 날 별도 생산", "생산", "P.PV.228N.GRY", 100, "production", "factory")
        sheet("시험: 2.비용 원가용 OPC", "사용", "MAT.CEM.OPC", 9680, "factory", "consumed")    # 같은 차감
        sheet("시험: 2.비용 원가용 모래", "사용", "MAT.AGG.SAND", 13000, "factory", "consumed")  # 수량이 다름
        W.load_recipe(c, rcp["values"], source=rcp["source"])
        raw, prop = W.parse_workday(day["values"])
        E.receive(c, "작업일보 G26.08.13", None, "작업일보", prop, raw)
    log(E.table(c, "작업일보 G26.08.13"))
    r0 = E.confirm(c, "작업일보 G26.08.13")                           # 확인 전: 자동 연결하지 않는다
    linked0 = c.execute("SELECT COUNT(*) FROM covered WHERE state='연결'").fetchone()[0]
    r = E.confirm(c, "작업일보 G26.08.13", {"연결1": "연결"})          # 미리 채운 후보(4.생산매입!588 · 530㎡) 승인
    log(E.detail(c, r["event_id"]))
    st = lambda code: c.execute("SELECT COALESCE(SUM(CASE WHEN to_loc='factory' THEN base_qty ELSE -base_qty END),0)"
                                " FROM move WHERE item_code=?", (code,)).fetchone()[0]
    cov = {code: st_ for code, st_ in c.execute("SELECT item_code, state FROM covered WHERE event_id=?", (r["event_id"],))}
    ok("확인 전: 자동 연결 0·추가 반영 0·확인 대기(완제품 1 + 원자재 4)", (0, 0, 5),
       (linked0, r0["moves_added"], len(r0.get("확인 대기", []))))
    ok("확인표에 미리 채운 연결 후보", "4.생산매입!588 · 530㎡", E._doc(c, "작업일보 G26.08.13")["proposal"].get("연결후보1"))
    ok("완제품 226N 재고(시트 530 + 작업일보 추가 0)", 530.0, st("P.PV.226N.GRY"))
    ok("작업일보 완제품 추가 이동", 0, c.execute("SELECT COUNT(*) FROM move WHERE event_id=? AND to_loc='factory'",
                                           (r["event_id"],)).fetchone()[0])
    ok("같은 날 별도 생산 228N 유지", 100.0, st("P.PV.228N.GRY"))
    ok("연결 상태(완제품·OPC·모래)", ("연결", "연결", "확인 대기"),
       (cov.get("P.PV.226N.GRY"), cov.get("MAT.CEM.OPC"), cov.get("MAT.AGG.SAND")))
    ok("원자재 재고(OPC 한 번, 모래는 시트값만, 누락된 순환골재·규사#4 한 번 추가)",
       (-9680.0, -13000.0, -33604.0, -6120.0),
       tuple(st(k) for k in ("MAT.CEM.OPC", "MAT.AGG.SAND", "MAT.AGG.RCA", "MAT.AGG.SIL4")))
    r2 = E.confirm(c, "작업일보 G26.08.13")
    ok("다시 확정 시 추가 반영", 0, r2["moves_added"] + r2["covers_added"] + r2["facts_added"])
    c.close()
    return checks


def main(argv=None):
    ap = argparse.ArgumentParser(description="통과 기준 세 사례 재현")
    ap.add_argument("--db", default="etm_entry_test.db")
    a = ap.parse_args(argv)
    checks = run(a.db)
    print("\n사례 | 항목 | 기대 | 실제 | 판정")
    for case, what, exp, act, good in checks:
        print(f"{case} | {what} | {exp} | {act} | {'통과' if good else '불일치'}")
    bad = [x for x in checks if not x[4]]
    print(f"\n{len(checks) - len(bad)}/{len(checks)} 통과")
    return 1 if bad else 0



def run_repeat(db_path, log=print):
    """반례: 같은 날 같은 SKU를 같은 수량으로 두 번 따로 생산했다(P.PV.226N.GRY 530㎡ × 2).
    날짜·SKU·수량은 후보를 찾는 데만 쓰고, 같은 생산인지는 원천 행 확인으로 정한다. 근거가 없으면 확인 대기."""
    checks = []
    ok = lambda what, exp, act: checks.append(("반복 생산", what, exp, act, exp == act))
    rcp = json.loads((FIX / "rcp_2026-12-02.json").read_text(encoding="utf-8"))
    day = json.loads((FIX / "workday_G26.08.13.json").read_text(encoding="utf-8"))
    raw, prop = W.parse_workday(day["values"])
    two = dict(prop, 원문품목2=prop["원문품목1"] + " (2회차)", 품목2="P.PV.226N.GRY", 수량2=530, 단위2="M2")

    def fresh(name, sheet_rows):
        Path(name).unlink(missing_ok=True)
        c = E.connect(name)
        seed(c)
        with c:
            for src in sheet_rows:
                ev = c.execute("INSERT INTO event(date,kind,source) VALUES ('2026-08-13','생산',?)", (src,)).lastrowid
                c.execute("INSERT INTO move(event_id,item_code,qty,unit,base_qty,from_loc,to_loc) VALUES"
                          " (?,'P.PV.226N.GRY',530,'',530,'production','factory')", (ev,))
            W.load_recipe(c, rcp["values"], source=rcp["source"])
            E.receive(c, "작업일보", None, "작업일보", two, raw)
        return c
    st = lambda c, code: c.execute("SELECT COALESCE(SUM(CASE WHEN to_loc='factory' THEN base_qty ELSE -base_qty END),0)"
                                   " FROM move WHERE item_code=?", (code,)).fetchone()[0]

    # A. 시트에는 1건(588행), 작업일보에는 530㎡ 두 줄
    c = fresh(db_path + ".a", ["4.생산매입!588"])
    r = E.confirm(c, "작업일보")
    ok("A 시트 1건·작업일보 2줄: 근거 없이 확정", ("확정", 0, 530.0, 0.0),
       (r["status"], r["moves_added"], st(c, "P.PV.226N.GRY"), st(c, "MAT.CEM.OPC")))
    ok("A 확인 대기 항목 수(완제품 2 + 원자재 4)", 6, len(r.get("확인 대기", [])))
    r = E.confirm(c, "작업일보", {"연결1": "4.생산매입!588", "연결2": "별도"})
    log(E.detail(c, r["event_id"]))
    ok("A 1회차=588행 연결, 2회차=별도 → 완제품", 1060.0, st(c, "P.PV.226N.GRY"))
    ok("A 원자재 차감(한 번)", (-9680.0, -6120.0), (st(c, "MAT.CEM.OPC"), st(c, "MAT.AGG.SIL4")))
    r = E.confirm(c, "작업일보")
    ok("A 다시 확정 추가 반영", 0, r["moves_added"] + r["covers_added"])
    c.close()

    # C. 시트 1줄·작업일보 1줄, 날짜·SKU·수량이 같지만 실제로는 별도 생산
    one = {k: x for k, x in two.items() if not k.endswith("2") or k.startswith(("배합", "MIX", "큐빙"))}
    Path(db_path + ".c").unlink(missing_ok=True)
    c = E.connect(db_path + ".c")
    seed(c)
    with c:
        ev = c.execute("INSERT INTO event(date,kind,source) VALUES ('2026-08-13','생산','4.생산매입!588')").lastrowid
        c.execute("INSERT INTO move(event_id,item_code,qty,unit,base_qty,from_loc,to_loc) VALUES"
                  " (?,'P.PV.226N.GRY',530,'',530,'production','factory')", (ev,))
        W.load_recipe(c, rcp["values"], source=rcp["source"])
        E.receive(c, "작업일보", None, "작업일보", one, raw)
    r = E.confirm(c, "작업일보")
    ok("C 확인 전 자동 연결 0·추가 반영 0", (0, 0, 530.0),
       (c.execute("SELECT COUNT(*) FROM covered WHERE state='연결'").fetchone()[0], r["moves_added"], st(c, "P.PV.226N.GRY")))
    r = E.confirm(c, "작업일보", {"연결1": "별도"})
    ok("C '별도' 확인 → 추가 생산 한 번", (1060.0, -9680.0), (st(c, "P.PV.226N.GRY"), st(c, "MAT.CEM.OPC")))
    r = E.confirm(c, "작업일보")
    ok("C 다시 확정 추가 반영", 0, r["moves_added"] + r["covers_added"])
    c.close()

    # B. 시트에도 2건(588·589행), 작업일보 2줄
    c = fresh(db_path + ".b", ["4.생산매입!588", "4.생산매입!589"])
    r = E.confirm(c, "작업일보")
    ok("B 시트 2건·작업일보 2줄: 근거 없이 확정", (0, 1060.0), (r["moves_added"], st(c, "P.PV.226N.GRY")))
    r = E.confirm(c, "작업일보", {"연결1": "4.생산매입!588", "연결2": "4.생산매입!589"})
    ok("B 두 줄 모두 원천 행에 연결 → 완제품 추가 0", (1060.0, 2),
       (st(c, "P.PV.226N.GRY"), c.execute("SELECT COUNT(*) FROM covered WHERE state='연결' AND item_code='P.PV.226N.GRY'").fetchone()[0]))
    r = E.confirm(c, "작업일보", {"연결2": "4.생산매입!588"})      # 이미 1회차가 쓴 행을 또 지정
    ok("B 같은 원천 행을 두 줄에 지정하면 확인 대기", True, any("588" in w for w in r.get("확인 대기", [])))
    c.close()
    return checks


# GEO.통합관리.ETM.최신.xlsx 3.출고 3569~3571행 (Note '조달청' = 관급 직납, 단가 VAT 포함)
PUBLIC = {"거래종류": "출하", "업무일": "2026-11-11", "전표번호": "20261111-02", "청구상대": "대전광역시", "수요처": "금성백조",
          "현장": "대전광역시 유성구 성북동 731-12", "차량": "5006",
          "품목1": "P.PV.226P.GRY", "수량1": 204, "단위1": "M2", "단가1": 29500,
          "품목2": "C.PV.126P.GRY", "수량2": 17, "단위2": "M2", "단가2": 29500,     # 126T 마감용 반쪽 블록: 대응 226T와 같은 단가
          "KPP실출하": 13, "청구예정일": "2026-12-31"}


def run_public(db_path, log=print):
    """관급 직납 금성백조 20261111-02: 청구(대전광역시)와 수요처(금성백조) 구분, 청구 명세(트림·식별번호·VAT 포함 단가),
    재고는 내부 SKU로 226T 204㎡·126T 17㎡ 한 번씩."""
    from .queries import month_bill
    Path(db_path).unlink(missing_ok=True)
    c = E.connect(db_path)
    seed(c)
    checks = []
    ok = lambda what, exp, act: checks.append(("관급", what, exp, act, exp == act))
    with c:
        E.receive(c, "3.출고!3569-3571", source="시트", values=dict(PUBLIC))
    r0 = E.confirm(c, "3.출고!3569-3571")                         # 관급 여부를 아직 답하지 않았다
    ok("관급 여부를 묻는다(답 전에는 보류, 장부 반영 0)", ("보류", True, 0),
       (r0["status"], "관급" in r0["hold"], c.execute("SELECT COUNT(*) FROM move").fetchone()[0]))
    log(E.table(c, "3.출고!3569-3571", {"관급": "예"}))
    r = E.confirm(c, "3.출고!3569-3571", {"관급": "예"})          # 사용자 답: 관급
    log(E.detail(c, r["event_id"]))
    st = lambda code: c.execute("SELECT COALESCE(SUM(CASE WHEN to_loc='factory' THEN base_qty ELSE -base_qty END),0)"
                                " FROM move WHERE item_code=?", (code,)).fetchone()[0]
    ok("청구상대·수요처", ("대전광역시", "금성백조"), c.execute(
        "SELECT pb.name, pj.name FROM event e JOIN site s ON s.id=e.site_id JOIN project pj ON pj.id=s.project_id"
        " JOIN party pb ON pb.id=pj.bill_party_id WHERE e.id=?", (r["event_id"],)).fetchone())
    ok("재고: 226T·126T 내부 SKU 한 번씩(㎡)", (-204.0, -17.0), (st("P.PV.226P.GRY"), st("C.PV.126P.GRY")))
    ok("공급가·부가세(VAT 포함 6,018,000 / 501,500을 나눔, 다시 더하지 않음)",
       [(5470909.0, 547091.0), (455909.0, 45591.0)],
       c.execute("SELECT amount, vat FROM money WHERE event_id=? AND dir='AR' ORDER BY id", (r["event_id"],)).fetchall())
    spec = lambda: c.execute("SELECT b.trim, b.g2b_id, b.price_vat_incl, b.state FROM bill_spec b JOIN money m ON m.id=b.money_id"
                             " WHERE m.event_id=? ORDER BY m.id", (r["event_id"],)).fetchall()
    ok("청구 명세: 주문 증빙 전에는 빈칸·확인 대기", [(None, None, 29500.0, "확인 대기")] * 2, spec())
    mb = month_bill(c, "2026-11", "반석건업")
    ok("반석건업 월 정산에 없음 / 대전광역시 월 정산에 있음", (False, True),
       ("20261111-02" in mb["invoices"], "20261111-02" in month_bill(c, "2026-11", "대전광역시")["invoices"]))
    r2 = E.confirm(c, "3.출고!3569-3571", {"청구트림1": "GB-PRM-226-P", "식별번호1": "26077099", "청구트림2": "GB-PRM-226-P",
                                           "식별번호2": "26077099", "주문증빙": "나라장터 주문서(시험용 가정)"})
    ok("사용자가 주문 증빙으로 명세를 채우면 확정, 재고 이동 추가 0", (0, [("GB-PRM-226-P", "26077099", 29500.0, "확정")] * 2),
       (r2["moves_added"], spec()))
    r3 = E.confirm(c, "3.출고!3569-3571", {"관급": "아니오"})     # 관급 여부를 나중에 바로잡음
    ok("관급 여부 정정: 재고 이동 추가·삭제 0, 청구·VAT만 정정(민간: VAT 10% 가산), 명세 없음",
       ((0, 0), [(6018000.0, 601800.0), (501500.0, 50150.0)], 0),
       ((r3["moves_added"], r3["moves_removed"]),
        c.execute("SELECT amount, vat FROM money WHERE event_id=? AND dir='AR' ORDER BY id", (r["event_id"],)).fetchall(),
        len(spec())))
    E.confirm(c, "3.출고!3569-3571", {"관급": "예"})
    with c:                                                         # 같은 청구상대의 다음 출하
        E.receive(c, "다음 관급", source="시트", values={k: x for k, x in PUBLIC.items() if k != "관급"} | {"전표번호": "N-1"})
    ok("같은 청구상대의 다음 출하는 지난 답(관급 예)을 미리 채움", "예", E._doc(c, "다음 관급")["proposal"].get("관급"))
    c.close()
    return checks

if __name__ == "__main__":
    raise SystemExit(main())
