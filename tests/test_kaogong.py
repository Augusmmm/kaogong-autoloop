import tempfile
import unittest
from pathlib import Path

from backend.db import connect_db, get_dashboard_data, sm2_next, upsert_wrong_question
from backend.formulas_seed import FORMULAS, seed_formulas
from scripts.verify_kaogong import check_review_file


class TestKaogongCore(unittest.TestCase):
    def test_sm2_objective_threshold_and_slow_penalty(self):
        # 第一次秒杀 -> 间隔 2 天，streak=1，尚未达到客观掌握门槛
        ef, interval, reps, _, status, streak = sm2_next(2.5, 1, 0, 5, duration_sec=40, streak_ok=0)
        self.assertEqual((interval, reps, status, streak), (2, 1, "reviewing", 1))
        # 第二次答对但超时 (>90s) -> 降级为「勉强」，不涨 streak
        ef, interval, reps, _, status, streak = sm2_next(ef, interval, reps, 4, duration_sec=120, streak_ok=streak)
        self.assertEqual((status, streak), ("reviewing", 1))
        # 第三次限时内秒杀 -> 间隔 ≥7 且 streak ≥2 -> mastered
        ef, interval, reps, _, status, streak = sm2_next(ef, interval, reps, 5, duration_sec=35, streak_ok=streak)
        self.assertGreaterEqual(interval, 7)
        self.assertEqual(status, "mastered")
        self.assertEqual(streak, 2)

        # 又错了 -> 清零
        ef2, interval2, reps2, _, status2, streak2 = sm2_next(ef, interval, reps, 1, streak_ok=streak)
        self.assertEqual((interval2, reps2, status2, streak2), (1, 0, "active", 0))
        self.assertGreaterEqual(ef2, 1.3)

    def test_db_roi_and_two_level_tags(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn = connect_db(Path(tmp) / "test.db")
            added = seed_formulas(conn)
            self.assertEqual(added, len(FORMULAS))
            conn.execute(
                "INSERT INTO papers (title, short_title, source_type, exam_year, question_count, answered_count, correct_count, has_answer_key, imported_at) VALUES ('p1', 'p1', 'exam', 2026, 2, 2, 1, 1, '2026-12-23')"
            )
            conn.execute(
                "INSERT INTO questions (paper_id, q_num, module, stem, options_json, correct_answer, fenbi_user_answer, fenbi_is_correct, created_at) VALUES (1, 1, '资料分析', '增长率是多少', '{}', 'B', 'A', 0, '2026-12-23')"
            )
            wid = upsert_wrong_question(conn, 1, user_answer="A", error_tag="口径/审题失误")
            self.assertGreater(wid, 0)
            row = conn.execute("SELECT error_category, error_tag FROM wrong_questions WHERE id=?", (wid,)).fetchone()
            self.assertEqual((row["error_category"], row["error_tag"]), ("执行", "口径/审题失误"))
            dash = get_dashboard_data(conn)
            self.assertEqual(dash["exam_profile"], "浙江省考 A 类（综合管理）")
            self.assertTrue(len(dash["roi_ranked"]) >= 1)
            conn.close()

    def test_verifier_pass_and_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "good.md"
            good.write_text(
                "# 测试复盘\n\n## 复盘结论\n重点问题清晰。\n\n## 错题归因\n口径失误。\n\n## 关联公式\n基期=现期/(1+r)。\n\n## 下一步动作\n把待归因错题补齐二级标签与触发口诀并整理对应知识点卡。\n",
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
