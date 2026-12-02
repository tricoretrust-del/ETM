"""담당자 화면: 새 거래 입력 · 확인 대기 목록 → 확인표(저장/보류) → 거래 상세(재고·미결) · 송장 검색 · 월 정산.

처리 코드는 core.entry / core.queries 그대로 쓴다. 화면은 입력을 받아 넘기고 결과를 보여 줄 뿐이다.
실행: python3 -m core.web --db <DB> [--port 8765]
"""
from __future__ import annotations

import argparse
import html
import json
import re
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

from . import entry
from .queries import month_bill, stock_text

NUM = re.compile(r"^(수량|단가|MIX수|투입수량|큐빙수량|KPP실출하|송장팔레트|결제금액|가동시간|비가동시간|계획정지시간|오버타임시간|수당|포장팔레트)\d*$")
LOCKED = re.compile(r"^(배합기준|배합없음|원문품목\d+|연결후보\d+|분류근거\d+|품목\d+_확인|계정후보)$")
DB = None
LOG = None          # 하루 업무 시험 기록(JSON 줄). 기본: <DB>.usage.jsonl
NOTE_KINDS = ("같은 정보를 다시 입력", "근거를 찾으러 다른 화면으로 나감", "보류 건을 다시 찾기 어려움", "판단이 막힘", "기타")


def log(what, **kw):
    """담당자 화면에서 일어난 일을 시간순으로 남긴다(장부와 별개, 시험 분석용)."""
    if not LOG:
        return
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps({"t": datetime.now().isoformat(timespec="seconds"), "what": what, **kw}, ensure_ascii=False) + "\n")

CSS = """
:root{--bg:#f7f7f5;--fg:#1d1d1b;--mut:#6b6b66;--line:#dcdcd6;--card:#fff;--acc:#1f5fbf;--warn:#a35a00;--bad:#b3261e;--ok:#2e7d32;--chg:#fff4d6}
@media (prefers-color-scheme: dark){:root{--bg:#1b1b1a;--fg:#ececea;--mut:#a3a39d;--line:#3a3a37;--card:#242422;--acc:#7fb0ff;--warn:#f0b35a;--bad:#ff8a80;--ok:#81c784;--chg:#3d3520}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,"Apple SD Gothic Neo","Noto Sans KR",sans-serif}
header{display:flex;gap:16px;align-items:center;padding:10px 16px;border-bottom:1px solid var(--line);background:var(--card);flex-wrap:wrap}
header b{font-size:17px}header a{color:var(--acc);text-decoration:none}main{max-width:1100px;margin:0 auto;padding:16px}
section{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px 16px;margin-bottom:14px}
h2{font-size:16px;margin:0 0 10px}table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid var(--line);padding:5px 6px;text-align:left;vertical-align:top}
th{font-weight:600;color:var(--mut);font-size:13px}input[type=text],textarea,select{width:100%;padding:5px 7px;border:1px solid var(--line);border-radius:5px;background:var(--bg);color:var(--fg);font:inherit}
textarea{min-height:90px}button{white-space:nowrap;padding:7px 14px;border-radius:6px;border:1px solid var(--acc);background:var(--acc);color:#fff;font:inherit;cursor:pointer}
button.sec{background:transparent;color:var(--acc)}.row{display:flex;gap:10px;flex-wrap:wrap;align-items:end}.row>*{flex:1;min-width:160px}
.mut{color:var(--mut);font-size:13px}.warn{color:var(--warn)}.bad{color:var(--bad)}.ok{color:var(--ok)}tr.chg td{background:var(--chg)}
.box{border-left:4px solid var(--warn);padding:8px 12px;background:var(--bg);margin:8px 0}.box.bad{border-color:var(--bad)}.box.ok{border-color:var(--ok)}
pre{white-space:pre-wrap;margin:0;font:inherit}a{color:var(--acc)}.tag{font-size:12px;padding:1px 6px;border-radius:4px;border:1px solid var(--line)}
@media (max-width:700px){td,th{display:block;border:0;padding:2px 0}tr{display:block;border-bottom:1px solid var(--line);padding:6px 0}thead{display:none}}
"""


