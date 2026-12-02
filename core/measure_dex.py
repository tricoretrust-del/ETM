"""DEX 결과 전체를 API 없이 확인표에 넣어 빈칸을 센다.
실행: python3 core/measure_dex.py <폴더>  (폴더: mig.db 이관 DB, measure/data.txt DATA.거래 텍스트, measure/alias.json ETM.MAT 별칭)"""
import json, re, shutil, sqlite3, sys, difflib
from collections import Counter, defaultdict
sys.path.insert(0, "/home/user/etm")
from core import entry as E
S = sys.argv[1]
shutil.copy(f"{S}/mig.db", f"{S}/measure/m.db")
c = E.connect(f"{S}/measure/m.db")
ALIAS = json.load(open(f"{S}/measure/alias.json"))
for raw, code, sup in ALIAS:
    r = c.execute("SELECT aliases FROM item WHERE code=?", (code,)).fetchone()
    if not r: continue
    al = json.loads(r[0]); k = f"{sup}:{raw}" if sup else raw
    if k not in al: al.append(k)
    c.execute("UPDATE item SET aliases=? WHERE code=?", (json.dumps(al, ensure_ascii=False), code))
lines = [l.strip().replace("\\", "") for l in open(f"{S}/measure/data.txt", encoding="utf-8") if "DEX v0.3 처리결과" in l]
lines.reverse()                                   # 오래된 것부터
parties = [n for (n,) in c.execute("SELECT name FROM party")]
def match(name):
    if not name: return "빈칸"
    if name in parties: return "일치"
    best = difflib.get_close_matches(name, parties, n=1, cutoff=0.6)
    return f"유사({best[0]})" if best else "처음"
st = Counter(); unmapped = []; miss = Counter(); party_st = Counter(); fuzzy = []
for l in lines:
    raw = E.parse_dex(l); p = E.propose(c, raw)
    k = p["거래종류"]
    if not k:
        st["거래종류 판단 불가·우리 거래 아님"] += 1; continue
    st[k] += 1
    cp = p.get("지급상대") if k == "매입" else p.get("청구상대")
    m = match(cp); party_st[(k, m.split("(")[0])] += 1
    if m.startswith("유사"): fuzzy.append((cp, m))
    if k == "출하":
        projects = [n for (n,) in c.execute("SELECT DISTINCT name FROM project")]
        dm = "일치" if p.get("수요처") in projects else ("빈칸" if not p.get("수요처") else "처음"); party_st[("출하 수요처", dm.split("(")[0])] += 1
        if dm.startswith("유사"): fuzzy.append((p.get("수요처"), dm))
    for i in E.lines_of(p):
        st["품목 줄"] += 1
        if p[f"품목{i}"]: st["품목 코드 채움"] += 1
        else: unmapped.append((cp or p.get("수요처"), p[f"원문품목{i}"]))
        if p[f"품목{i}"] and p.get(f"단가{i}") is not None: st["단가 제안"] += 1
    mk = E.missing_keys(p)
    for x in mk: miss[re.sub(r"\d+$", "", x)] += 1
    if not mk: st["빈칸 없이 확정 가능"] += 1
print("거래:", dict(st))
print("상대:", dict(party_st))
print("빈칸 칸(거래 수):", dict(miss))
rep = Counter(unmapped)
print("품목 코드 못 찾은 줄", len(unmapped), "· 서로 다른 (상대, 원문)", len(rep), "· 두 번째 이후 반복", sum(n - 1 for n in rep.values()))
for (cp, nm), n in rep.most_common(40): print(f"  {n}× {cp} | {nm}")
print("유사 이름:", fuzzy[:30])
