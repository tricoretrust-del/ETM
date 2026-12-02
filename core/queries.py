"""조회: 보관하지 않고 사건·가치·돈·완결에서 계산한다."""
from __future__ import annotations

import re


def stock(c, item=None, until=None):
    """공장 재고 = 공장으로 들어온 기본 단위 수량 − 공장에서 나간 수량."""
    q = ("SELECT m.item_code, SUM(CASE WHEN m.to_loc='factory' THEN m.base_qty ELSE 0 END)"
         " - SUM(CASE WHEN m.from_loc='factory' THEN m.base_qty ELSE 0 END)"
         " FROM move m JOIN event e ON e.id=m.event_id WHERE m.base_qty IS NOT NULL")
    args = []
    if item:
        q += " AND m.item_code=?"; args.append(item)
    if until:
        q += " AND e.date<=?"; args.append(until)
    return dict(c.execute(q + " GROUP BY m.item_code", args).fetchall())


def flows(c, item):
    """품목의 들어온 양 / 나간 양을 사건 종류별로."""
    return c.execute("SELECT e.kind, SUM(CASE WHEN m.to_loc='factory' THEN m.base_qty ELSE 0 END),"
                     " SUM(CASE WHEN m.from_loc='factory' THEN m.base_qty ELSE 0 END), COUNT(*)"
                     " FROM move m JOIN event e ON e.id=m.event_id WHERE m.item_code=? GROUP BY e.kind", (item,)).fetchall()


def pallets_at_sites(c):
    """KPP 팔레트 납품현장별 체류(회수 기록이 아직 없으므로 출하 누계)."""
    return c.execute("SELECT s.name, SUM(m.base_qty) FROM move m JOIN site s ON m.to_loc='site:'||s.id"
                     " WHERE m.item_code='PLT.KPP' GROUP BY s.id ORDER BY 2 DESC").fetchall()


def open_money(c, d):
    """미결 = 금액(+부가세) − 완결 합계 > 0. (확인 미결은 confirmations)"""
    return c.execute(
        "SELECT m.*, (m.amount+m.vat) - COALESCE((SELECT SUM(amount) FROM settle s WHERE s.money_id=m.id AND NOT cancelled),0)"
        " AS remain FROM money m WHERE m.dir=? AND (m.amount+m.vat) - COALESCE((SELECT SUM(amount) FROM settle s"
        " WHERE s.money_id=m.id AND NOT cancelled),0) > 0.5", (d,)).fetchall()


def receivable_tree(c):
    """미결 채권: Lv1 채무자 합계 → Lv2 사업 → Lv3 하차지."""
    return c.execute(
        "SELECT pb.name, pj.name, s.name, SUM(m.amount+m.vat), SUM(m.price_state='미결')"
        " FROM money m JOIN event e ON e.id=m.event_id LEFT JOIN site s ON s.id=e.site_id"
        " LEFT JOIN project pj ON pj.id=s.project_id LEFT JOIN party pb ON pb.id=m.party_id"
        " WHERE m.dir='AR' AND NOT EXISTS (SELECT 1 FROM settle x WHERE x.money_id=m.id)"
        " GROUP BY pb.name, pj.name, s.name ORDER BY pb.name, 4 DESC").fetchall()


def monthly(c):
    """월별 매출(채권 공급가) / 비용(채무 공급가, 품목 비용 성격별)."""
    sales = dict(c.execute("SELECT substr(e.date,1,7), SUM(m.amount) FROM money m JOIN event e ON e.id=m.event_id"
                           " WHERE m.dir='AR' GROUP BY 1").fetchall())
    cost = c.execute("SELECT substr(e.date,1,7), COALESCE(i.cost_kind,'(미정)'), SUM(m.amount) FROM money m"
                     " JOIN event e ON e.id=m.event_id LEFT JOIN item i ON i.code=m.item_code"
                     " WHERE m.dir='AP' GROUP BY 1,2").fetchall()
    return sales, cost


def price_trend(c, item):
    """단가 추이: 품목 × 상대별로 단가가 바뀐 시점만."""
    out, last = [], {}
    for d, party, price, state in c.execute(
            "SELECT e.date, p.name, m.unit_price, m.price_state FROM money m JOIN event e ON e.id=m.event_id"
            " LEFT JOIN party p ON p.id=m.party_id WHERE m.item_code=? AND m.unit_price IS NOT NULL ORDER BY e.date",
            (item,)):
        if last.get(party) != price:
            out.append((d, party, price, state))
            last[party] = price
    return out


