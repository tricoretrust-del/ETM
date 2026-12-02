"""기록 → 확인표 → 저장 → 조회 시험. 실행: python3 -m unittest tests.test_entry"""
import os
import tempfile
import unittest

from core import entry as E
from core import entry_demo as D


class Entry(unittest.TestCase):
    def setUp(self):
        self.db = os.path.join(tempfile.mkdtemp(), "t.db")

    def test_three_cases_pass(self):
        checks = D.run(self.db, log=lambda *_: None)
        bad = [x for x in checks if not x[4]]
        self.assertFalse(bad, "\n".join(f"{c} {w}: 기대 {e} / 실제 {a}" for c, w, e, a, _ in bad))

    def test_parse_dex_keeps_raw_values(self):
        v = E.parse_dex(D.DEX["DEX 2026.11.11#2"])
        self.assertEqual((v["거래종류"], v["업무일"], v["상대"], v["지급"]), ("원자재 매입", "2026-11-11", "성신", "성신"))
        self.assertEqual(v["품목들"], [{"원문": "SDC08 30.33톤", "품명": "SDC08", "수량": 30.33, "단위": "TON"}])
        self.assertEqual(E.parse_dex(D.DEX["DEX 2026.11.10#2"])["송장팔레트"], 13)

    def test_missing_key_value_holds_without_posting(self):
        c = E.connect(self.db)
        D.seed(c)
        with c:
            E.receive(c, "k", D.DEX["DEX 2026.11.11#2"])
        r = E.confirm(c, "k")                       # 단가 미확정
        self.assertEqual(r["status"], "보류")
        self.assertIn("단가1", r["hold"])
        self.assertEqual(c.execute("SELECT COUNT(*) FROM event").fetchone()[0], 0)

    def test_supplier_scoped_alias(self):
        c = E.connect(self.db)
        D.seed(c)
        self.assertEqual(E.find_item(c, "SDC08", "성신"), "MAT.AGG.SIL4")
        self.assertIsNone(E.find_item(c, "SDC08", "BMC"))       # 다른 공급처면 확인


if __name__ == "__main__":
    unittest.main()