def esc(x):
    return html.escape("" if x is None else str(x))


def val(x):
    """입력칸 표시: 천 단위 쉼표 없이."""
    if x is None:
        return ""
    if isinstance(x, float) and x.is_integer():
        return str(int(x))
    if isinstance(x, (dict, list)):
        return json.dumps(x, ensure_ascii=False)
    return str(x)


def page(title, body, msg=None, here=""):
    m = f'<div class="box ok">{esc(msg)}</div>' if msg else ""
    kinds = "".join(f"<option>{k}</option>" for k in NOTE_KINDS)
    note = (f"<section class='mut'><form method='post' action='/note' class='row'><input type='hidden' name='here' value='{esc(here)}'>"
            f"<label>불편 기록<select name='kind'>{kinds}</select></label><label>무엇을·왜<input type='text' name='text'></label>"
            f"<span><button class='sec'>남기기</button></span></form></section>") if LOG else ""
    return f"""<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}</title><style>{CSS}</style></head><body>
<header><b>ETM</b><a href="/">새 거래 · 확인 대기</a><a href="/month">월 정산</a>
<form action="/find" style="display:flex;gap:6px;flex:1;min-width:220px"><input type="text" name="q" placeholder="송장·전표번호 검색"><button>찾기</button></form></header>
<main>{m}{body}{note}</main></body></html>"""


def conn():
    return entry.connect(DB)


# -- 화면 ---------------------------------------------------------------------------
def home(q):
    c = conn()
    wait = c.execute("SELECT doc_key, source, status, hold_reason, proposal FROM doc WHERE status<>'확정' ORDER BY id DESC").fetchall()
    rows = "".join(
        f"<tr><td><a href='/doc?key={quote(k)}'>{esc(k)}</a></td><td>{esc(json.loads(p).get('거래종류'))}</td>"
        f"<td>{esc(json.loads(p).get('업무일'))}</td><td>{esc(s)}</td><td class='mut'>{esc(st)}{' · ' + esc(h) if h else ''}</td></tr>"
        for k, s, st, h, p in wait) or "<tr><td colspan=5 class='mut'>확인 대기·보류 중인 확인표가 없습니다.</td></tr>"
    after = {
        "KPP 실출하 확인 대기(출하)": c.execute(
            "SELECT COUNT(*) FROM event e WHERE e.kind='출하' AND NOT EXISTS (SELECT 1 FROM doc d WHERE d.event_id=e.id"
            " AND d.status='확정' AND json_extract(d.confirmed,'$.KPP실출하') IS NOT NULL"
            " AND json_extract(d.confirmed,'$.KPP실출하')<>'')").fetchone()[0],
        "관급 청구 명세 확인 대기": c.execute("SELECT COUNT(*) FROM bill_spec WHERE state='확인 대기'").fetchone()[0],
        "단가 미결 돈 줄": c.execute("SELECT COUNT(*) FROM money WHERE price_state='미결'").fetchone()[0],
        "생산 연결 확인 대기": c.execute("SELECT COUNT(*) FROM covered WHERE state='확인 대기'").fetchone()[0],
    }
    kinds = "".join(f"<button class='sec' name='kind' value='{k}'>{k}</button> " for k in ("매입", "출하"))
    body = f"""
<section><h2>새 거래</h2>
<form method="post" action="/receive">
<div class="row"><label>증빙 이름 <span class="mut">(사진 파일명 등, 비우면 자동)</span><input type="text" name="key"></label></div>
<label>DEX 처리 결과 <textarea name="dex" placeholder="DEX가 읽은 결과를 그대로 붙여 넣습니다"></textarea></label>
<p><button>확인표 만들기</button></p></form>
<form method="post" action="/receive" class="mut">또는 증빙 없이 직접 입력: {kinds}</form></section>
<section><h2>확인 대기 · 보류 ({len(wait)})</h2>
<table><thead><tr><th>증빙</th><th>종류</th><th>업무일</th><th>출처</th><th>상태</th></tr></thead><tbody>{rows}</tbody></table>
<p class="mut">저장 후 남은 확인: {' · '.join(f'{k} {n:,}' for k, n in after.items())}</p>
<p class="mut">{esc(stock_text(c, "PLT.KPP", "EA")) if entry.item_row(c, "PLT.KPP") else ""}</p></section>"""
    log("첫 화면", waiting=len(wait))
    return page("ETM", body, q.get("msg"), "home")