def material_cost(c):
    """월 원자재 원가 = 사용량(KG) × 품목별 (매입 금액 + 그 자재를 나른 운반비) / 매입 KG. 기간 전체 평균(v0 규칙)."""
    buy = dict(c.execute(
        "SELECT mo.item_code, SUM(m.amount) FROM money m JOIN move mo ON mo.event_id=m.event_id"
        " AND mo.item_code=m.item_code WHERE m.dir='AP' AND mo.base_qty>0 GROUP BY mo.item_code").fetchall())
    kg = dict(c.execute(
        "SELECT mo.item_code, SUM(mo.base_qty) FROM money m JOIN move mo ON mo.event_id=m.event_id"
        " AND mo.item_code=m.item_code WHERE m.dir='AP' AND mo.base_qty>0 GROUP BY mo.item_code").fetchall())
    freight = dict(c.execute("SELECT for_item, SUM(amount) FROM money WHERE for_item IS NOT NULL GROUP BY 1").fetchall())
    avg = {k: (buy[k] + freight.get(k, 0)) / kg[k] for k in buy if kg.get(k)}
    out = {}
    for mon, item, kg in c.execute(
            "SELECT substr(e.date,1,7), m.item_code, SUM(m.base_qty) FROM move m JOIN event e ON e.id=m.event_id"
            " WHERE e.kind='사용' AND m.base_qty IS NOT NULL GROUP BY 1,2"):
        out[mon] = out.get(mon, 0) + kg * (avg.get(item) or 0)
    return out, avg


def kpp_notice(c, start, end):
    """KPP 출하통보: 기간 안의 KPP 팔레트 출하를 납품현장별로. 출하 기록 하나로 만든다(다시 입력하지 않음)."""
    out = []
    for d, bill, demand, addr, contact, qty, memo in c.execute(
            "SELECT e.date, pb.name, pj.name, s.name, s.contact, SUM(m.qty), e.memo FROM move m"
            " JOIN event e ON e.id=m.event_id JOIN site s ON m.to_loc='site:'||s.id"
            " JOIN project pj ON pj.id=s.project_id LEFT JOIN party pb ON pb.id=pj.bill_party_id"
            " WHERE m.item_code='PLT.KPP' AND e.kind='출하' AND e.date BETWEEN ? AND ?"
            " GROUP BY e.id ORDER BY e.date, e.id", (start, end)):
        car = memo.split()[1] if memo.startswith("차량 ") else ""
        out.append({"date": d, "bill": bill, "demand": demand, "address": addr, "contact": contact,
                    "type": "P10", "qty": qty, "car": car})
    return out


def kpp_at_sites(c, until=None):
    """KPP 팔레트 납품현장별 체류 = 출하 누계 − 회수(회수 기록이 생기면 차감)."""
    q = ("SELECT pj.name, s.name, s.contact, SUM(CASE WHEN m.to_loc='site:'||s.id THEN m.qty ELSE -m.qty END)"
         " FROM move m JOIN event e ON e.id=m.event_id JOIN site s ON m.to_loc='site:'||s.id OR m.from_loc='site:'||s.id"
         " JOIN project pj ON pj.id=s.project_id WHERE m.item_code='PLT.KPP'")
    args = []
    if until:
        q += " AND e.date<=?"; args.append(until)
    return c.execute(q + " GROUP BY s.id HAVING SUM(CASE WHEN m.to_loc='site:'||s.id THEN m.qty ELSE -m.qty END) <> 0"
                         " ORDER BY 4 DESC", args).fetchall()


