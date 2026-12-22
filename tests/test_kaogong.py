import json
import tempfile
import unittest
from pathlib import Path

from backend.db import connect_db, get_dashboard_data, sm2_next, upsert_wrong_question
from backend.formulas_seed import FORMULAS, seed_formulas
from scripts.verify_kaogong import check_review_file


class TestKaogongCore(unittest.TestCase):
    def test_sm2_progression(self):
        ef, interval, reps, _, status = sm2_next(2.5, 1, 0, 4)
        self.assertEqual((interval, reps, status), (1, 1, "reviewing"))
        ef, interval, reps, _, status = sm2_next(ef, interval, reps, 4)
        self.assertEqual((interval, reps, status), (3, 2, "reviewing"))
        ef, interval, reps, _, status = sm2_next(ef, interval, reps, 4)
        self.assertEqual((interval, reps, status), (7, 3, "reviewing"))
        ef, interval, reps, _, status = sm2_next(ef, interval, reps, 5)
        self.assertGreaterEqual(interval, 15)
        self.assertEqual(status, "mastered")

        # 答错重来
        ef2, interval2, reps2, _, status2 = sm2_next(ef, interval, reps, 1)
        self.assertEqual((interval2, reps2, status2), (1, 0, "active"))
        self.assertGreaterEqual(ef2, 1.3)

    def test_db_and_dashboard(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect_db(Path(tmp) / "test.db")
            added = seed_formulas(conn)
            self.assertEqual(added, len(FORMULAS))
            conn.execute(
                "INSERT INTO papers (title, short_title, source_type, exam_year, question_count, answered_count, correct_count, has_answer_key, imported_at) VALUES ('p1', 'p1', 'exam', 2026, 2, 2, 1, 1, '2026-12-22')"
            )
            conn.execute(
                "INSERT INTO questions (paper_id, q_num, module, stem, options_json, correct_answer, fenbi_user_answer, fenbi_is_correct, created_at) VALUES (1, 1, '资料分析', '增长率是多少', '{}', 'B', 'A', 0, '2026-12-22')"
            )
            wid = upsert_wrong_question(conn, 1, user_answer="A", error_tag="口径/审题失误")
            self.assertGreater(wid, 0)
            dash = get_dashboard_data(conn)
            self.assertEqual(dash["overview"]["wrong_due"], 1)
            self.assertEqual(dash["overview"]["history_answered"], 1)
            conn.close()

    def test_verifier_pass_and_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "good.md"
            good.write_text(
                "# 测试复盘\n\n## 复盘结论\n重点问题清晰。\n\n## 错题归因\n口径失误。\n\n## 关联公式\n基期=现期/(1+r)。\n\n## 下一步动作\n明日练习资料分析两篇，每篇七分钟内完成并先写定义式。\n",
                encoding="utf-8",
            )
            res = check_review_file(good)
            self.assertEqual(res["verdict"], "PASS")

            bad = Path(tmp) / "bad.md"
            bad.write_text("# 不完整\n\n## 复盘结论\n" + "只有这一节内容凑够长度。" * 10 + "\n", encoding="utf-8")
            res2 = check_review_file(bad)
            self.assertEqual(res2["verdict"], "FAIL")
            self.assertIn("关联公式", res2["missing"])


if __name__ == "__main__":
    unittest.main()
