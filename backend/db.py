"""SQLite 数据库层：粉笔导入题库、知识点与公式卡、两级错题归档、复盘报告与 ROI 分析。"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "kaogong.db"

# 行测六大模块（用于统计/复盘）
XINGCE_MODULES = [
    "政治理论",
    "常识判断",
    "言语理解与表达",
    "数量关系",
    "判断推理",
    "资料分析",
]

# 知识点库全部模块（含申论框架）
MODULES = [*XINGCE_MODULES, "申论"]

# 浙江省考 A 类综合管理参考题量（130题口径估算）与目标线、提分成本权重
MODULE_TARGETS: dict[str, float] = {
    "政治理论": 70.0,
    "常识判断": 65.0,
    "言语理解与表达": 82.0,
    "数量关系": 55.0,
    "判断推理": 80.0,
    "资料分析": 85.0,
}

# avg_q: 浙江A类每卷约题量; cost_weight: 每提升10%所需精力系数（越小越划算）
MODULE_ROI_META: dict[str, dict[str, float]] = {
    "政治理论": {"avg_q": 20.0, "cost_weight": 0.9},
    "常识判断": {"avg_q": 15.0, "cost_weight": 1.1},
    "言语理解与表达": {"avg_q": 25.0, "cost_weight": 1.4},
    "数量关系": {"avg_q": 15.0, "cost_weight": 2.4},
    "判断推理": {"avg_q": 35.0, "cost_weight": 1.2},
    "资料分析": {"avg_q": 20.0, "cost_weight": 1.0},
}

# 两级错因体系：一级 -> 二级细项
ERROR_TREE: dict[str, list[str]] = {
    "知识": ["公式盲区", "时政/法律缺口", "概念混淆"],
    "方法": ["没找对题型", "排他验证缺失", "未列式/未画图"],
    "执行": ["口径/审题失误", "计算粗心", "单位/时间看错"],
    "策略": ["超时蒙题", "未及时止损", "陷阱选项诱导"],
    "待归因": ["待归因"],
}

ERROR_TAGS: list[str] = [tag for tags in ERROR_TREE.values() for tag in tags]

TAG_TO_CATEGORY: dict[str, str] = {
    tag: cat for cat, tags in ERROR_TREE.items() for tag in tags
}
# 兼容旧标签映射
LEGACY_TAG_MAP: dict[str, tuple[str, str]] = {
    "概念/公式盲区": ("知识", "公式盲区"),
    "时政/法律记忆缺口": ("知识", "时政/法律缺口"),
    "排他验证缺失": ("方法", "排他验证缺失"),
    "口径/审题失误": ("执行", "口径/审题失误"),
    "计算粗心": ("执行", "计算粗心"),
    "时间不够/蒙题": ("策略", "超时蒙题"),
    "陷阱选项诱导": ("策略", "陷阱选项诱导"),
    "待归因": ("待归因", "待归因"),
}

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA busy_timeout=5000;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS papers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL UNIQUE,
    short_title TEXT NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'exam',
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
    fenbi_is_correct INTEGER,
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
    priority INTEGER DEFAULT 3,
    mastery TEXT NOT NULL DEFAULT 'unseen',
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
    error_category TEXT NOT NULL DEFAULT '待归因',
    error_tag TEXT NOT NULL DEFAULT '待归因',
    user_note TEXT DEFAULT '',
    trigger_rule TEXT DEFAULT '',
    formula_slug TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    ease_factor REAL NOT NULL DEFAULT 2.5,
    interval_days INTEGER NOT NULL DEFAULT 1,
    repetitions INTEGER NOT NULL DEFAULT 0,
    streak_ok INTEGER NOT NULL DEFAULT 0,
    next_review_date TEXT NOT NULL,
    last_reviewed_at TEXT
);

CREATE TABLE IF NOT EXISTS practice_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    user_answer TEXT DEFAULT '',
    is_correct INTEGER,
    duration_sec INTEGER DEFAULT 0,
    mode TEXT DEFAULT 'review',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    review_type TEXT NOT NULL,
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

CREATE TABLE IF NOT EXISTS shenlun_submissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    question_title TEXT NOT NULL,
    question_type TEXT NOT NULL DEFAULT '归纳概括',
    max_score REAL NOT NULL DEFAULT 20.0,
    material_excerpt TEXT DEFAULT '',
    ref_points TEXT DEFAULT '',
    user_answer TEXT NOT NULL,
    score REAL DEFAULT 0.0,
    result_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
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


def _migrate_schema(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(wrong_questions)").fetchall()}
    if "error_category" not in cols:
        conn.execute("ALTER TABLE wrong_questions ADD COLUMN error_category TEXT NOT NULL DEFAULT '待归因'")
    if "trigger_rule" not in cols:
        conn.execute("ALTER TABLE wrong_questions ADD COLUMN trigger_rule TEXT DEFAULT ''")
    if "streak_ok" not in cols:
        conn.execute("ALTER TABLE wrong_questions ADD COLUMN streak_ok INTEGER NOT NULL DEFAULT 0")
    if "fsrs_stability" not in cols:
        conn.execute("ALTER TABLE wrong_questions ADD COLUMN fsrs_stability REAL NOT NULL DEFAULT 0.0")
    if "fsrs_difficulty" not in cols:
        conn.execute("ALTER TABLE wrong_questions ADD COLUMN fsrs_difficulty REAL NOT NULL DEFAULT 5.0")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_wrong_cat ON wrong_questions(error_category, error_tag)")

    # 兼容迁移旧标签到两级错因（保留用户已改过的备注与笔记）
    for old_tag, (cat, new_tag) in LEGACY_TAG_MAP.items():
        if old_tag != new_tag:
            conn.execute(
                "UPDATE wrong_questions SET error_category=?, error_tag=? WHERE error_tag=?",
                (cat, new_tag, old_tag),
            )
        else:
            conn.execute(
                "UPDATE wrong_questions SET error_category=? WHERE error_tag=? AND (error_category='' OR error_category='待归因')",
                (cat, new_tag),
            )
    conn.commit()


def connect_db(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_SQL)
    _migrate_schema(conn)
    return conn


def sm2_next(
    ease_factor: float,
    interval_days: int,
    repetitions: int,
    quality: int,
    duration_sec: int = 0,
    streak_ok: int = 0,
) -> tuple[float, int, int, str, str, int]:
    """改良 SM-2：结合用时惩罚与客观掌握门槛。
    quality: 1=又错了, 3=勉强, 4=想起来了, 5=秒杀。
    答对但用时 >90s 降级为「勉强」(不拉长间隔)；
    客观「已掌握」门槛：连续记住 ≥2 次且间隔 ≥7 天且 quality ≥4。
    """
    q = max(0, min(5, int(quality)))
    if q >= 4 and duration_sec > 90:
        q = 3  # 超时做对算勉强

    if q < 3:
        new_reps = 0
        new_streak = 0
        new_interval = 1
        new_status = "active"
    elif q == 3:
        new_reps = max(1, repetitions)
        new_streak = streak_ok
        new_interval = max(1, min(interval_days, 2))
        new_status = "reviewing"
    else:
        new_reps = repetitions + 1
        new_streak = streak_ok + 1
        if new_reps == 1:
            new_interval = 2 if q == 5 else 1
        elif new_reps == 2:
            new_interval = 7 if q == 5 else 4
        elif new_reps == 3:
            new_interval = 14 if q == 5 else 8
        else:
            new_interval = max(7, round(interval_days * ease_factor * (1.15 if q == 5 else 1.0)))
        new_interval = min(new_interval, 90)
        new_status = "mastered" if (new_streak >= 2 and new_interval >= 7 and q >= 4) else "reviewing"

    new_ef = max(1.3, round(ease_factor + (0.1 - (5 - q) * (0.08 + (5 - q) * 0.02)), 2))
    next_date = (dt.date.today() + dt.timedelta(days=new_interval)).isoformat()
    return new_ef, new_interval, new_reps, next_date, new_status, new_streak


FSRS5_W = (
    0.40255, 1.18385, 3.173, 15.69105,
    7.1949, 0.5345, 1.4604, 0.0046,
    1.54575, 0.1192, 1.01925, 1.9395,
    0.11, 0.29605, 2.2698, 0.2315,
    2.9898, 0.51655, 0.6621,
)


def fsrs_next(
    stability: float,
    difficulty: float,
    interval_days: int,
    repetitions: int,
    quality: int,
    duration_sec: int = 0,
    streak_ok: int = 0,
    last_reviewed_at: str | None = None,
) -> tuple[float, float, int, int, str, str, int]:
    """标准 FSRS-5 间隔重复调度（结合公考 >90s 超时降级与客观掌握门槛）。
    quality: 1=又错了(Again), 3=勉强(Hard), 4=想起来了(Good), 5=秒杀(Easy)。
    返回: (stability, difficulty, interval_days, repetitions, next_date, status, streak_ok)
    """
    import math

    q = max(1, min(5, int(quality)))
    if q >= 4 and duration_sec > 90:
        q = 3  # 超时做对算勉强

    grade_map = {1: 1, 2: 1, 3: 2, 4: 3, 5: 4}
    g = grade_map.get(q, 3)

    w = FSRS5_W
    factor = 19.0 / 81.0
    decay = -0.5

    def clamp_d(val: float) -> float:
        return max(1.0, min(10.0, val))

    def init_d(grade: int) -> float:
        return clamp_d(w[4] - math.exp(w[5] * (grade - 1)) + 1.0)

    is_new = (repetitions <= 0) or (stability <= 0.0)
    if is_new:
        new_s = max(0.1, w[g - 1])
        new_d = init_d(g)
        if g == 1:
            new_reps, new_streak, new_interval, new_status = 0, 0, 1, "active"
        elif g == 2:
            new_reps, new_streak, new_interval, new_status = 1, streak_ok, max(1, round(new_s)), "reviewing"
        else:
            new_reps = 1
            new_streak = streak_ok + 1
            new_interval = max(1, min(90, round(new_s)))
            new_status = "mastered" if (new_streak >= 2 and new_interval >= 7 and q >= 4) else "reviewing"
    else:
        elapsed = float(max(1, interval_days))
        if last_reviewed_at:
            try:
                prev_dt = dt.datetime.strptime(last_reviewed_at[:19], "%Y-%m-%d %H:%M:%S")
                elapsed = max(0.1, (dt.datetime.now() - prev_dt).total_seconds() / 86400.0)
            except ValueError:
                pass
        r = math.pow(1.0 + factor * (elapsed / max(0.1, stability)), decay)
        d0 = clamp_d(difficulty or 5.0)
        d_next = clamp_d(w[7] * init_d(4) + (1.0 - w[7]) * (d0 - w[6] * (g - 3) * ((10.0 - d0) / 9.0)))
        new_d = d_next
        if g == 1:
            new_s = min(
                stability,
                max(
                    0.1,
                    w[11] * math.pow(d_next, -w[12]) * (math.pow(stability + 1.0, w[13]) - 1.0) * math.exp(w[14] * (1.0 - r)),
                ),
            )
            new_reps, new_streak, new_interval, new_status = 0, 0, 1, "active"
        else:
            hard_pen = w[15] if g == 2 else 1.0
            easy_bon = w[16] if g == 4 else 1.0
            if elapsed < 1.0:
                new_s = max(0.2, stability * math.exp(w[17] * (g - 3 + w[18])))
            else:
                new_s = max(
                    0.2,
                    stability
                    * (
                        1.0
                        + math.exp(w[8])
                        * (11.0 - d_next)
                        * math.pow(stability, -w[9])
                        * (math.exp(w[10] * (1.0 - r)) - 1.0)
                        * hard_pen
                        * easy_bon
                    ),
                )
            if g == 2:
                new_reps = max(1, repetitions)
                new_streak = streak_ok
                new_interval = max(1, min(30, round(new_s)))
                new_status = "reviewing"
            else:
                new_reps = repetitions + 1
                new_streak = streak_ok + 1
                new_interval = max(2 if g == 4 else 1, min(90, round(new_s)))
                new_status = "mastered" if (new_streak >= 2 and new_interval >= 7 and q >= 4) else "reviewing"

    next_date = (dt.date.today() + dt.timedelta(days=new_interval)).isoformat()
    return round(new_s, 2), round(new_d, 2), int(new_interval), int(new_reps), next_date, new_status, int(new_streak)


def ingest_external_wrong_question(
    conn: sqlite3.Connection,
    *,
    module: str,
    stem: str,
    options: dict[str, str] | None = None,
    correct_answer: str = "",
    user_answer: str = "",
    explanation: str = "",
    error_category: str = "",
    error_tag: str = "",
    trigger_rule: str = "",
    user_note: str = "",
    formula_slug: str = "",
    source_title: str = "飞书错题快录（粉笔/拍照）",
    image_path: str = "",
) -> dict[str, Any]:
    """将飞书截图 OCR / 语音快录 / 外部错题写入 papers + questions + wrong_questions。"""
    now = now_iso()
    clean_module = module if module in XINGCE_MODULES else "判断推理"
    clean_stem = (stem or "").strip()
    if not clean_stem:
        raise ValueError("题干不能为空")

    paper = conn.execute("SELECT id FROM papers WHERE title = ?", (source_title,)).fetchone()
    if paper:
        paper_id = int(paper["id"])
    else:
        cur = conn.execute(
            """
            INSERT INTO papers (title, short_title, source_type, region, category, imported_at)
            VALUES (?, '飞书快录', 'feishu_ocr', '浙江', 'A类', ?)
            """,
            (source_title, now),
        )
        paper_id = int(cur.lastrowid)

    max_q = conn.execute("SELECT COALESCE(MAX(q_num), 0) FROM questions WHERE paper_id = ?", (paper_id,)).fetchone()[0]
    next_q_num = int(max_q) + 1
    opts_json = json.dumps(options or {}, ensure_ascii=False)
    cur_q = conn.execute(
        """
        INSERT INTO questions
            (paper_id, q_num, module, stem, options_json, correct_answer,
             fenbi_user_answer, fenbi_is_correct, explanation, image_path, has_visual, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
        """,
        (
            paper_id,
            next_q_num,
            clean_module,
            clean_stem,
            opts_json,
            (correct_answer or "").strip().upper(),
            (user_answer or "").strip().upper(),
            (explanation or "").strip(),
            image_path,
            1 if image_path else 0,
            now,
        ),
    )
    qid = int(cur_q.lastrowid)
    conn.execute("UPDATE papers SET question_count = question_count + 1, answered_count = answered_count + 1 WHERE id = ?", (paper_id,))

    guessed_slug = formula_slug.strip() if formula_slug else auto_guess_formula_slug(clean_module, clean_stem)
    tag = (error_tag or "").strip() or "待归因"
    cat = (error_category or "").strip() or resolve_error_category(tag)
    wid = upsert_wrong_question(
        conn,
        qid,
        user_answer=(user_answer or "").strip().upper(),
        error_tag=tag,
        formula_slug=guessed_slug,
        due_today=True,
    )
    conn.execute(
        "UPDATE wrong_questions SET error_category=?, trigger_rule=?, user_note=? WHERE id=?",
        (cat, (trigger_rule or "").strip(), (user_note or "").strip(), wid),
    )
    conn.commit()
    return {
        "paper_id": paper_id,
        "question_id": qid,
        "wrong_id": wid,
        "q_num": next_q_num,
        "module": clean_module,
        "formula_slug": guessed_slug,
        "error_category": cat,
        "error_tag": tag,
    }


def resolve_error_category(tag: str) -> str:
    if tag in TAG_TO_CATEGORY:
        return TAG_TO_CATEGORY[tag]
    if tag in LEGACY_TAG_MAP:
        return LEGACY_TAG_MAP[tag][0]
    return "待归因"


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
    tag = error_tag or "待归因"
    if tag in LEGACY_TAG_MAP:
        cat, tag = LEGACY_TAG_MAP[tag]
    else:
        cat = resolve_error_category(tag)

    row = conn.execute(
        "SELECT id, wrong_count, error_tag, error_category, formula_slug FROM wrong_questions WHERE question_id = ?",
        (question_id,),
    ).fetchone()
    if row:
        new_tag = tag if error_tag else row["error_tag"]
        new_cat = cat if error_tag else row["error_category"]
        new_slug = formula_slug if formula_slug else row["formula_slug"]
        conn.execute(
            """
            UPDATE wrong_questions
            SET last_wrong_at = ?, wrong_count = wrong_count + 1,
                last_user_answer = ?, error_category = ?, error_tag = ?,
                formula_slug = ?, status = 'active', repetitions = 0,
                streak_ok = 0, interval_days = 1, next_review_date = ?
            WHERE id = ?
            """,
            (now, user_answer, new_cat, new_tag, new_slug, due, row["id"]),
        )
        return int(row["id"])

    cur = conn.execute(
        """
        INSERT INTO wrong_questions
            (question_id, first_wrong_at, last_wrong_at, wrong_count,
             last_user_answer, error_category, error_tag, formula_slug, status,
             ease_factor, interval_days, repetitions, streak_ok, next_review_date)
        VALUES (?, ?, ?, 1, ?, ?, ?, ?, 'active', 2.5, 1, 0, 0, ?)
        """,
        (question_id, now, now, user_answer, cat, tag, formula_slug or "", due),
    )
    return int(cur.lastrowid)


def auto_guess_formula_slug(module: str, stem: str, material: str = "") -> str:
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
        if any(k in text for k in ["多次相遇", "第n次"]):
            return "sl-multi-meet"
        if any(k in text for k in ["行程", "速度", "千米", "相遇", "追及", "时速", "出发"]):
            return "sl-distance"
        if any(k in text for k in ["利润", "成本", "售价", "折扣", "亏损", "盈利", "定价"]):
            return "sl-profit"
        if any(k in text for k in ["概率", "至少", "任取", "随机", "胜率"]):
            return "sl-probability"
        if any(k in text for k in ["至少有", "最多有", "最少", "至多", "保证"]):
            return "sl-extreme"
        if any(k in text for k in ["牛吃草", "抽水", "窗口"]):
            return "sl-cow-grass"
        if any(k in text for k in ["都", "只", "既", "参加", "喜欢", "集合"]):
            return "sl-inclusion"
        return "sl-triage-rule"
    if module == "言语理解与表达":
        if "依次填入" in text or "横线" in text:
            return "yy-cloze-verify"
        if any(k in text for k in ["排序", "语序正确"]):
            return "yy-sentence-order"
        if any(k in text for k in ["符合文意", "不符合文意", "下列说法正确", "下列说法错误"]):
            return "yy-detail-traps"
        if any(k in text for k in ["标题", "接下来最可能"]):
            return "yy-title-next"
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
        if any(k in text for k in ["浙江", "八八战略", "千万工程", "共同富裕", "地瓜经济"]):
            return "zz-zj-strategy"
        if any(k in text for k in ["全球", "倡议", "命运共同体", "多极化"]):
            return "zz-four-initiatives"
        return "zz-meetings-timeline"
    if module == "常识判断":
        if any(k in text for k in ["行政复议", "行政诉讼"]):
            return "cs-admin-reconsideration"
        if any(k in text for k in ["民法典", "诉讼时效", "民事行为能力"]):
            return "cs-civil-code"
        if any(k in text for k in ["刑法", "犯罪", "正当防卫", "紧急避险", "刑事责任"]):
            return "cs-criminal-law"
        if "宪法" in text:
            return "cs-constitution"
        return "cs-admin-law"
    return ""


def auto_guess_error_tag(module: str, paper_title: str, q_num: int, stem: str) -> str:
    if "2026年浙江省" in paper_title and module == "数量关系":
        return "超时蒙题"
    if module in ("政治理论", "常识判断"):
        return "时政/法律缺口"
    if module == "言语理解与表达" and ("依次填入" in stem or "横线" in stem):
        return "排他验证缺失"
    if module == "资料分析":
        return "口径/审题失误"
    if module == "数量关系":
        return "公式盲区"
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
    wrong_untagged = conn.execute(
        "SELECT COUNT(*) FROM wrong_questions WHERE status != 'mastered' AND (error_tag = '待归因' OR error_category = '待归因')"
    ).fetchone()[0]
    wrong_with_note = conn.execute(
        "SELECT COUNT(*) FROM wrong_questions WHERE trim(coalesce(user_note,'')) != '' OR trim(coalesce(trigger_rule,'')) != ''"
    ).fetchone()[0]

    formula_total = conn.execute("SELECT COUNT(*) FROM formulas").fetchone()[0]
    formula_mastered = conn.execute("SELECT COUNT(*) FROM formulas WHERE mastery = 'mastered'").fetchone()[0]
    formula_fuzzy = conn.execute("SELECT COUNT(*) FROM formulas WHERE mastery = 'fuzzy'").fetchone()[0]
    review_count = conn.execute("SELECT COUNT(*) FROM reviews").fetchone()[0]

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
    for m in XINGCE_MODULES:
        r = mod_map.get(m)
        ans = int(r["answered"] or 0) if r else 0
        ok = int(r["ok"] or 0) if r else 0
        wrong = int(r["wrong"] or 0) if r else 0
        total = int(r["total"] or 0) if r else 0
        acc = round(ok * 100.0 / ans, 1) if ans else 0.0
        target = MODULE_TARGETS.get(m, 75.0)
        gap = round(acc - target, 1) if ans else 0.0
        meta = MODULE_ROI_META.get(m, {"avg_q": 20.0, "cost_weight": 1.2})
        # ROI = 可追回题数 ÷ 成本系数（只算低于目标线的正收益）
        gain_q = round(max(0.0, (target - acc) / 100.0 * meta["avg_q"]), 1) if ans else 0.0
        roi = round(gain_q / meta["cost_weight"], 2) if ans else 0.0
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
                "target": target,
                "gap": gap,
                "avg_q": int(meta["avg_q"]),
                "gain_questions": gain_q,
                "roi_score": roi,
            }
        )

    # 按 ROI 性价比排序（最值得优先复盘的模块排第一）
    roi_ranked = sorted(
        [m for m in module_stats if m["answered"] > 0],
        key=lambda x: x["roi_score"],
        reverse=True,
    )
    focus_mod = roi_ranked[0]["module"] if roi_ranked else "资料分析"

    tag_rows = conn.execute(
        """
        SELECT error_category, error_tag, COUNT(*) AS cnt
        FROM wrong_questions
        WHERE status != 'mastered'
        GROUP BY error_category, error_tag
        ORDER BY cnt DESC
        """
    ).fetchall()
    error_tag_stats = [
        {"category": r["error_category"], "tag": r["error_tag"], "count": int(r["cnt"])}
        for r in tag_rows
    ]

    cat_rows = conn.execute(
        """
        SELECT error_category, COUNT(*) AS cnt
        FROM wrong_questions
        WHERE status != 'mastered'
        GROUP BY error_category
        ORDER BY cnt DESC
        """
    ).fetchall()
    error_cat_stats = [{"category": r["error_category"], "count": int(r["cnt"])} for r in cat_rows]

    papers_summary = [
        dict(r)
        for r in conn.execute(
            "SELECT id, title, short_title, source_type, exam_year, question_count, answered_count, correct_count, has_answer_key FROM papers ORDER BY source_type ASC, exam_year DESC, id DESC"
        ).fetchall()
    ]

    # 多套试卷横向对比趋势
    exam_trends = []
    for p in papers_summary:
        if p["source_type"] != "exam" or not p["answered_count"]:
            continue
        exam_trends.append(
            {
                "id": p["id"],
                "title": p["short_title"],
                "year": p["exam_year"],
                "correct": p["correct_count"],
                "answered": p["answered_count"],
                "accuracy": round(p["correct_count"] * 100.0 / p["answered_count"], 1),
            }
        )
    exam_trends.sort(key=lambda x: (x["year"], x["id"]))

    return {
        "today": today,
        "exam_profile": "浙江省考 A 类（综合管理）",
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
            "wrong_untagged": wrong_untagged,
            "wrong_with_note": wrong_with_note,
            "formula_total": formula_total,
            "formula_mastered": formula_mastered,
            "formula_fuzzy": formula_fuzzy,
            "review_count": review_count,
            "focus_module": focus_mod,
            "latest_paper_title": latest_paper["short_title"] if latest_paper else "",
        },
        "module_stats": module_stats,
        "roi_ranked": roi_ranked[:3],
        "error_cat_stats": error_cat_stats,
        "error_tag_stats": error_tag_stats,
        "error_tree": ERROR_TREE,
        "exam_trends": exam_trends,
        "papers": papers_summary,
    }


def row_to_question(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    try:
        d["options"] = json.loads(d.pop("options_json") or "{}")
    except Exception:
        d["options"] = {}
    return d
