#!/usr/bin/env python3
"""一键导入本机所有粉笔 PDF 题库、公式库与历史复盘报告。"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.db import connect_db, now_iso  # noqa: E402
from backend.formulas_seed import seed_formulas  # noqa: E402
from importer.fenbi_pdf import import_pdf_to_db  # noqa: E402


def import_existing_html_review() -> bool:
    src = Path.home() / "review-2026b-zhejiang.html"
    if not src.is_file():
        return False
    dst = ROOT / "data" / "imports" / "review-2026b-zhejiang.html"
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not dst.exists():
        shutil.copy2(src, dst)

    conn = connect_db()
    paper = conn.execute(
        "SELECT id FROM papers WHERE title LIKE '%2026年浙江省%B类%'"
    ).fetchone()
    paper_id = int(paper["id"]) if paper else None
    summary = (
        "卷面 115 题｜答对 73｜答错 42｜总正确率 63.5%（低于历史 72.7%）。"
        "核心病灶：① 数量关系 18/20 题蒙 C（仅用 3 分 38 秒）；"
        "② 政治理论 40%（新时政缺口）；③ 言语逻辑填空排他验证缺失；"
        "④ 资料分析耗时 30 分 15 秒挤压了数量时间。"
    )
    content_md = """## 复盘结论
- 2026浙江省考《行测》B类卷面 115 题，答对 73，答错 42，总正确率 **63.5%**。
- 不是全面滑坡，而是**两个模块塌方（数量 35%、政治理论 40%）+ 言语逻辑填空失分（68%）**，判断推理（80%）稳住基本盘。

## 错题归因
1. **数量关系（错 13 题）**：实测只分到 3 分 38 秒，18/20 题蒙 C，纯节奏事故。
2. **政治理论（错 6 题）**：2025 下半年新时政缺口（四大全球倡议、二十届四中全会、新质生产力时间线）。
3. **言语理解（错 8 题）**：4 题为逻辑填空，核心原因在于没做两空排他验证。
4. **资料分析（错 4 题）**：耗时 30 分 15 秒（每题 2 分 01 秒），错在口径与增量/增速混淆。

## 关联公式
- `exam-pacing-zj`：浙江 115 题/120 分钟最佳配时（资料 ≤22min → 数量 ≥17min）
- `zl-share-base` / `zl-growth-amount` / `zl-product-compare`：动笔前先写定义式
- `yy-cloze-verify`：逻辑填空两空排他验证法
- `zz-four-initiatives` / `zz-meetings-timeline`：四大全球倡议与全会关键表述

## 下一步动作
1. 资料分析每天 2 篇（限时 ≤7 分钟/篇），强迫先写定义式再算。
2. 数量关系每两天 1 套（20 题/12 分钟），只挑 8 道工程/利润/容斥/基础题 + 均匀蒙剩余题。
3. 言语逻辑填空每天 15 题，逐空排他验证并沉淀易混成语对照。
"""
    conn.execute(
        """
        INSERT OR REPLACE INTO reviews
            (title, review_type, paper_id, file_path, summary, content_md, created_at)
        VALUES (?, 'imported_html', ?, ?, ?, ?, ?)
        """,
        (
            "2026浙江省考行测B类 全卷深度复盘报告（原版 HTML）",
            paper_id,
            str(dst),
            summary,
            content_md,
            now_iso(),
        ),
    )
    conn.commit()
    conn.close()
    return True


def main() -> int:
    conn = connect_db()
    f_added = seed_formulas(conn)
    conn.close()
    print(f"[1/3] 公式库已就绪（本次新增 {f_added} 张）")

    downloads = Path.home() / "Downloads"
    pdfs = sorted(
        p
        for p in downloads.glob("*.pdf")
        if any(k in p.name for k in ["行测"]) and "政治理论速成课" not in p.name
    )
    print(f"[2/3] 在 ~/Downloads 发现 {len(pdfs)} 份粉笔行测 PDF，开始解析导入...")
    total_q = 0
    total_w = 0
    for p in pdfs:
        res = import_pdf_to_db(p, render_visuals=True)
        total_q += res["questions"]
        total_w += res["wrong_added"]
        acc_str = (
            f"{res['correct']}/{res['answered']} ({res['correct']*100/res['answered']:.1f}%)"
            if res["answered"]
            else "无答案(收藏集)"
        )
        print(
            f"  ✓ {res['short_title']:<18} | {res['questions']:>3} 题 | {acc_str:<16} | 新增错题 {res['wrong_added']:>3} | 切片图 {res['visual_saved']:>3}"
        )

    ok_html = import_existing_html_review()
    print(f"[3/3] 历史全卷复盘 HTML 导入：{'成功' if ok_html else '未找到'}")
    print(f"\n完成！共导入 {total_q} 道粉笔真题/收藏题，新增错题 {total_w} 道。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