def confirmations(c, limit=None):
    """사용자 확인 요청(notice): 확정이 없어 미결로 둔 돈 줄. 판단 근거로 같은 청구처의 단가 기록을 붙인다."""
    out = []
    q = ("SELECT m.id, m.pending, e.date, e.no, p.name, i.name, m.item_code, m.qty, m.unit_price, m.amount, m.party_id,"
         " s.name, pd.name FROM money m JOIN event e ON e.id=m.event_id LEFT JOIN party p ON p.id=m.party_id"
         " LEFT JOIN item i ON i.code=m.item_code LEFT JOIN site s ON s.id=e.site_id LEFT JOIN project pd ON pd.id=s.project_id"
         " WHERE m.price_state='미결' ORDER BY e.date, m.id")
    for mid, why, d, no, party, iname, code, qty, price, amt, pid, addr, demand in c.execute(q + (f" LIMIT {int(limit)}" if limit else "")):
        hist = c.execute("SELECT e.date, m.unit_price FROM money m JOIN event e ON e.id=m.event_id WHERE m.party_id=?"
                         " AND m.item_code=? AND m.price_state='확정' AND e.date<=? ORDER BY e.date DESC LIMIT 3",
                         (pid, code, d)).fetchall()
        basis = ", ".join(f"{hd} {hp:,.0f}원" for hd, hp in hist) or "이 청구처의 확정 단가 기록 없음"
        where = " / ".join(x for x in (demand, addr) if x)
        if why == "무상 제공 여부":
            msg = f"{d} {party} {where}에 {iname} {(qty or 0):g}개를 출하했습니다. 무상 제공인가요, 판매인가요?"
        elif why == "운반비 부담":
            sh = c.execute("SELECT pb.name FROM event e LEFT JOIN party pb ON pb.id=e.party_id WHERE e.id="
                           "(SELECT event_id FROM money WHERE id=?)", (mid,)).fetchone()[0]
            msg = f"{d} 송장 {no or '-'} ({sh}) 운반비 {amt:,.0f}원은 우리 부담인가요?"
            prices = "; ".join(f"{iname_} {u:,.0f}원" for iname_, u in c.execute(
                "SELECT DISTINCT i.name, m.unit_price FROM money m JOIN event e ON e.id=m.event_id JOIN item i ON i.code=m.item_code"
                " WHERE e.id=(SELECT event_id FROM money WHERE id=?) AND m.dir='AR' AND m.unit_price IS NOT NULL", (mid,))) \
                or "이 송장의 판매 단가 기록 없음"
            ours, theirs = c.execute(   # 같은 청구처 송장의 운반비를 사용자가 확정한 기록(우리 부담 = 채무 유지, 거래처 부담 = 0원 확정)
                "SELECT SUM(m.amount>0), SUM(m.amount=0) FROM money m JOIN event e ON e.id=m.event_id"
                " WHERE m.item_code LIKE 'CHG.FRT%' AND m.dir='AP' AND m.price_state='확정' AND e.kind='출하'"
                " AND e.party_id=(SELECT party_id FROM event WHERE id=(SELECT event_id FROM money WHERE id=?))", (mid,)).fetchone()
            hist = f"이 청구처의 지난 운반비 확정: 우리 부담 {ours or 0}건 / 거래처 부담 {theirs or 0}건"
            basis = f"판매 단가 {prices}. {hist}"
        else:
            msg = f"{d} {party} {where}에 출하한 {iname} {(qty or 0):g}의 단가가 없습니다. 얼마인가요?"
        out.append({"money_id": mid, "reason": why, "message": msg, "basis": basis,
                    "reference_amount": amt if why != "운반비 부담" else None})
    return out


def month_cost(c, month):
    """월 원가 (비용 탭 고정·변동·운영 틀). 원자재는 그달 사용량 × 품목 평균 단가(매입+운반비), 그 밖은 그달 채무.
    생산 원가 = 합계 − 상품 매입 − 출하 운반비. 단위 원가 = 생산 원가 / 그달 생산량(M2)."""
    _, avg = material_cost(c)
    kind = {"고정": 0.0, "변동": 0.0, "운영": 0.0}
    goods = freight = 0.0
    for typ, ck, code, for_item, amt in c.execute(
            "SELECT i.type, i.cost_kind, m.item_code, m.for_item, m.amount FROM money m JOIN event e ON e.id=m.event_id"
            " LEFT JOIN item i ON i.code=m.item_code WHERE m.dir='AP' AND substr(e.date,1,7)=?", (month,)):
        if typ == "MAT" or for_item:           # 원자재 매입·원자재 운반비는 사용량 원가로 들어간다
            continue
        if typ in ("C", "S", "P") or (code or "").startswith(("C.", "S.", "X.상품")):   # 상품 매입
            goods += amt; kind["운영"] += amt
            continue
        if (code or "").startswith("CHG.FRT"):
            freight += amt
        kind[ck or "변동"] += amt
    raw = sum(kg * (avg.get(item) or 0) for item, kg in c.execute(
        "SELECT m.item_code, SUM(m.base_qty) FROM move m JOIN event e ON e.id=m.event_id"
        " WHERE e.kind='사용' AND substr(e.date,1,7)=? AND m.base_qty IS NOT NULL GROUP BY 1", (month,)))
    kind["변동"] += raw
    made = c.execute("SELECT COALESCE(SUM(m.qty),0) FROM move m JOIN event e ON e.id=m.event_id"
                     " WHERE e.kind='생산' AND substr(e.date,1,7)=?", (month,)).fetchone()[0]
    total = sum(kind.values())
    prod = total - goods - freight
    return {"month": month, **kind, "raw": raw, "total": total, "goods": goods, "freight": freight,
            "production_cost": prod, "made_m2": made, "per_m2": prod / made if made else None}


