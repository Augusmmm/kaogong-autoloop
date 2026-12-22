"""SQLite 数据库层：题库、粉笔试卷、公式卡、SM-2 错题本、作答记录与复盘报告。"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "kaogong.db"

MODULES = [
    "政治理论",
    "常识判断",
    "言语理解与表达",
    "数量关系",
    "判断推理",
    "资料分析",
]

MODULE_TARGETS: dict[str, float] = {
    "政治理论": 65.0,
    "常识判断": 65.0,
    "言语理解与表达": 82.0,
    "数量关系": 60.0,
    "判断推理": 78.0,
    "资料分析": 85.0,
}

ERROR_TAGS = [
    "概念/公式盲区",
    "口径/审题失误",
    "计算粗心",
    "时间不够/蒙题",
    "排他验证缺失",
    "时政/法律记忆缺口",
    "陷阱选项诱导",
    "待归因",
]

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS papers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL UNIQUE,
    short_title TEXT NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'exam', -- exam | collection | custom
    file_path TEXT,
    exam_year INTEGER,
    region TEXT DEFAULT '浙江',
    category TEXT DEFAULT '',
    question_count INTEGER DEFAULT 0,
    answered_count INTEGER DEFAULT 0,
    correct_count INTEGER DEFAULT 0,
    has_answer_key INTEGER DEFAULT 0,
    imported_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    q_num INTEGER NOT NULL,
    module TEXT NOT NULL,
    sub_type TEXT DEFAULT '',
    material TEXT DEFAULT '',
    stem TEXT NOT NULL,
    options_json TEXT NOT NULL DEFAULT '{}',
    correct_answer TEXT DEFAULT '',
    fenbi_user_answer TEXT DEFAULT '',
    fenbi_is_correct INTEGER, -- 1=对, 0=错, NULL=无答案/未做
    explanation TEXT DEFAULT '',
    page_num INTEGER,
    image_path TEXT DEFAULT '',
    has_visual INTEGER DEFAULT 0,
    is_starred INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE(paper_id, q_num)
);

CREATE TABLE IF NOT EXISTS formulas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,
    module TEXT NOT NULL,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    expression TEXT NOT NULL,
    signal_words TEXT DEFAULT '',
    mnemonic TEXT DEFAULT '',
    pitfalls TEXT DEFAULT '',
    example TEXT DEFAULT '',
    priority INTEGER DEFAULT 3, -- 1~5
    mastery TEXT NOT NULL DEFAULT 'unseen', -- unseen | fuzzy | mastered
    review_count INTEGER DEFAULT 0,
    last_reviewed_at TEXT,
    is_custom INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS wrong_questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    question_id INTEGER NOT NULL UNIQUE REFERENCES questions(id) ON DELETE CASCADE,
    first_wrong_at TEXT NOT NULL,
    last_wrong_at TEXT NOT NULL,
    wrong_count INTEGER NOT NULL DEFAULT 1,
    last_user_answer TEXT DEFAULT '',
    error_tag TEXT NOT NULL DEFAULT '待归因',
    user_note TEXT DEFAULT '',
    formula_slug TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active', -- active | reviewing | mastered
    ease_factor REAL NOT NULL DEFAULT 2.5,
    interval_days INTEGER NOT NULL DEFAULT 1,
    repetitions INTEGER NOT NULL DEFAULT 0,
    next_review_date TEXT NOT NULL,
    last_reviewed_at TEXT
);

CREATE TABLE IF NOT EXISTS practice_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    user_answer TEXT DEFAULT '',
    is_correct INTEGER, -- 1/0/NULL
    duration_sec INTEGER DEFAULT 0,
    mode TEXT DEFAULT 'practice', -- practice | wrong_review | quick_drill
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    review_type TEXT NOT NULL, -- imported_html | paper | daily | weekly | agent
    paper_id INTEGER REFERENCES papers(id) ON DELETE SET NULL,
    file_path TEXT DEFAULT '',
    summary TEXT DEFAULT '',
    content_md TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(title, review_type)
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_questions_module ON questions(module);
CREATE INDEX IF NOT EXISTS idx_questions_paper ON questions(paper_id);
CREATE INDEX IF NOT EXISTS idx_wrong_due ON wrong_questions(status, next_review_date);
CREATE INDEX IF NOT EXISTS idx_formulas_module ON formulas(module);
"""


def now_iso() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_str() -> str:
    return dt.date.today().isoformat()


def connect_db(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_SQL)
    return conn


