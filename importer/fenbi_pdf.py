"""粉笔导出 PDF 智能解析器（PyMuPDF 坐标级解析 + 图表/公式切片兜底）。

支持两种粉笔 PDF：
1. 真题 / 模考卷：内含「一. 模块名」「正确答案：X」「你的答案：Y」，自动导入错题集。
2. 收藏下载题集：纯题目合集，无答案，自动按关键词归类模块，并保留原页图片切片。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pymupdf

from backend.db import (
    auto_guess_error_tag,
    auto_guess_formula_slug,
    connect_db,
    now_iso,
    upsert_wrong_question,
)

ROOT = Path(__file__).resolve().parent.parent
IMG_DIR = ROOT / "data" / "question_images"

SECTION_RE = re.compile(
    r"^[一二三四五六七八九十]+[、.．]\s*(政治理论|常识判断|言语理解与表达|言语理解|数量关系|判断推理|资料分析)"
)
QNUM_RE = re.compile(r"^(\d{1,3})\.$")
CORRECT_RE = re.compile(r"正确答案\s*[:：]\s*([A-D])")
USER_ANS_RE = re.compile(r"你的答案\s*[:：]\s*([A-D]|未作答|空)?")
OPT_START_RE = re.compile(r"^([A-D])[.．、]\s*(.*)$")


def normalize_module(name: str) -> str:
    if "政治" in name:
        return "政治理论"
    if "常识" in name:
        return "常识判断"
    if "言语" in name:
        return "言语理解与表达"
    if "数量" in name:
        return "数量关系"
    if "判断" in name:
        return "判断推理"
    if "资料" in name:
        return "资料分析"
    return "常识判断"


def guess_module_by_text(stem: str, options_text: str, paper_title: str = "") -> str:
    text = f"{stem} {options_text}"
    # 收藏 226 题主要是政治理论+常识，256 是言语，267 是数量，299 是言语/判断混合
    if any(k in text for k in ["习近平", "二十届", "党中央", "中国式现代化", "新质生产力", "中国特色社会主义", "马克思主义", "全会", "习近平总书记", "党章", "共产党"]):
        return "政治理论"
    if any(k in text for k in ["填入画横线", "依次填入", "横线处", "语序正确", "重排", "这段文字", "这段话", "主要说明", "意在强调", "最适合做标题", "作者认为"]):
        return "言语理解与表达"
    if any(k in text for k in ["比重", "同比", "环比", "百分点", "增长率", "增速", "年均增长", "资料", "2020年", "2021年", "2022年", "2023年", "2024年"]) and (
        "%" in text or "亿元" in text or "万人" in text or "万吨" in text
    ):
        if any(k in text for k in ["占比", "比重", "同比", "环比", "百分点", "基期", "增量"]):
            return "资料分析"
    if any(k in text for k in ["以下哪项如果为真", "最能支持", "最能削弱", "最能质疑", "最能解释", "前提", "假设", "推出", "定义", "不属于上述", "不符合上述", "逻辑关系", "问号处", "平面图", "折纸", "图形"]):
        return "判断推理"
    if re.search(r"(\d+\s*(元|米|千米|小时|分钟|天|人|件|个|辆|倍|%|克|升))", text) and any(
        k in text for k in ["多少", "概率", "至少", "最多", "最少", "至多", "相遇", "盈利", "亏损", "平均", "时速", "范围", "速度", "浓度", "利润"]
    ):
        return "数量关系"
    if any(k in text for k in ["法", "条例", "民法典", "宪法", "刑法", "行政处罚", "行政许可", "行政强制", "诗词", "朝代", "历史", "物理", "化学", "生物", "地理"]):
        return "常识判断"
    if "267题" in paper_title:
        return "数量关系"
    if "256题" in paper_title:
        return "言语理解与表达"
    if "226题" in paper_title:
        return "政治理论"
    return "判断推理"


def make_short_title(title: str) -> str:
    t = title.replace("（网友回忆版）", "").replace("网友回忆版", "")
    t = t.replace("公务员录用考试《行测》题", "省考行测")
    t = t.replace("国家省考行测", "国考行测")
    t = t.replace("行政执法卷", "执法").replace("行政执法类", "执法")
    t = t.replace("第四十一季行测模考大赛", "第41季模考")
    t = t.replace("行测-浙江省考（C类）收藏下载", "浙江C收藏")
    t = t.replace("（B类）", "B").replace("（C类）", "C").replace("（执法）", "执法")
    return t.strip()


def infer_paper_meta(pdf_path: Path) -> dict[str, Any]:
    stem = pdf_path.stem
    yr_m = re.search(r"(20\d{2})", stem)
    year = int(yr_m.group(1)) if yr_m else 2026
    region = "国考" if "国考" in stem or "国家" in stem else "浙江"
    cat = "B类" if "B类" in stem else ("C类" if "C类" in stem else ("执法" if "执法" in stem else ""))
    source_type = "collection" if "收藏" in stem else "exam"
    return {
        "title": stem,
        "short_title": make_short_title(stem),
        "source_type": source_type,
        "exam_year": year,
        "region": region,
        "category": cat,
    }


def extract_lines_by_page(doc: pymupdf.Document, paper_title: str) -> list[dict[str, Any]]:
    """逐页提取过滤页眉页脚后的文本行，保留精确坐标。"""
    records: list[dict[str, Any]] = []
    short_key = paper_title[:12]
    for pno in range(1, len(doc)):  # 跳过封面页 0
        page = doc[pno]
        h = page.rect.height
        raw = page.get_text("dict")
        page_lines: list[dict[str, Any]] = []
        for blk in raw.get("blocks", []):
            if blk.get("type") != 0:
                continue
            for ln in blk.get("lines", []):
                x0, y0, x1, y1 = ln["bbox"]
                if y0 < 52 or y0 > h - 48:
                    continue
                txt = "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()
                if not txt:
                    continue
                if "本试卷由粉笔用户" in txt or re.match(r"^第\s*\d+\s*页\s*，\s*共\s*\d+\s*页$", txt):
                    continue
                if txt == paper_title or (len(txt) < len(paper_title) + 4 and y0 < 78 and short_key in txt):
                    continue
                page_lines.append(
                    {
                        "page": pno + 1,
                        "page_idx": pno,
                        "x0": float(x0),
                        "y0": float(y0),
                        "x1": float(x1),
                        "y1": float(y1),
                        "text": txt,
                    }
                )
        # 按 y0 排序，同一水平行（Δy<=4）按 x0 排序
        page_lines.sort(key=lambda r: (round(r["y0"] / 4), r["x0"]))
        records.extend(page_lines)
    return records


def find_watermark_digests(doc: pymupdf.Document) -> set[bytes]:
    """识别在超过 35% 页面重复出现的粉笔水印/Logo 图片，避免误判为题目配图。"""
    from collections import Counter

    if len(doc) < 4:
        return set()
    seen_pages: Counter[bytes] = Counter()
    for pno in range(1, len(doc)):
        digests = set()
        try:
            for info in doc[pno].get_image_info(hashes=True):
                d = info.get("digest")
                if d:
                    digests.add(d)
        except Exception:
            continue
        for d in digests:
            seen_pages[d] += 1
    threshold = max(3, int((len(doc) - 1) * 0.35))
    return {d for d, cnt in seen_pages.items() if cnt >= threshold}


def page_has_content_image(
    page: pymupdf.Page, y_top: float, y_bot: float, ignore_digests: set[bytes] | None = None
) -> bool:
    """判断页面垂直区间 [y_top, y_bot] 内是否有实质性图片（排除粉笔页脚水印图）。"""
    ignore = ignore_digests or set()
    try:
        for info in page.get_image_info(hashes=True):
            if info.get("digest") in ignore:
                continue
            bbox = info.get("bbox")
            if not bbox:
                continue
            ix0, iy0, ix1, iy1 = bbox
            w, h = ix1 - ix0, iy1 - iy0
            if w < 18 or h < 12:
                continue
            if iy1 < 55 or iy0 > page.rect.height - 50:
                continue
            if iy1 >= y_top - 4 and iy0 <= y_bot + 4:
                return True
    except Exception:
        return False
    return False


def crop_region(doc: pymupdf.Document, page_idx: int, y_top: float, y_bot: float, out_path: Path) -> bool:
    try:
        page = doc[page_idx]
        pad_top = max(48, y_top - 8)
        pad_bot = min(page.rect.height - 44, y_bot + 10)
        if pad_bot - pad_top < 24:
            return False
        rect = pymupdf.Rect(28, pad_top, page.rect.width - 28, pad_bot)
        pix = page.get_pixmap(clip=rect, dpi=150, alpha=False)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        pix.save(str(out_path))
        return True
    except Exception:
        return False


def parse_options_and_stem(lines: list[str]) -> tuple[str, dict[str, str]]:
    stem_lines: list[str] = []
    options: dict[str, str] = {}
    cur_opt: str | None = None

    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        # 同行多选项，例如 "A. 1  B. 2  C. 3  D. 4" 或 "A. xxx    B. xxx"
        inline_matches = list(re.finditer(r"(?:^|\s{2,}|\t)([A-D])[.．]\s*", line))
        if len(inline_matches) >= 2:
            for idx, m in enumerate(inline_matches):
                key = m.group(1)
                start = m.end()
                end = inline_matches[idx + 1].start() if idx + 1 < len(inline_matches) else len(line)
                options[key] = line[start:end].strip()
                cur_opt = key
            continue
        m = OPT_START_RE.match(line)
        if m:
            cur_opt = m.group(1)
            options[cur_opt] = m.group(2).strip()
            continue
        if cur_opt is not None:
            # 防止把孤立的数字/标点错拼到无关选项，正常换行直接追加
            options[cur_opt] = (options[cur_opt] + " " + line).strip()
        else:
            stem_lines.append(line)

    stem = "\n".join(stem_lines).strip()
    stem = re.sub(
        r"^(本部分包括[^。]+。?\s*)?(请根据题目要求，?在四个选项中\s*选出一个最恰当的答案[。.]?\s*)",
        "",
        stem,
    ).strip()
    stem = re.sub(r"^每道题给出[^。]+。\s*", "", stem).strip()
    return stem, options


def parse_fenbi_pdf(pdf_path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """解析单个粉笔 PDF 为 (paper_meta, questions)。"""
    meta = infer_paper_meta(pdf_path)
    doc = pymupdf.open(str(pdf_path))
    watermark_digests = find_watermark_digests(doc)
    lines = extract_lines_by_page(doc, meta["title"])

    # 将行按题号切分
    # 粉笔排版特点：题号 "1." 在题干第一行右侧或左侧（同一 y0 附近），甚至可能出现在题目第一段之后。
    # 通过检测 x0 < 72 且文本严格匹配 "^\d+\.$" 作为锚点；对于有“正确答案/你的答案”的卷子，
    # 每道题的答案块紧跟在上一题选项之后、下一题题干之前！
    has_answer_markers = any(CORRECT_RE.search(ln["text"]) for ln in lines[:120])

    # 为每道题收集行、答案与页码区间
    current_module = "未分类"
    questions: list[dict[str, Any]] = []
    pending_lines: list[dict[str, Any]] = []
    current_q: dict[str, Any] | None = None

    def flush_question(q: dict[str, Any]) -> None:
        raw_texts = [x["text"] for x in q["lines"]]
        stem, options = parse_options_and_stem(raw_texts)
        opts_text = " ".join(options.values())
        mod = q["module"]
        if mod == "未分类":
            mod = guess_module_by_text(stem, opts_text, meta["title"])

        # 检测是否有图片或公式缺失（如选项为空 "A.  B.  C.  D."）
        empty_opts = len(options) >= 2 and sum(1 for v in options.values() if not v.strip()) >= 2
        has_img = False
        if q["lines"]:
            p_start = q["lines"][0]["page_idx"]
            y_start = q["lines"][0]["y0"]
            p_end = q["lines"][-1]["page_idx"]
            y_end = q["lines"][-1]["y1"]
            if p_start == p_end:
                has_img = page_has_content_image(doc[p_start], y_start - 10, y_end + 10, watermark_digests)
            else:
                has_img = page_has_content_image(
                    doc[p_start], y_start - 10, doc[p_start].rect.height - 45, watermark_digests
                ) or page_has_content_image(doc[p_end], 52, y_end + 10, watermark_digests)

        # 如果是图形题/数学公式题，确保标记 has_visual=True
        if not stem:
            stem = "（此题含图形或公式，请点击查看原题切片图）"
        q["stem"] = stem
        q["options"] = options
        q["module"] = mod
        q["has_visual"] = 1 if (has_img or empty_opts or "如图所示" in stem or "左图" in stem or "右图" in stem or "?" in stem and mod == "判断推理" and empty_opts) else 0
        q["page_num"] = q["lines"][0]["page"] if q["lines"] else q.get("anchor_page", 2)
        q["crop_span"] = (
            q["lines"][0]["page_idx"],
            q["lines"][0]["y0"],
            q["lines"][-1]["y1"] if q["lines"][-1]["page_idx"] == q["lines"][0]["page_idx"] else doc[q["lines"][0]["page_idx"]].rect.height - 45,
        ) if q["lines"] else None
        questions.append(q)

    # 先按「真题/模考（有答案锚点）」和「收藏集（无答案锚点）」分别干净切分
    if has_answer_markers:
        # 粉笔真题卷结构：题干行 -> 题号(x0<72) -> 选项 -> 正确答案 -> 你的答案 -> 下一题题干行
        # 所以我们收集块，每当遇到「正确答案：X」即完成一道题的选项收集！
        # 更精确：跟踪上一次 `正确答案`/`你的答案` 结束位置，之后的都是新题内容！
        q_num_seen: int | None = None
        buf: list[dict[str, Any]] = []
        last_correct = ""
        last_user = ""
        awaiting_user = False

        for ln in lines:
            t = ln["text"]
            sec_m = SECTION_RE.match(t)
            if sec_m:
                current_module = normalize_module(sec_m.group(1))
                continue

            if awaiting_user and USER_ANS_RE.search(t):
                um = USER_ANS_RE.search(t)
                val = (um.group(1) or "").strip() if um else ""
                last_user = val if val in ("A", "B", "C", "D") else ""
                awaiting_user = False
                q_num = q_num_seen if q_num_seen is not None else (len(questions) + 1)
                flush_question(
                    {
                        "q_num": q_num,
                        "module": current_module,
                        "lines": buf,
                        "correct_answer": last_correct,
                        "fenbi_user_answer": last_user,
                        "anchor_page": ln["page"],
                    }
                )
                buf = []
                q_num_seen = None
                last_correct = ""
                last_user = ""
                continue

            cm = CORRECT_RE.search(t)
            if cm:
                last_correct = cm.group(1)
                awaiting_user = True
                continue

            # 题号单独一行，如 "1." 在左边
            qm = QNUM_RE.match(t)
            if qm and ln["x0"] < 80:
                q_num_seen = int(qm.group(1))
                continue

            # 如果上一题还在等 你的答案 但已经开始下一题（极端异常），先结算上一题
            if awaiting_user:
                q_num = q_num_seen if q_num_seen is not None else (len(questions) + 1)
                flush_question(
                    {
                        "q_num": q_num,
                        "module": current_module,
                        "lines": buf,
                        "correct_answer": last_correct,
                        "fenbi_user_answer": "",
                        "anchor_page": ln["page"],
                    }
                )
                buf = []
                q_num_seen = None
                last_correct = ""
                awaiting_user = False

            buf.append(ln)
    else:
        # 收藏题集：没有答案锚点，题号 "N." 位于题干与 A. 选项之间！
        # 所以在遇到 "N." 时：前面还没配给上一题且不属于上一题选项的行，才是本题题干！
        # 简单而精准的状态机：选项结束后（已出现 D. 之后且遇到非选项行）的行归入下一题 buf。
        buf_stem: list[dict[str, Any]] = []
        active_q: dict[str, Any] | None = None
        seen_d = False
        seen_qnum_for_active = False

        for ln in lines:
            t = ln["text"]
            sec_m = SECTION_RE.match(t)
            if sec_m:
                current_module = normalize_module(sec_m.group(1))
                continue

            qm = QNUM_RE.match(t)
            if qm and ln["x0"] < 80:
                q_num = int(qm.group(1))
                # 如果当前有未结束的上一题，先结算
                if active_q is not None:
                    flush_question(active_q)
                active_q = {
                    "q_num": q_num,
                    "module": current_module,
                    "lines": buf_stem,
                    "correct_answer": "",
                    "fenbi_user_answer": "",
                    "anchor_page": ln["page"],
                }
                buf_stem = []
                seen_d = False
                seen_qnum_for_active = True
                continue

            opt_m = OPT_START_RE.match(t)
            if active_q is not None:
                if opt_m:
                    active_q["lines"].append(ln)
                    if opt_m.group(1) == "D":
                        seen_d = True
                    continue
                if re.search(r"(?:^|\s{2,})D[.．]", t):
                    active_q["lines"].append(ln)
                    seen_d = True
                    continue
                if seen_d:
                    # 选项 D 已经出现，检查这一行是否像 D 的换行续行（短且靠右/无句号结尾）还是下一题的题干！
                    # 保守策略：放到 buf_stem，避免吞掉下一题开头
                    buf_stem.append(ln)
                else:
                    active_q["lines"].append(ln)
            else:
                buf_stem.append(ln)

        if active_q is not None:
            flush_question(active_q)

    meta["has_answer_key"] = 1 if has_answer_markers else 0
    # 整理出需要切图的原始坐标信息，保存供导入时生成 PNG
    return meta, questions, doc


def import_pdf_to_db(pdf_path: Path, render_visuals: bool = True) -> dict[str, Any]:
    """将粉笔 PDF 完整导入 SQLite（幂等可重跑）。"""
    meta, questions, doc = parse_fenbi_pdf(pdf_path)
    conn = connect_db()
    now = now_iso()

    answered = sum(1 for q in questions if q["fenbi_user_answer"] and q["correct_answer"])
    correct = sum(1 for q in questions if q["fenbi_user_answer"] and q["correct_answer"] and q["fenbi_user_answer"] == q["correct_answer"])

    row = conn.execute("SELECT id FROM papers WHERE title = ?", (meta["title"],)).fetchone()
    if row:
        paper_id = int(row["id"])
        conn.execute(
            """
            UPDATE papers SET short_title=?, source_type=?, file_path=?, exam_year=?,
                region=?, category=?, question_count=?, answered_count=?, correct_count=?,
                has_answer_key=?, imported_at=?
            WHERE id=?
            """,
            (
                meta["short_title"],
                meta["source_type"],
                str(pdf_path),
                meta["exam_year"],
                meta["region"],
                meta["category"],
                len(questions),
                answered,
                correct,
                meta["has_answer_key"],
                now,
                paper_id,
            ),
        )
    else:
        cur = conn.execute(
            """
            INSERT INTO papers
                (title, short_title, source_type, file_path, exam_year, region, category,
                 question_count, answered_count, correct_count, has_answer_key, imported_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                meta["title"],
                meta["short_title"],
                meta["source_type"],
                str(pdf_path),
                meta["exam_year"],
                meta["region"],
                meta["category"],
                len(questions),
                answered,
                correct,
                meta["has_answer_key"],
                now,
            ),
        )
        paper_id = int(cur.lastrowid)

    wrong_added = 0
    visual_saved = 0
    IMG_DIR.mkdir(parents=True, exist_ok=True)

    for q in questions:
        c_ans = q["correct_answer"]
        u_ans = q["fenbi_user_answer"]
        is_ok: int | None = None
        if c_ans and u_ans:
            is_ok = 1 if c_ans == u_ans else 0

        img_rel = ""
        if render_visuals and q["has_visual"] and q.get("crop_span"):
            p_idx, y_top, y_bot = q["crop_span"]
            img_name = f"p{paper_id}_q{q['q_num']}.png"
            img_path = IMG_DIR / img_name
            if crop_region(doc, p_idx, y_top, y_bot, img_path):
                img_rel = f"/images/{img_name}"
                visual_saved += 1

        # 幂等写入/更新题目（保留用户收藏标记）
        existing = conn.execute(
            "SELECT id, is_starred FROM questions WHERE paper_id = ? AND q_num = ?",
            (paper_id, q["q_num"]),
        ).fetchone()
        if existing:
            q_id = int(existing["id"])
            conn.execute(
                """
                UPDATE questions SET module=?, stem=?, options_json=?, correct_answer=?,
                    fenbi_user_answer=?, fenbi_is_correct=?, page_num=?, image_path=?,
                    has_visual=?
                WHERE id=?
                """,
                (
                    q["module"],
                    q["stem"],
                    json.dumps(q["options"], ensure_ascii=False),
                    c_ans,
                    u_ans,
                    is_ok,
                    q["page_num"],
                    img_rel or "",
                    q["has_visual"],
                    q_id,
                ),
            )
        else:
            is_star = 1 if meta["source_type"] == "collection" else 0
            cur = conn.execute(
                """
                INSERT INTO questions
                    (paper_id, q_num, module, stem, options_json, correct_answer,
                     fenbi_user_answer, fenbi_is_correct, page_num, image_path,
                     has_visual, is_starred, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    paper_id,
                    q["q_num"],
                    q["module"],
                    q["stem"],
                    json.dumps(q["options"], ensure_ascii=False),
                    c_ans,
                    u_ans,
                    is_ok,
                    q["page_num"],
                    img_rel,
                    q["has_visual"],
                    is_star,
                    now,
                ),
            )
            q_id = int(cur.lastrowid)

        # 自动导入真实错题（仅当不存在时写入，避免覆盖用户已复习的 SM-2 进度）
        if is_ok == 0:
            exists_w = conn.execute(
                "SELECT id FROM wrong_questions WHERE question_id = ?", (q_id,)
            ).fetchone()
            if not exists_w:
                tag = auto_guess_error_tag(q["module"], meta["title"], q["q_num"], q["stem"])
                slug = auto_guess_formula_slug(q["module"], q["stem"])
                upsert_wrong_question(
                    conn, q_id, user_answer=u_ans, error_tag=tag, formula_slug=slug, due_today=True
                )
                wrong_added += 1

    conn.commit()
    conn.close()
    doc.close()
    return {
        "paper_id": paper_id,
        "title": meta["title"],
        "short_title": meta["short_title"],
        "source_type": meta["source_type"],
        "questions": len(questions),
        "answered": answered,
        "correct": correct,
        "wrong_added": wrong_added,
        "visual_saved": visual_saved,
    }