def month_cost_text(c, month):
    """월 원가를 몇 줄의 문장으로."""
    r = month_cost(c, month)
    w = lambda x: f"{x / 10000:,.0f}만 원"
    lines = [f"{month} 지출 {w(r['total'])}: 고정 {w(r['고정'])}, 변동 {w(r['변동'])}(원자재 {w(r['raw'])}), 운영 {w(r['운영'])}.",
             f"상품 매입 {w(r['goods'])}과 출하 운반비 {w(r['freight'])}을 빼면 생산 원가 {w(r['production_cost'])}."]
    if r["made_m2"]:
        lines.append(f"생산 {r['made_m2']:,.0f}㎡ → ㎡당 {r['per_m2']:,.0f}원.")
    return "\n".join(lines)


def month_bill(c, month, bill):
    """월 정산 조회: 상차월·청구상대(채무자)를 고르면 수요처 → 현장 → 품목별 수량(품목 단위)·금액과 원천 송장번호.
    확정 금액과 단가 미확정(확인 대기)을 나눈다. 같은 하차지로 확인된 표기(same_site)만 묶는다. 읽기만 한다."""
    rows = c.execute(
        "SELECT COALESCE(pj.name,'(수요처 없음)'), COALESCE(ms.name, s.name, '(현장 없음)'), m.item_code, COALESCE(i.name,m.item_code),"
        " m.qty, m.unit_price, m.amount, m.vat, m.price_state, m.pending, COALESCE(e.no,'(송장번호 없음)'), e.date,"
        " (SELECT COALESCE(SUM(x.amount),0) FROM settle x WHERE x.money_id=m.id AND NOT x.cancelled), COALESCE(i.base_unit,''),"
        " b.trim, b.g2b_id, b.price_vat_incl, b.state, pj.id, b.basis, m.id"
        " FROM money m JOIN event e ON e.id=m.event_id JOIN party p ON p.id=m.party_id"
        " LEFT JOIN site s ON s.id=e.site_id LEFT JOIN same_site ss ON ss.site_id=s.id LEFT JOIN site ms ON ms.id=ss.main_site_id"
        " LEFT JOIN project pj ON pj.id=s.project_id LEFT JOIN item i ON i.code=m.item_code"
        " LEFT JOIN bill_spec b ON b.money_id=m.id"
        " WHERE m.dir='AR' AND p.name=? AND substr(e.date,1,7)=? ORDER BY 1, 2, 3, e.date, e.no", (bill, month)).fetchall()
    tree, units = {}, {}
    public = set()
    for demand, site, code, name, qty, price, amt, vat, state, pending, no, date, paid, unit, trim, g2b, pvi, bst, pj, basis, mid in rows:
        if basis is not None:
            public.add(no)
        node = tree.setdefault(demand, {}).setdefault(site, {}).setdefault(
            code, {"name": name, "unit": unit, "qty": 0.0, "confirmed": 0.0, "vat": 0.0, "pending": 0, "pending_ref": 0.0,
                   "invoices": [], "spec": set()})
        node["qty"] += qty or 0
        units[unit] = units.get(unit, 0) + (qty or 0)
        if state == "확정":
            node["confirmed"] += amt
            node["vat"] += vat
        else:
            node["pending"] += 1
            node["pending_ref"] += amt
        if no not in node["invoices"]:
            node["invoices"].append(no)
        if basis is not None:
            node["spec"].add((trim, g2b, pvi, bst))
    # 띄어쓰기만 다른 하차지: 같은 하차지로 확인되지 않았으면 묶지 않고 후보로만 알린다
    alike = {}
    for demand, sites in tree.items():
        for site in sites:
            alike.setdefault((demand, re.sub(r"\s", "", site)), []).append(site)
    candidates = [(d, names) for (d, _), names in alike.items() if len(names) > 1]
    ok = [r for r in rows if r[8] == "확정"]
    return {"month": month, "bill": bill, "tree": tree, "units": units,
            "confirmed_total": sum(r[6] for r in ok), "confirmed_vat": sum(r[7] for r in ok),
            "pending_count": len(rows) - len(ok), "pending_ref": sum(r[6] for r in rows if r[8] != "확정"),
            "invoices": sorted({r[10] for r in rows}), "lines": len(rows), "settled": sum(r[12] for r in rows),
            "same_site_candidates": candidates, "public_invoices": sorted(public)}


