"""KPP 유지 · 단가 후보 날짜 제한 · 같은 거래 후보 · 담당자 화면(정정·검색)."""
import os
import tempfile
import unittest

from core import entry as E
from core import entry_demo as D
from core import web as W

STUB = lambda text, supplier, history: (None, None)


def kpp(c, ev):
    return c.execute("SELECT COALESCE(SUM(qty),0) FROM move WHERE event_id=? AND item_code='PLT.KPP'", (ev,)).fetchone()[0]


class Screen(unittest.TestCase):
    def setUp(self):
        E.CLASSIFIER = STUB
        self.db = os.path.join(tempfile.mkdtemp(), "t.db")
        self.c = E.connect(self.db)
        D.seed(self.c)
        v = dict(D.PUBLIC, 관급="예")                      # 시트 이관처럼 확인표 없이 장부에만 있는 출하
        with self.c:
            self.ev, _ = E.post(self.c, None, v, "3.출고!3569")

    def correct(self, n=1):
        v, why = E.event_values(self.c, self.ev)
        v["_근거"] = why
        key = f"정정 거래 {self.ev} #{n}"
        with self.c:
            E.receive(self.c, key, None, "정정", values=v, raw_values=v, event_id=self.ev)
        return key

    def test_blank_kpp_keeps_migrated_move(self):
        key = self.correct()
        self.assertIsNone(E._doc(self.c, key)["proposal"]["KPP실출하"])
        r = E.confirm(self.c, key, {"단가2": 29000})
        self.assertEqual((r["moves_added"], r["moves_removed"], r["money_added"], r["money_removed"]), (0, 0, 1, 1))
        self.assertEqual(kpp(self.c, self.ev), 13)
        self.assertIn("13개 · 시트 이관값 · 실출하 확인 대기", E.detail(self.c, self.ev))
        r = E.confirm(self.c, key)                         # 같은 확인 반복: 추가 변경 없음
        self.assertEqual(sum(r[k] for k in ("moves_added", "moves_removed", "money_added", "money_removed")), 0)

    def test_explicit_kpp_changes_move(self):
        r = E.confirm(self.c, self.correct(), {"KPP실출하": 12})
        self.assertEqual((r["moves_added"], r["moves_removed"]), (1, 1))
        self.assertEqual(kpp(self.c, self.ev), 12)
        self.assertIn("12개 · 실출하 확인", E.detail(self.c, self.ev))
        E.confirm(self.c, self.correct(2))                 # 다음 정정에서 빈칸: 확인한 12 유지
        self.assertEqual(kpp(self.c, self.ev), 12)

    def test_price_candidate_not_from_later_date(self):
        base = {"거래종류": "매입", "지급상대": "성신", "부가세": "별도", "품목1": "MAT.AGG.SIL4", "수량1": 1, "단위1": "TON"}
        with self.c:
            E.post(self.c, None, dict(base, 업무일="2026-10-30", 단가1=50000), "시트!1")
            E.post(self.c, None, dict(base, 업무일="2026-11-30", 단가1=51000), "시트!2")
        p, why = E.last_price(self.c, "성신", "MAT.AGG.SIL4", "2026-11-11", basis=True)
        self.assertEqual(p, 50000)
        self.assertIn("2026-10-30", why)
        self.assertEqual(E.last_price(self.c, "성신", "MAT.AGG.SIL4", "2026-12-01"), 51000)

    def test_same_invoice_warned_before_save(self):
        with self.c:
            E.receive(self.c, "다른 사진", source="시트", values=dict(D.PUBLIC))
        t = E.sheet(self.c, "다른 사진")
        self.assertEqual(t["same"][0][0], self.ev)
        self.assertTrue(any("시트 원장" in a and "수행 안 함" in b for a, b in t["checks"]))

    def test_screen_find_and_correct(self):
        W.DB = self.db
        with self.assertRaises(W.Redirect) as r:
            W.find({"q": "20261111-02"})
        self.assertEqual(str(r.exception), f"/event?id={self.ev}")
        with self.assertRaises(W.Redirect) as r:
            W.correct({"id": str(self.ev)})
        key = f"정정 거래 {self.ev} #1"
        html = W.doc({"key": key})
        self.assertIn("기존 이동 13개", html)
        form = {"key": key, "action": "save", **{f"f:{r['칸']}": W.val(r["확정값"]) for r in E.sheet(self.c, key)["rows"]}}
        form["f:단가2"] = "29000"
        with self.assertRaises(W.Redirect) as r:
            W.doc_post(form)
        self.assertIn("event?id=", str(r.exception))
        self.assertEqual(kpp(self.c, self.ev), 13)
        self.assertIn("13", W.event({"id": str(self.ev)}))


if __name__ == "__main__":
    unittest.main()


class Basis(unittest.TestCase):
    def test_stock_without_opening_is_migration_balance(self):
        from core.queries import stock_basis, stock_text
        c = E.connect(os.path.join(tempfile.mkdtemp(), "t.db"))
        D.seed(c)
        with c:
            E.post(c, None, dict(D.PUBLIC, 관급="예"), "3.출고!3569")     # KPP 13개 출하, 반입·기초 기록 없음
        b = stock_basis(c, "PLT.KPP")
        self.assertEqual((b["계산잔고"], b["출하"], b["확정"]), (-13, 13, False))
        self.assertIn("이관 계산 잔고 -13 EA — 실제 보유량 미확정", stock_text(c, "PLT.KPP", "EA"))
        with c:
            c.execute("INSERT INTO event(date,kind,source) VALUES ('2026-01-01','조정','실사')")
            c.execute("INSERT INTO move(event_id,item_code,qty,unit,base_qty,from_loc,to_loc,owner)"
                      " VALUES (last_insert_rowid(),'PLT.KPP',20,'EA',20,'opening','factory','KPP')")
        self.assertTrue(stock_text(c, "PLT.KPP", "EA").startswith("PLT.KPP: 공장 재고 7 EA"))

    def test_day_log_summary(self):
        from core.daylog import summary
        rows = [{"t": "2026-12-03T09:00:00", "what": "확인표 열기", "key": "A", "status": "확인 대기", "via": "/"},
                {"t": "2026-12-03T09:01:00", "what": "검색", "q": "x", "hits": 1, "via": "/doc?key=A"},
                {"t": "2026-12-03T09:01:00", "what": "거래 상세", "event": 5, "via": "/doc?key=A"},
                {"t": "2026-12-03T09:02:00", "what": "보류", "key": "A", "reason": "r"},
                {"t": "2026-12-03T09:02:00", "what": "확인표 열기", "key": "A", "status": "보류", "via": "/doc?key=A"},
                {"t": "2026-12-03T11:02:00", "what": "확인표 열기", "key": "A", "status": "보류", "via": "/find?q=A"},
                {"t": "2026-12-03T11:03:00", "what": "저장", "key": "A", "status": "확정", "changed": ["단가1"], "again": ["단가1"]}]
        s = summary(rows)
        self.assertEqual(s["2 근거 찾으러 나감"]["나간 횟수"], 1)
        self.assertEqual(s["3 보류 다시 찾기"]["다시 연 보류"], ["A: 120분 뒤 · 검색"])
        self.assertEqual(s["1 같은 정보 다시 입력"]["단서: 지난 확정값과 같은 값을 직접 넣은 칸(이번 전표에서 다시 확인할 값일 수 있음)"], {"단가1": 1})