def receive(form):
    key = (form.get("key") or "").strip() or f"화면 입력 {datetime.now():%Y-%m-%d %H:%M:%S}"
    c = conn()
    with c:
        if form.get("kind"):
            kind = form["kind"]
            v = {"거래종류": kind, **{k: None for k in entry.REQUIRED[kind]}, "전표번호": None}
            if kind == "매입":
                v.update({"부가세": "별도", "지급상태": "미결", "지급예정일": None, "결제수단": None, "용도": None, "계정": None})
            else:
                v.update({"현장담당": None, "청구예정일": None, "KPP실출하": None})
            for i in (1, 2, 3):
                v.update({f"품목{i}": None, f"수량{i}": None, f"단위{i}": None, f"단가{i}": None})
            entry.receive(c, key, None, "직접입력", values=v, raw_values={})
        else:
            if not (form.get("dex") or "").strip():
                return redirect("/?msg=" + quote("DEX 결과가 비어 있습니다"))
            entry.receive(c, key, form["dex"].strip(), "DEX v0.3")
    log("받기", key=key, kind=form.get("kind") or "DEX", chars=len(form.get("dex") or ""))
    return redirect("/doc?key=" + quote(key))


def doc(q):
    c = conn()
    key = q["key"]
    t = entry.sheet(c, key)
    log("확인표 열기", key=key, status=t["doc"]["status"], via=q.get("_via"), same=[e for e, _ in t["same"]], missing=t["missing"])
    d, final = t["doc"], t["final"]
    st = {"확정": "ok", "보류": "bad"}.get(d["status"], "")
    head = (f"<h2>확인표 · {esc(key)}</h2><p class='mut'>{esc(d['source'])} · <span class='{st}'>{esc(d['status'])}</span>"
            + (f" — {esc(d['hold'])}" if d["hold"] else "")
            + (f" · <a href='/event?id={d['event_id']}'>거래 {d['event_id']} 보기</a>" if d["event_id"] else "") + "</p>")
    same = ""
    if t["same"]:
        same = "<div class='box'><b>저장 전에 확인: 이미 있는 거래일 수 있습니다</b><ul>" + "".join(
            f"<li><a href='/event?id={e}' target='_blank'>거래 {e}</a> — {esc(why)}</li>" for e, why in t["same"]) + "</ul>"
        exact = [e for e, why in t["same"] if why.startswith("같은 종류")]
        if exact and d["status"] != "확정":
            same += (f"<form method='post' action='/doc'><input type='hidden' name='key' value='{esc(key)}'>"
                     f"<button class='sec' name='action' value='link:{exact[0]}'>값은 그대로, 거래 {exact[0]}에 증빙만 연결</button></form>")
        same += "</div>"
    rows = []
    for r in t["rows"]:
        k = r["칸"]
        locked = LOCKED.match(k) or isinstance(r["확정값"], (dict, list))
        cell = (f"<span class='mut'>{esc(val(r['확정값']))}</span>" if locked else
                f"<input type='text' name='f:{esc(k)}' value='{esc(val(r['확정값']))}'>")
        label = esc(k) + (f"<br><span class='warn'>{esc(r['질문'])}</span>" if r["질문"] else "")
        if r["표시"] == "!":
            label = f"<span class='bad'>! {label}</span><br><span class='mut'>꼭 확인할 값</span>"
        rows.append(f"<tr class='{'chg' if r['표시'] == '*' else ''}'><td>{label}</td><td>{esc(entry.show(r['원문값']))}</td>"
                    f"<td>{esc(entry.show(r['제안값']))}</td><td class='mut'>{esc(r['근거'])}</td><td>{cell}</td></tr>")
    checks = "".join(f"<li><b>{esc(a)}</b>: <span class='{'warn' if '안 함' in b or '대기' in b or '안 됨' in b else ''}'>{esc(b)}</span></li>"
                     for a, b in t["checks"])
    miss = (f"<div class='box bad'>비어 있는 핵심값: {esc(', '.join(t['missing']))} — 이대로 저장하면 보류됩니다.</div>"
            if t["missing"] else "")
    body = f"""<section>{head}{same}
<form method="post" action="/doc"><input type="hidden" name="key" value="{esc(key)}">
<p class="mut">고칠 칸만 바꾸고 저장합니다. 바뀐 칸은 노란색, <span class="bad">!</span>는 비어 있는 핵심값입니다.</p>
<table><thead><tr><th>칸</th><th>원문값</th><th>제안값</th><th>제안 근거</th><th>확정값</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
{miss}
<p class="row"><button name="action" value="save">저장</button>
<span><input type="text" name="hold" placeholder="보류 사유"></span><button class="sec" name="action" value="hold">보류</button></p>
</form></section>
<section><h2>ETM이 한 대조 · 확인되지 않은 것</h2><ul>{checks}</ul></section>"""
    return page("확인표 " + key, body, q.get("msg"), "doc:" + key)


