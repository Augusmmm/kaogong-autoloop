#!/usr/bin/env python3
"""导出精简的考公复盘快照（<5KB），供 agent-autoloop Agent 低 Token 消费。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.db import connect_db, get_dashboard_data, today_str  # noqa: E402


def build_summary() -> dict:
    conn = connect_db()
    dash = get_dashboard_data(conn)
    untagged = conn.execute(
        """
        SELECT w.id, q.module, q.stem, q.correct_answer, w.last_user_answer,
               w.error_category, w.error_tag, w.wrong_count, p.title AS paper_title
        FROM wrong_questions w
        JOIN questions q ON q.id = w.question_id
        JOIN papers p ON p.id = q.paper_id
        WHERE w.status != 'mastered'
        ORDER BY CASE WHEN w.error_tag='待归因' THEN 0 ELSE 1 END, w.wrong_count DESC, w.id DESC
        LIMIT 5
        """
    ).fetchall()
    weak_formulas = conn.execute(
        """
        SELECT id, module, title, mastery
        FROM formulas
        WHERE mastery IN ('unseen', 'fuzzy')
        ORDER BY priority DESC, id ASC
        LIMIT 6
        """
    ).fetchall()
    conn.close()

    return {
        "date": today_str(),
        "exam_profile": "浙江省考 A 类（综合管理）",
        "mode": "刷题在粉笔完成；本系统仅做复盘、知识点整理与错题归档（不排每日计划）",
        "overview": dash["overview"],
        "roi_top3": dash["roi_ranked"],
        "modules": [
            {
                "module": m["module"],
                "accuracy": m["accuracy"],
                "target": m["target"],
                "gap": m["gap"],
                "roi": m["roi_score"],
                "gain_q": m["gain_questions"],
                "wrong": m["wrong"],
                "total": m["answered"],
            }
            for m in dash["module_stats"]
        ],
        "error_categories": dash["error_cat_stats"],
        "top_error_tags": dash["error_tag_stats"][:8],
        "wrong_samples": [
            {
                "wrong_id": r["id"],
                "module": r["module"],
                "paper": r["paper_title"][:20],
                "stem": (r["stem"] or "").replace("\n", " ")[:60],
                "ans": f"选{r['last_user_answer']}/对{r['correct_answer']}",
                "cat": r["error_category"],
                "tag": r["error_tag"],
                "wrong_count": r["wrong_count"],
            }
            for r in untagged
        ],
        "priority_knowledge": [
            {"id": r["id"], "module": r["module"], "title": r["title"], "mastery": r["mastery"]}
            for r in weak_formulas
        ],
    }


def main() -> int:
    out = ROOT / "data" / "autoloop_summary.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    summary = build_summary()
    out.write_text(json.dumps(summary, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"已导出考公复盘摘要 -> {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
