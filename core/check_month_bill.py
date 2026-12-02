"""월 정산 조회 대조: 최신 GEO 출고 시트의 11월 반석건업 청구 행과 ETM 조회를 송장별 수량·금액으로 맞춘다.
실행: python3 core/check_month_bill.py <폴더>"""
import json, sqlite3, sys
from collections import defaultdict
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))
from core.migrate import num
from core.queries import month_bill
S = sys.argv[1]   # 폴더: src_latest/ship.json(최신 GEO 3.출고), mig_latest.db(그 원천으로 만든 이관 DB)
v = json.load(open(f"{S}/src_latest/ship.json"))["values"]
sheet = defaultdict(lambda: [0.0, 0.0, 0, []])      # 송장 → 수량, 금액, 줄, 행
other = defaultdict(int)
for r in v[1:]:
    if not r[1].startswith("2026-11"):
        continue
    if r[12] != "반석건업":
        other[(r[12], r[13])] += 1
        continue
    if r[7] == "C.PLT":
        continue
    k = r[2] or "(송장번호 없음)"
    sheet[k][0] += num(r[8]) or 0
    sheet[k][1] += num(r[10]) or 0
    sheet[k][2] += 1
    sheet[k][3].append(r[0])
c = sqlite3.connect(f"{S}/mig_latest.db")
before = (c.total_changes, c.execute("SELECT COUNT(*), COALESCE(SUM(amount),0) FROM settle").fetchone())
etm = defaultdict(lambda: [0.0, 0.0, 0, 0])
for no, qty, amt, st in c.execute(
        "SELECT COALESCE(e.no,'(송장번호 없음)'), m.qty, m.amount, m.price_state FROM money m JOIN event e ON e.id=m.event_id"
        " JOIN party p ON p.id=m.party_id WHERE m.dir='AR' AND p.name='반석건업' AND substr(e.date,1,7)='2026-11'"):
    etm[no][0] += qty or 0
    etm[no][1] += amt if st == "확정" else 0
    etm[no][2] += 1
    etm[no][3] += st != "확정"
r = month_bill(c, "2026-11", "반석건업")
after = (c.total_changes, c.execute("SELECT COUNT(*), COALESCE(SUM(amount),0) FROM settle").fetchone())
diff = [(k, sheet.get(k), etm.get(k)) for k in sorted(set(sheet) | set(etm))
        if k not in sheet or k not in etm or abs(sheet[k][0] - etm[k][0]) > 1e-6 or abs(sheet[k][1] - etm[k][1]) > 0.5]
print("송장: 시트", len(sheet), "/ ETM", len(etm), "/ 조회", len(r["invoices"]))
print("줄: 시트", sum(x[2] for x in sheet.values()), "/ ETM", sum(x[2] for x in etm.values()))
print("수량 합: 시트", sum(x[0] for x in sheet.values()), "/ ETM", sum(x[0] for x in etm.values()))
print("금액 합: 시트", sum(x[1] for x in sheet.values()), "/ ETM 확정", r["confirmed_total"], "/ 확인 대기", r["pending_count"], r["pending_ref"])
print("송장별 차이:", diff)
for k in ("20261110-01", "20261110-02"):
    print(k, "시트", sheet.get(k), "ETM", etm.get(k))
print("반석건업 외 11월 청구:", dict(other))
print("금성백조 20261111-02 반석 내역:", "20261111-02" in r["invoices"], "| 대전광역시 내역:",
      "20261111-02" in month_bill(c, "2026-11", "대전광역시")["invoices"])
print("조회 전후 DB 변경·완결:", before, after)
pend = c.execute("SELECT e.no, i.name, m.qty, m.pending FROM money m JOIN event e ON e.id=m.event_id JOIN party p ON p.id=m.party_id"
                 " JOIN item i ON i.code=m.item_code WHERE m.dir='AR' AND p.name='반석건업' AND substr(e.date,1,7)='2026-11' AND m.price_state='미결'").fetchall()
print("확인 대기:", pend)