def parse_cell(k, s):
    s = s.strip()
    if s == "":
        return None
    if NUM.match(k):
        try:
            return float(s.replace(",", ""))
        except ValueError:
            return s
    return s


def doc_post(form):
    c = conn()
    key = form["key"]
    act = form.get("action", "save")
    if act == "hold":
        entry.confirm(c, key, hold=form.get("hold") or "담당자 보류")
        log("보류", key=key, reason=form.get("hold"))
        return redirect("/?msg=" + quote(f"{key} 보류"))
    if act.startswith("link:"):
        r = entry.confirm(c, key, link_event=int(act[5:]))
        log("증빙만 연결", key=key, event=r["event_id"])
        return redirect(f"/event?id={r['event_id']}&msg=" + quote("증빙만 연결했습니다. 장부 변경 0"))
    t = entry.sheet(c, key)
    cur = t["final"]
    changes = {}
    for name, s in form.items():
        if not name.startswith("f:"):
            continue
        k = name[2:]
        if s.strip() != val(cur.get(k)).strip():
            changes[k] = parse_cell(k, s)
    again = repeated(c, t["final"], changes)
    try:
        r = entry.confirm(c, key, changes)
        log("저장", key=key, status=r["status"], event=r.get("event_id"), changed=sorted(changes), again=again,
            hold=r.get("hold"))
    except ValueError as e:
        log("저장 실패", key=key, error=str(e))
        return redirect(f"/doc?key={quote(key)}&msg=" + quote(f"저장하지 못했습니다: {e}"))
    if r["status"] != "확정":
        return redirect(f"/doc?key={quote(key)}&msg=" + quote(f"보류됨 — {r.get('hold')}"))
    n = {k: r.get(k, 0) for k in ("moves_added", "moves_removed", "money_added", "money_removed")}
    msg = (f"저장했습니다. 재고 이동 +{n['moves_added']} −{n['moves_removed']}, 돈 줄 +{n['money_added']} −{n['money_removed']}"
           + (f" · 확인 대기 {len(r['확인 대기'])}" if r.get("확인 대기") else "") + f" (바꾼 칸 {len(changes)}개)")
    return redirect(f"/event?id={r['event_id']}&msg=" + quote(msg))