def sm2_next(
    ease_factor: float,
    interval_days: int,
    repetitions: int,
    quality: int,
) -> tuple[float, int, int, str, str]:
    """SM-2 间隔重复计算。quality: 1=完全不会, 3=模糊, 4=想起来了, 5=秒杀。"""
    q = max(0, min(5, int(quality)))
    if q < 3:
        new_reps = 0
        new_interval = 1
        new_status = "active"
    else:
        new_reps = repetitions + 1
        if new_reps == 1:
            new_interval = 1
        elif new_reps == 2:
            new_interval = 3
        elif new_reps == 3:
            new_interval = 7
        else:
            new_interval = max(1, round(interval_days * ease_factor))
        new_interval = min(new_interval, 90)
        new_status = "mastered" if (new_reps >= 4 and new_interval >= 15 and q >= 4) else "reviewing"

    new_ef = max(1.3, round(ease_factor + (0.1 - (5 - q) * (0.08 + (5 - q) * 0.02)), 2))
    next_date = (dt.date.today() + dt.timedelta(days=new_interval)).isoformat()
    return new_ef, new_interval, new_reps, next_date, new_status


def upsert_wrong_question(
    conn: sqlite3.Connection,
    question_id: int,
    user_answer: str = "",
    error_tag: str | None = None,
    formula_slug: str | None = None,
    due_today: bool = True,
) -> int:
    now = now_iso()
    due = today_str() if due_today else (dt.date.today() + dt.timedelta(days=1)).isoformat()
    row = conn.execute(
        "SELECT id, wrong_count, error_tag, formula_slug FROM wrong_questions WHERE question_id = ?",
        (question_id,),
    ).fetchone()
    if row:
        new_tag = error_tag if error_tag else row["error_tag"]
        new_slug = formula_slug if formula_slug else row["formula_slug"]
        conn.execute(
            """
            UPDATE wrong_questions
            SET last_wrong_at = ?, wrong_count = wrong_count + 1,
                last_user_answer = ?, error_tag = ?, formula_slug = ?,
                status = 'active', repetitions = 0, interval_days = 1,
                next_review_date = ?
            WHERE id = ?
            """,
            (now, user_answer, new_tag, new_slug, due, row["id"]),
        )
        return int(row["id"])

    cur = conn.execute(
        """
        INSERT INTO wrong_questions
            (question_id, first_wrong_at, last_wrong_at, wrong_count,
             last_user_answer, error_tag, formula_slug, status,
             ease_factor, interval_days, repetitions, next_review_date)
        VALUES (?, ?, ?, 1, ?, ?, ?, 'active', 2.5, 1, 0, ?)
        """,
        (question_id, now, now, user_answer, error_tag or "待归因", formula_slug or "", due),
    )
    return int(cur.lastrowid)


def auto_guess_formula_slug(module: str, stem: str, material: str = "") -> str:
    """根据题干/模块启发式关联核心公式 slug。"""
    text = f"{stem} {material}"
    if module == "资料分析":
        if any(k in text for k in ["两期比重", "比重比上年", "上升", "下降"]) and "百分点" in text:
            return "zl-two-period-share"
        if any(k in text for k in ["比重", "占比", "占"]):
            return "zl-share-base"
        if any(k in text for k in ["间隔增长", "隔年"]):
            return "zl-gap-growth"
        if any(k in text for k in ["平均数", "人均", "每", "单价"]) and any(k in text for k in ["增长", "增速", "%"]):
            return "zl-avg-growth"
        if any(k in text for k in ["年均增长率", "年均增速"]):
            return "zl-cagr"
        if any(k in text for k in ["年均增量", "年均增加"]):
            return "zl-avg-delta"
        if any(k in text for k in ["混合", "合计", "总计"]) and "%" in text:
            return "zl-mix-growth"
        if any(k in text for k in ["增量", "增长量", "增加多少", "多多少"]):
            return "zl-growth-amount"
        if any(k in text for k in ["基期", "上年同期"]):
            return "zl-base-period"
        return "zl-baihuafen"
    if module == "数量关系":
        if any(k in text for k in ["工程", "甲单独", "乙单独", "效率", "完工", "施工", "合作"]):
            return "sl-engineering"
        if any(k in text for k in ["行程", "速度", "千米", "相遇", "追及", "时速", "出发"]):
            return "sl-distance"
        if any(k in text for k in ["利润", "成本", "售价", "折扣", "亏损", "盈利", "定价"]):
            return "sl-profit"
        if any(k in text for k in ["概率", "至少", "任取", "随机", "胜率"]):
            return "sl-probability"
        if any(k in text for k in ["至少有", "最多有", "最少", "至多", "保证"]):
            return "sl-extreme"
        if any(k in text for k in ["都", "只", "既", "参加", "喜欢", "集合"]):
            return "sl-inclusion"
        return "sl-triage-rule"
    if module == "言语理解与表达":
        if "依次填入" in text or "横线" in text:
            return "yy-cloze-verify"
        if any(k in text for k in ["排序", "语序正确"]):
            return "yy-sentence-order"
        return "yy-main-idea"
    if module == "判断推理":
        if any(k in text for k in ["最能支持", "最能加强", "前提", "假设"]):
            return "pd-strengthen"
        if any(k in text for k in ["最能削弱", "最不能削弱", "反驳", "质疑", "不能支持"]):
            return "pd-weaken"
        if any(k in text for k in ["推出", "必定", "一定为真", "如果", "只有", "除非"]):
            return "pd-translation"
        if "定义" in text:
            return "pd-definition"
        return "pd-tu-analog"
    if module == "政治理论":
        if any(k in text for k in ["全球", "倡议", "命运共同体", "多极化"]):
            return "zz-four-initiatives"
        return "zz-meetings-timeline"
    if module == "常识判断":
        if any(k in text for k in ["行政处罚", "罚款", "听证", "强制", "许可", "复议", "诉讼", "法"]):
            return "cs-admin-law"
        return "cs-admin-law"
    return ""


