#!/usr/bin/env python3
"""导出精简的考公学习状态快照（<4KB），供 agent-autoloop Agent 低 Token 消费。"""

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
    due = conn.execute(
        """
        SELECT w.id, q.module, q.stem, q.correct_answer, w.last_user_answer,
               w.error_tag, w.wrong_count, w.next_review_date, p.title AS paper_title
        FROM wrong_questions w
        JOIN questions q ON q.id = w.question_id
        JOIN papers p ON p.id = q.paper_id
        WHERE w.status != 'mastered' AND w.next_review_date <= ?
        ORDER BY w.wrong_count DESC, w.next_review_date ASC
        LIMIT 12
        """,
        (today_str(),),
    ).fetchall()
    weak_formulas = conn.execute(
        """
        SELECT id, module, title, mastery
        FROM formulas
        WHERE mastery IN ('unseen', 'fuzzy')
        ORDER BY priority DESC, id ASC
        LIMIT 8
        """
    ).fetchall()
    conn.close()

    return {
        "date": today_str(),
        "overview": dash["overview"],
        "modules": [
            {
                "module": m["module"],
                "accuracy": m["accuracy"],
                "target": m["target"],
                "wrong": m["wrong"],
                "total": m["answered"],
            }
            for m in dash["module_stats"]
        ],
        "top_error_tags": dash["error_tag_stats"][:6],
        "due_wrong_samples": [
            {
                "wrong_id": r["id"],
                "module": r["module"],
                "paper": r["paper_title"][:20],
                "stem": (r["stem"] or "").replace("\n", " ")[:60],
                "ans": f"选{r['last_user_answer']}/对{r['correct_answer']}",
                "tag": r["error_tag"],
                "wrong_count": r["wrong_count"],
            }
            for r in due
        ],
        "priority_formulas": [
            {"id": r["id"], "module": r["module"], "title": r["title"], "mastery": r["mastery"]}
            for r in weak_formulas
        ],
    }


def main() -> int:
    out = ROOT / "data" / "autoloop_summary.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    summary = build_summary()
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已导出考公摘要 -> {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