def event(q):
    c = conn()
    ev = int(q["id"])
    text = entry.detail(c, ev)
    row = c.execute("SELECT e.kind, p.name, e.party_id FROM event e LEFT JOIN party p ON p.id=e.party_id WHERE e.id=?", (ev,)).fetchone()
    if not row:
        return page("없음", f"<section>거래 {ev} 없음</section>")
    kind, party, pid = row
    docs = c.execute("SELECT doc_key, source, status FROM doc WHERE event_id=? ORDER BY id", (ev,)).fetchall()
    dl = "".join(f"<li><a href='/doc?key={quote(k)}'>{esc(k)}</a> · {esc(s)} · {esc(st)}</li>" for k, s, st in docs) \
        or "<li class='mut'>확인표 없음(시트 이관 기록)</li>"
    items = [r[0] for r in c.execute("SELECT DISTINCT item_code FROM move WHERE event_id=?", (ev,))]
    stk = "".join(f"<li>{esc(stock_text(c, code, entry.item_row(c, code)[3]))}</li>" for code in items)
    opn = []
    for d, word in (("AP", "줄 돈(미결 채무)"), ("AR", "받을 돈(미결 채권)")):
        n, tot = c.execute(
            "SELECT COUNT(*), COALESCE(SUM(rem),0) FROM (SELECT (m.amount+m.vat)-COALESCE((SELECT SUM(s.amount) FROM settle s"
            " WHERE s.money_id=m.id AND NOT s.cancelled),0) AS rem FROM money m WHERE m.party_id=? AND m.dir=?) WHERE rem>0.5",
            (pid, d)).fetchone()
        if n:
            opn.append(f"<li>{esc(party)} {word}: {tot:,.0f}원 · {n}줄</li>")
    body = f"""<section><h2>거래 {ev}</h2><pre>{esc(text)}</pre></section>
<section><h2>지금 상태</h2><ul>{stk}{''.join(opn) or '<li class="mut">미결 돈 없음</li>'}</ul></section>
<section><h2>증빙</h2><ul>{dl}</ul>
<form method="post" action="/correct"><input type="hidden" name="id" value="{ev}">
<button class="sec">이 거래 정정하기 (확인표 열기)</button> <span class="mut">바꾼 칸만 반영합니다. 빈칸으로 둔 KPP 실출하는 기존 이동을 유지합니다.</span></form></section>"""
    log("거래 상세", event=ev, via=q.get("_via"))
    return page(f"거래 {ev}", body, q.get("msg"), f"event:{ev}")


def correct(form):
    c = conn()
    ev = int(form["id"])
    n = c.execute("SELECT COUNT(*) FROM doc WHERE doc_key LIKE ?", (f"정정 거래 {ev} #%",)).fetchone()[0]
    key = f"정정 거래 {ev} #{n + 1}"
    try:
        v, why = entry.event_values(c, ev)
    except ValueError as e:
        return redirect(f"/event?id={ev}&msg=" + quote(str(e)))
    v["_근거"] = why
    with c:
        entry.receive(c, key, None, "정정", values=v, raw_values={k: x for k, x in v.items() if k != "_근거"}, event_id=ev)
    return redirect("/doc?key=" + quote(key))


