"""기록 → 확인표 → 저장 → 조회 시험. 실행: python3 -m unittest tests.test_entry"""
import json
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

    def test_confirmed_name_is_remembered(self):
        D.run(self.db, log=lambda *_: None)
        c = E.connect(self.db)
        # 지마켓 벽시계를 한 번 확정했으므로 같은 원문은 다음부터 바로 채워진다
        self.assertEqual(E.find_item(c, "와이드 무소음 벽시계", "지마켓"), "SUB.벽시계")
        self.assertEqual(E.find_item(c, "와이마 무소음 벽시계 사무실 거실 교실 인테리어 국산 원형", "지마켓"), "SUB.벽시계")

    def test_item_change_clears_stale_price(self):
        D.run(self.db, log=lambda *_: None)          # 성신 규사#4 53,000원 확정 이력이 생긴다
        c = E.connect(self.db)
        with c:
            c.execute("INSERT INTO item(code,name,type,base_unit,conv) VALUES ('MAT.AGG.SIL5','규사#5','MAT','KG','{\"TON\":1000}')")
            E.receive(c, "next", D.DEX["DEX 2026.11.11#2"].replace("20261110100448478737 26", "N-2"))
        prop = E._doc(c, "next")["proposal"]
        self.assertEqual((prop["품목1"], prop["단가1"]), ("MAT.AGG.SIL4", 53000))      # 직전 확정 단가 제안
        f = E.apply_changes(c, prop, {"품목1": "MAT.AGG.SIL5"})
        self.assertIsNone(f["단가1"])                    # 새 품목에는 근거가 없으니 지운다
        f = E.apply_changes(c, prop, {"품목1": "MAT.AGG.SIL5", "단가1": 50000})
        self.assertEqual(f["단가1"], 50000)              # 사용자가 함께 준 단가는 그대로
        f = E.apply_changes(c, prop, {"품목1": "MAT.AGG.SIL4"})
        self.assertEqual(f["단가1"], 53000)              # 같은 품목이면 제안 유지

    def test_migrated_db_has_mat_alias(self):
        # 이관 DB도 ETM.MAT 별칭(성신 SDC08 → MAT.AGG.SIL4)을 갖고, 같은 DEX 원문에서 품목을 제안한다
        from core.migrate import migrate
        d = tempfile.mkdtemp()
        w = lambda n, v: json.dump({"values": v}, open(os.path.join(d, n), "w"), ensure_ascii=False)
        w("sku.json", [["h"], ["1", "MAT.AGG.SIL4", "원자재", "MAT.", "골재", "AGG.", "규사#4", "SIL4.", "없음", "NA."]])
        for n in ("cost.json", "ship.json", "prod.json", "raw1.json"):
            w(n, [["h"]])
        w("stock5.json", [])
        c = migrate(d, os.path.join(d, "m.db"))
        self.assertIn("성신:SDC08", json.loads(c.execute("SELECT aliases FROM item WHERE code='MAT.AGG.SIL4'").fetchone()[0]))
        c.close()
        c = E.connect(os.path.join(d, "m.db"))
        with c:
            E.receive(c, "k", D.DEX["DEX 2026.11.11#2"])
        self.assertEqual(E._doc(c, "k")["proposal"]["품목1"], "MAT.AGG.SIL4")


if __name__ == "__main__":
    unittest.main()