def auto_guess_error_tag(module: str, paper_title: str, q_num: int, stem: str) -> str:
    """结合用户 2026 浙江 B 复盘规律，为初始导入错题打启发式默认标签（用户可随时改）。"""
    if "2026年浙江省" in paper_title and module == "数量关系":
        return "时间不够/蒙题"
    if module in ("政治理论", "常识判断"):
        return "时政/法律记忆缺口"
    if module == "言语理解与表达" and ("依次填入" in stem or "横线" in stem):
        return "排他验证缺失"
    if module == "资料分析":
        return "口径/审题失误"
    if module == "数量关系":
        return "概念/公式盲区"
    if module == "判断推理" and any(k in stem for k in ["不能", "除外", "不属于", "不符合"]):
        return "口径/审题失误"
    return "待归因"


def get_dashboard_data(conn: sqlite3.Connection) -> dict[str, Any]:
    today = today_str()
    total_q = conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
    exam_q = conn.execute(
        "SELECT COUNT(*) FROM questions q JOIN papers p ON p.id=q.paper_id WHERE p.source_type='exam'"
    ).fetchone()[0]
    collection_q = total_q - exam_q
    paper_count = conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0]
    exam_paper_count = conn.execute("SELECT COUNT(*) FROM papers WHERE source_type='exam'").fetchone()[0]

    answered_row = conn.execute(
        """
        SELECT COUNT(*) AS cnt,
               SUM(CASE WHEN fenbi_is_correct = 1 THEN 1 ELSE 0 END) AS ok
        FROM questions
        WHERE fenbi_is_correct IS NOT NULL
        """
    ).fetchone()
    hist_answered = int(answered_row["cnt"] or 0)
    hist_correct = int(answered_row["ok"] or 0)
    hist_accuracy = round(hist_correct * 100.0 / hist_answered, 1) if hist_answered else 0.0

    wrong_active = conn.execute("SELECT COUNT(*) FROM wrong_questions WHERE status != 'mastered'").fetchone()[0]
    wrong_mastered = conn.execute("SELECT COUNT(*) FROM wrong_questions WHERE status = 'mastered'").fetchone()[0]
    wrong_due = conn.execute(
        "SELECT COUNT(*) FROM wrong_questions WHERE status != 'mastered' AND next_review_date <= ?",
        (today,),
    ).fetchone()[0]

    formula_total = conn.execute("SELECT COUNT(*) FROM formulas").fetchone()[0]
    formula_mastered = conn.execute("SELECT COUNT(*) FROM formulas WHERE mastery = 'mastered'").fetchone()[0]
    formula_fuzzy = conn.execute("SELECT COUNT(*) FROM formulas WHERE mastery = 'fuzzy'").fetchone()[0]

    today_attempts = conn.execute(
        "SELECT COUNT(*) FROM practice_attempts WHERE date(created_at) = ?",
        (today,),
    ).fetchone()[0]

    # 六模块统计（基于所有含粉笔作答记录的真题/模考）
    mod_rows = conn.execute(
        """
        SELECT q.module,
               COUNT(*) AS total,
               SUM(CASE WHEN q.fenbi_is_correct IS NOT NULL THEN 1 ELSE 0 END) AS answered,
               SUM(CASE WHEN q.fenbi_is_correct = 1 THEN 1 ELSE 0 END) AS ok,
               SUM(CASE WHEN q.fenbi_is_correct = 0 THEN 1 ELSE 0 END) AS wrong
        FROM questions q
        GROUP BY q.module
        """
    ).fetchall()
    mod_map = {r["module"]: r for r in mod_rows}

    # 最近一套试卷（2026浙江B优先，否则最新 exam）
    latest_paper = conn.execute(
        """
        SELECT * FROM papers WHERE source_type='exam'
        ORDER BY CASE WHEN title LIKE '%2026年浙江省%' THEN 0 ELSE 1 END, exam_year DESC, id DESC
        LIMIT 1
        """
    ).fetchone()
    latest_mod_map: dict[str, tuple[int, int]] = {}
    if latest_paper:
        lrows = conn.execute(
            """
            SELECT module,
                   SUM(CASE WHEN fenbi_is_correct IS NOT NULL THEN 1 ELSE 0 END) AS ans,
                   SUM(CASE WHEN fenbi_is_correct = 1 THEN 1 ELSE 0 END) AS ok
            FROM questions WHERE paper_id = ? GROUP BY module
            """,
            (latest_paper["id"],),
        ).fetchall()
        latest_mod_map = {r["module"]: (int(r["ans"] or 0), int(r["ok"] or 0)) for r in lrows}

    module_stats = []
    for m in MODULES:
        r = mod_map.get(m)
        ans = int(r["answered"] or 0) if r else 0
        ok = int(r["ok"] or 0) if r else 0
        wrong = int(r["wrong"] or 0) if r else 0
        total = int(r["total"] or 0) if r else 0
        acc = round(ok * 100.0 / ans, 1) if ans else 0.0
        l_ans, l_ok = latest_mod_map.get(m, (0, 0))
        l_acc = round(l_ok * 100.0 / l_ans, 1) if l_ans else None
        module_stats.append(
            {
                "module": m,
                "total_questions": total,
                "answered": ans,
                "correct": ok,
                "wrong": wrong,
                "accuracy": acc,
                "latest_accuracy": l_acc,
                "target": MODULE_TARGETS.get(m, 75.0),
                "gap": round(acc - MODULE_TARGETS.get(m, 75.0), 1) if ans else 0.0,
            }
        )

    tag_rows = conn.execute(
        """
        SELECT error_tag, COUNT(*) AS cnt
        FROM wrong_questions
        WHERE status != 'mastered'
        GROUP BY error_tag
        ORDER BY cnt DESC
        """
    ).fetchall()
    error_tag_stats = [{"tag": r["error_tag"], "count": int(r["cnt"])} for r in tag_rows]

    papers_summary = [
        dict(r)
        for r in conn.execute(
            "SELECT id, title, short_title, source_type, exam_year, question_count, answered_count, correct_count, has_answer_key FROM papers ORDER BY source_type ASC, exam_year DESC, id DESC"
        ).fetchall()
    ]

    # 生成今日傻瓜式行动清单
    weakest = sorted(
        [m for m in module_stats if m["answered"] > 0],
        key=lambda x: x["gap"],
    )
    focus_mod = weakest[0]["module"] if weakest else "资料分析"

    return {
        "today": today,
        "overview": {
            "total_questions": total_q,
            "exam_questions": exam_q,
            "collection_questions": collection_q,
            "paper_count": paper_count,
            "exam_paper_count": exam_paper_count,
            "history_answered": hist_answered,
            "history_accuracy": hist_accuracy,
            "wrong_active": wrong_active,
            "wrong_mastered": wrong_mastered,
            "wrong_due": wrong_due,
            "formula_total": formula_total,
            "formula_mastered": formula_mastered,
            "formula_fuzzy": formula_fuzzy,
            "today_attempts": today_attempts,
            "focus_module": focus_mod,
            "latest_paper_title": latest_paper["short_title"] if latest_paper else "",
        },
        "module_stats": module_stats,
        "error_tag_stats": error_tag_stats,
        "papers": papers_summary,
    }


def row_to_question(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    try:
        d["options"] = json.loads(d.pop("options_json") or "{}")
    except Exception:
        d["options"] = {}
    return d