def find(q):
    c = conn()
    s = (q.get("q") or "").strip()
    rows = c.execute(
        "SELECT e.id, e.kind, e.date, e.no, p.name, e.source FROM event e LEFT JOIN party p ON p.id=e.party_id"
        " WHERE e.no LIKE ? OR e.source LIKE ? OR e.id IN (SELECT event_id FROM doc WHERE doc_key LIKE ?)"
        " ORDER BY e.date DESC LIMIT 100", (f"%{s}%",) * 3).fetchall() if s else []
    docs = c.execute("SELECT doc_key, status FROM doc WHERE doc_key LIKE ? AND event_id IS NULL", (f"%{s}%",)).fetchall() if s else []
    body = "".join(f"<tr><td><a href='/event?id={e}'>거래 {e}</a></td><td>{esc(k)}</td><td>{esc(d)}</td><td>{esc(no)}</td>"
                   f"<td>{esc(p)}</td><td class='mut'>{esc(src)}</td></tr>" for e, k, d, no, p, src in rows)
    body += "".join(f"<tr><td><a href='/doc?key={quote(k)}'>확인표</a></td><td colspan=4>{esc(k)}</td><td>{esc(st)}</td></tr>"
                    for k, st in docs)
    log("검색", q=s, hits=len(rows) + len(docs), via=q.get("_via"))
    if len(rows) == 1 and not docs:
        return redirect(f"/event?id={rows[0][0]}")
    return page("검색", f"<section><h2>‘{esc(s)}’ 검색 결과 {len(rows) + len(docs)}건</h2><table><thead><tr><th>거래</th><th>종류</th>"
                       f"<th>날짜</th><th>번호</th><th>상대</th><th>출처</th></tr></thead><tbody>{body}</tbody></table></section>")


def month(q):
    c = conn()
    m, b = q.get("month") or "", q.get("bill") or ""
    bills = [r[0] for r in c.execute("SELECT DISTINCT p.name FROM money m JOIN party p ON p.id=m.party_id WHERE m.dir='AR' ORDER BY 1")]
    opts = "".join(f"<option{' selected' if x == b else ''}>{esc(x)}</option>" for x in bills)
    form = (f"<section><h2>월 정산</h2><form class='row'><label>상차월<input type='text' name='month' value='{esc(m)}' placeholder='2026-11'></label>"
            f"<label>청구상대<select name='bill'><option></option>{opts}</select></label><span><button>조회</button></span></form></section>")
    if not (m and b):
        return page("월 정산", form)
    r = month_bill(c, m, b)
    log("월 정산", month=m, bill=b, via=q.get("_via"))
    evs = {no: e for no, e in c.execute("SELECT e.no, e.id FROM event e JOIN party p ON p.id=e.party_id WHERE p.name=?"
                                         " AND substr(e.date,1,7)=? AND e.kind='출하'", (b, m))}
    link = lambda no: f"<a href='/event?id={evs[no]}'>{esc(no)}</a>" if no in evs else esc(no)
    out = [f"<p>송장 {len(r['invoices'])}건 · 줄 {r['lines']}개 · 수량 "
           + " · ".join(f"{esc(u or '단위 없음')} {qq:,.6g}" for u, qq in sorted(r["units"].items())) + "</p>",
           f"<p><b>확정 금액 {r['confirmed_total']:,.0f}원 + 부가세 {r['confirmed_vat']:,.0f}원</b>"
           + (f" · <span class='warn'>확인 대기 {r['pending_count']}줄 (참고 {r['pending_ref']:,.0f}원)</span>" if r["pending_count"] else "")
           + "</p>"]
    if r["public_invoices"]:
        out.append(f"<p class='mut'>관급 송장 {len(r['public_invoices'])}건: 단가 VAT 포함 → 공급가·부가세로 나눔</p>")
    rows = []
    for demand, sites in r["tree"].items():
        for site, items in sites.items():
            for code, n in items.items():
                rows.append(f"<tr><td>{esc(demand)}</td><td>{esc(site)}</td><td>{esc(n['name'])}</td><td>{n['qty']:,.6g} {esc(n['unit'])}</td>"
                            f"<td>{n['confirmed']:,.0f}" + (f"<br><span class='warn'>확인 대기 {n['pending']}줄</span>" if n["pending"] else "")
                            + f"</td><td>{', '.join(link(x) for x in n['invoices'])}</td></tr>")
    for d, names in r["same_site_candidates"]:
        out.append(f"<p class='warn'>※ {esc(d)}: 띄어쓰기만 다른 현장 {len(names)}개({esc(' / '.join(names))}). 같은 하차지로 확인되면 묶습니다.</p>")
    body = form + f"""<section><h2>{esc(m)} · {esc(b)}</h2>{''.join(out)}
<table><thead><tr><th>수요처</th><th>현장</th><th>품목</th><th>수량</th><th>확정 금액(원)</th><th>원천 송장</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></section>"""
    return page("월 정산", body)