def month_bill_text(c, month, bill):
    r = month_bill(c, month, bill)
    out = [f"{month} {bill} 청구 출하: 송장 {len(r['invoices'])}건, 줄 {r['lines']}개",
           "수량(단위별): " + " · ".join(f"{u or '단위 없음'} {q:,.6g}" for u, q in sorted(r["units"].items())),
           f"확정 금액 소계 {r['confirmed_total']:,.0f}원 + 부가세 {r['confirmed_vat']:,.0f}원"
           + (f" · 확인 대기 {r['pending_count']}줄(참고 {r['pending_ref']:,.0f}원)" if r["pending_count"] else "")]
    if r["public_invoices"]:
        out.append(f"관급 송장 {len(r['public_invoices'])}건(단가 VAT 포함 → 공급가·부가세로 나눔)")
    for demand, sites in r["tree"].items():
        out.append(f"■ {demand}")
        for site, items in sites.items():
            out.append(f"  ▷ {site}")
            for code, n in items.items():
                tail = f" · 확인 대기 {n['pending']}줄" if n["pending"] else ""
                out.append(f"    {n['name']} {n['qty']:,.6g} {n['unit']} → {n['confirmed']:,.0f}원{tail} · 송장 {', '.join(n['invoices'])}")
                for trim, g2b, pvi, st in sorted(n["spec"], key=str):
                    out.append(f"      청구 명세: 트림 {trim or '-'} · 식별번호 {g2b or '-'} · VAT 포함 단가 {pvi or 0:,.0f}원 · {st}")
    for d, names in r["same_site_candidates"]:
        out.append(f"※ {d}: 띄어쓰기만 다른 현장 {len(names)}개({' / '.join(names)}). 같은 하차지로 확인되면 묶는다.")
    return "\n".join(out)


def stock_basis(c, code):
    """공장 재고의 계산 근거. 기초 보유량(opening)·실사 조정(adjust) 기록이 없으면 '이관 계산 잔고'이고 실제 보유량은 미확정이다.
    반환: {계산잔고, 확정, 기초, 입고, 생산, 반납, 출하, 소모, 기타}"""
    r = {"기초": 0.0, "입고": 0.0, "생산": 0.0, "반납": 0.0, "출하": 0.0, "소모": 0.0, "기타": 0.0}
    for fr, to, q in c.execute("SELECT from_loc, to_loc, SUM(base_qty) FROM move WHERE item_code=? AND base_qty IS NOT NULL"
                               " AND (from_loc='factory' OR to_loc='factory') GROUP BY 1, 2", (code,)):
        if to == "factory":
            k = ("기초" if fr in ("opening", "adjust") else "입고" if fr.startswith("supplier:") else
                 "생산" if fr == "production" else "반납" if fr.startswith("site:") else "기타")
            r[k] += q
        else:
            k = ("기초" if to == "adjust" else "출하" if to.startswith("site:") else "소모" if to == "consumed" else "기타")
            r[k] += -q if k == "기초" else q
    r["계산잔고"] = r["기초"] + r["입고"] + r["생산"] + r["반납"] - r["출하"] - r["소모"] - r["기타"]
    r["확정"] = bool(c.execute("SELECT 1 FROM move WHERE item_code=? AND (from_loc IN ('opening','adjust') OR to_loc='adjust')",
                               (code,)).fetchone())
    return r


def stock_text(c, code, unit=""):
    b = stock_basis(c, code)
    n = lambda x: f"{x:,.0f}" if abs(x) >= 1000 else f"{x:,.6g}"
    parts = " · ".join(f"{k} {n(b[k])}" for k in ("기초", "입고", "생산", "반납", "출하", "소모", "기타") if b[k] or k == "기초").replace("기초", "기초·조정", 1)
    if b["확정"]:
        return f"{code}: 공장 재고 {n(b['계산잔고'])} {unit} ({parts})"
    return (f"{code}: 이관 계산 잔고 {n(b['계산잔고'])} {unit} — 실제 보유량 미확정(기초 보유량·실사 기록 없음). {parts}."
            " 기초 보유량과 입고·출하·반납을 대조해야 실제 잔고를 안다")
