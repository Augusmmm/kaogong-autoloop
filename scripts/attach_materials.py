#!/usr/bin/env python3
"""为所有真题/模考卷的「资料分析」题目自动挂接本组材料整页切片图（含文字/表格/图表）。

粉笔每篇资料分析固定 5 题一组；此脚本为每组找到材料所在页（如跨两页则纵向拼接），
保存至 data/question_images/mat_p{paper_id}_q{start_q}.png 并写入 questions.material。
"""

from __future__ import annotations

import re
import sqlite3
import sys
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.db import connect_db  # noqa: E402

IMG_DIR = ROOT / "data" / "question_images"


def render_page_trimmed(page: pymupdf.Page, y_top: float = 50, y_bot: float | None = None, dpi: int = 125) -> pymupdf.Pixmap:
    end = y_bot if y_bot is not None else page.rect.height - 44
    rect = pymupdf.Rect(24, max(44, y_top), page.rect.width - 24, min(page.rect.height - 38, end))
    return page.get_pixmap(clip=rect, dpi=dpi, alpha=False)


def find_question_page_y(doc: pymupdf.Document, q_num: int, hint_pages: list[int]) -> tuple[int, float]:
    pat = re.compile(rf"^{q_num}\.$")
    for pno in hint_pages:
        if pno < 1 or pno >= len(doc):
            continue
        raw = doc[pno].get_text("dict")
        for blk in raw.get("blocks", []):
            if blk.get("type") != 0:
                continue
            for ln in blk.get("lines", []):
                x0, y0, _, _ = ln["bbox"]
                txt = "".join(sp.get("text", "") for sp in ln.get("spans", [])).strip()
                if pat.match(txt) and x0 < 85:
                    return pno, float(y0)
    return hint_pages[0], 55.0


def build_group_material_image(doc: pymupdf.Document, paper_id: int, g_start: int, q_page_idx: int, q_y: float) -> str:
    """截取第 g_start 题之前的资料分析材料（若题号靠页顶，说明材料在上一页下半部分或整页）。"""
    out_path = IMG_DIR / f"mat_p{paper_id}_q{g_start}.png"
    IMG_DIR.mkdir(parents=True, exist_ok=True)

    # 策略：
    # - 如果 q_start 在当前页靠上 (y < 230)，说明材料主体在上一页（跨页） -> 优先拼「上一页 + 本页题前区域」
    # - 如果 q_start 在当前页中下 (y >= 230)，说明材料在当前页上半部 -> 截取当前页顶部到 q_y 上方
    if q_y < 230 and q_page_idx >= 2:
        prev_page = doc[q_page_idx - 1]
        pix_prev = render_page_trimmed(prev_page, y_top=52, dpi=115)
        if q_y > 100:
            pix_cur = render_page_trimmed(doc[q_page_idx], y_top=52, y_bot=q_y + 10, dpi=115)
            # 简单纵向拼接（用 PyMuPDF 创建新 PDF 页面合成）
            combo = pymupdf.open()
            w = max(pix_prev.width, pix_cur.width)
            h = pix_prev.height + pix_cur.height
            cpage = combo.new_page(width=w, height=h)
            cpage.insert_image(pymupdf.Rect(0, 0, pix_prev.width, pix_prev.height), pixmap=pix_prev)
            cpage.insert_image(pymupdf.Rect(0, pix_prev.height, pix_cur.width, h), pixmap=pix_cur)
            cpage.get_pixmap(alpha=False).save(str(out_path))
            combo.close()
        else:
            pix_prev.save(str(out_path))
    else:
        pix = render_page_trimmed(doc[q_page_idx], y_top=52, y_bot=max(260, q_y + 14), dpi=125)
        pix.save(str(out_path))

    return f"/images/{out_path.name}"


def main() -> int:
    conn = connect_db()
    papers = conn.execute("SELECT id, short_title, file_path FROM papers WHERE source_type='exam'").fetchall()
    updated = 0
    groups_created = 0

    for p in papers:
        fpath = Path(p["file_path"] or "")
        if not fpath.is_file():
            print(f"跳过（PDF不存在）：{p['short_title']}")
            continue
        qs = conn.execute(
            "SELECT id, q_num, page_num FROM questions WHERE paper_id=? AND module='资料分析' ORDER BY q_num ASC",
            (p["id"],),
        ).fetchall()
        if not qs:
            continue
        doc = pymupdf.open(str(fpath))
        first_q = int(qs[0]["q_num"])
        by_group: dict[int, list[sqlite3.Row]] = {}
        for q in qs:
            gidx = (int(q["q_num"]) - first_q) // 5
            by_group.setdefault(gidx, []).append(q)

        for gidx, gqs in sorted(by_group.items()):
            g_start = int(gqs[0]["q_num"])
            hint_p = max(1, int(gqs[0]["page_num"] or 2) - 1)
            hints = [hint_p, hint_p - 1, hint_p + 1]
            pno, qy = find_question_page_y(doc, g_start, hints)
            url = build_group_material_image(doc, int(p["id"]), g_start, pno, qy)
            groups_created += 1
            for q in gqs:
                conn.execute("UPDATE questions SET material=? WHERE id=?", (url, q["id"]))
                updated += 1
        doc.close()
        print(f"  ✓ {p['short_title']}: {len(by_group)} 篇材料已挂接到 {len(qs)} 道资料分析题")

    conn.commit()
    conn.close()
    print(f"\n完成：生成 {groups_created} 张材料图，更新 {updated} 道资料分析题。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