def note(form):
    log("불편 기록", kind=form.get("kind"), text=form.get("text"), here=form.get("here"))
    here = form.get("here") or ""
    back = ("/doc?key=" + quote(here[4:])) if here.startswith("doc:") else (f"/event?id={here[6:]}" if here.startswith("event:") else "/")
    return redirect(back + ("&" if "?" in back else "?") + "msg=" + quote("기록했습니다"))


def repeated(c, v, changes):
    """담당자가 직접 넣은 값 중 같은 상대의 지난 확정 확인표에 이미 있던 값(= ETM이 미리 채울 수 있었던 입력)."""
    kind, cp = v.get("거래종류"), entry.counterparty(v) if v.get("거래종류") in ("매입", "출하") else None
    if not cp:
        return []
    for (x,) in c.execute("SELECT confirmed FROM doc WHERE status='확정' AND confirmed IS NOT NULL ORDER BY id DESC"):
        u = json.loads(x)
        if u.get("거래종류") == kind and entry.counterparty(u) == cp:
            return sorted(k for k, x in changes.items() if x not in (None, "") and u.get(k) == x
                          and not re.match(r"^(업무일|전표번호|수량\d+)$", k))
    return []


# -- 서버 ---------------------------------------------------------------------------
class Redirect(Exception):
    pass


def redirect(url):
    raise Redirect(url)


ROUTES = {("GET", "/"): home, ("GET", "/doc"): doc, ("GET", "/event"): event, ("GET", "/find"): find, ("GET", "/month"): month,
          ("POST", "/receive"): receive, ("POST", "/doc"): doc_post, ("POST", "/correct"): correct, ("POST", "/note"): note}


class H(BaseHTTPRequestHandler):
    def _go(self, method):
        u = urlparse(self.path)
        if method == "GET":
            args = {k: v[0] for k, v in parse_qs(u.query).items()}
            ref = urlparse(self.headers.get("Referer") or "")
            args["_via"] = ref.path + (("?" + ref.query) if ref.query else "") if ref.path else None
        else:
            n = int(self.headers.get("Content-Length") or 0)
            args = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode(), keep_blank_values=True).items()}
        fn = ROUTES.get((method, u.path))
        try:
            if not fn:
                self.send_error(404)
                return
            out = fn(args)
            data = out.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except Redirect as r:
            self.send_response(303)
            self.send_header("Location", str(r))
            self.end_headers()
        except KeyError as e:
            data = page("오류", f"<section class='bad'>찾을 수 없음: {esc(e)}</section>").encode()
            self.send_response(404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(data)

    def do_GET(self):
        self._go("GET")

    def do_POST(self):
        self._go("POST")

    def log_message(self, *a):
        pass


def main(argv=None):
    global DB
    ap = argparse.ArgumentParser(description="ETM 담당자 화면")
    ap.add_argument("--db", required=True)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--log", default=None, help="하루 업무 시험 기록 파일 (기본 <DB>.usage.jsonl, 'off'면 남기지 않음)")
    a = ap.parse_args(argv)
    global LOG
    DB = a.db
    LOG = None if a.log == "off" else (a.log or a.db + ".usage.jsonl")
    conn().close()
    print(f"ETM 화면: http://127.0.0.1:{a.port}/")
    ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()


if __name__ == "__main__":
    main()
