#!/usr/bin/env python3
"""「公考闭环」本地 HTTP 服务器（浙江省考 A 类 · 复盘与知识点整理台）。"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import mimetypes
import re
import sys
import urllib.parse
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.auth import (  # noqa: E402
    SESSION_COOKIE,
    SESSION_TTL,
    ensure_auth_config,
    is_cloudflare_access_authenticated,
    is_local_direct_request,
    make_session_token,
    verify_password,
    verify_session_cookie,
)
import html as html_lib
from backend.ai_tools import grade_shenlun, ocr_fenbi_wrong_question  # noqa: E402
from backend.autoloop_client import emit_event, get_hub_status, trigger_rule  # noqa: E402
from backend.db import (  # noqa: E402
    ERROR_TAGS,
    ERROR_TREE,
    MODULE_ROI_META,
    MODULE_TARGETS,
    MODULES,
    XINGCE_MODULES,
    connect_db,
    fsrs_next,
    get_dashboard_data,
    ingest_external_wrong_question,
    now_iso,
    resolve_error_category,
    row_to_question,
    sm2_next,
    today_str,
    upsert_wrong_question,
)
from scripts.backup_db import backup_db  # noqa: E402
from scripts.export_summary import main as export_summary_main  # noqa: E402

FRONTEND_DIR = ROOT / "frontend"
IMG_DIR = ROOT / "data" / "question_images"
IMPORTS_DIR = ROOT / "data" / "imports"
REVIEWS_DIR = ROOT / "knowledge" / "reviews"
DAILY_DIR = ROOT / "knowledge" / "daily"

PUBLIC_STATIC_FILES = {
    "/static/icon.svg": ("icon.svg", "image/svg+xml"),
    "/static/icon-180.png": ("icon-180.png", "image/png"),
    "/static/icon-192.png": ("icon-192.png", "image/png"),
    "/static/icon-512.png": ("icon-512.png", "image/png"),
    "/static/icon-512-maskable.png": ("icon-512-maskable.png", "image/png"),
}


def sync_markdown_reviews(conn) -> None:
    for folder, rtype in ((REVIEWS_DIR, "agent"), (DAILY_DIR, "daily")):
        if not folder.exists():
            continue
        for md in sorted(folder.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True):
            text = md.read_text(encoding="utf-8", errors="replace").strip()
            if not text:
                continue
            first_line = text.splitlines()[0].lstrip("#").strip() if text else md.stem
            title = first_line[:80] or md.stem
            summary = re.sub(r"[#>*`\-]+", " ", text[:260]).strip()
            conn.execute(
                """
                INSERT INTO reviews (title, review_type, file_path, summary, content_md, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(title, review_type) DO UPDATE SET
                    content_md=excluded.content_md, summary=excluded.summary, file_path=excluded.file_path
                """,
                (title, rtype, str(md), summary[:220], text, now_iso()),
            )
    conn.commit()


def compute_paper_analytics(conn, paper_id: int) -> dict[str, Any]:
    paper = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if not paper:
        return {"error": "试卷不存在"}
    rows = conn.execute(
        """
        SELECT q.id, q.q_num, q.module, q.correct_answer, q.fenbi_user_answer, q.fenbi_is_correct,
               w.error_category, w.error_tag
        FROM questions q
        LEFT JOIN wrong_questions w ON w.question_id = q.id
        WHERE q.paper_id = ?
        ORDER BY q.q_num ASC
        """,
        (paper_id,),
    ).fetchall()

    mod_agg: dict[str, dict[str, Any]] = {}
    ans_dist: Counter[str] = Counter()
    user_dist: Counter[str] = Counter()
    sl_user_dist: Counter[str] = Counter()
    sl_correct_dist: Counter[str] = Counter()
    err_tags: Counter[str] = Counter()
    err_cats: Counter[str] = Counter()

    # 按题号每 25 题分段（排查卷子后段疲劳塌方）
    seg_agg: dict[int, dict[str, int]] = {}

    for r in rows:
        m = r["module"]
        entry = mod_agg.setdefault(
            m, {"module": m, "total": 0, "answered": 0, "correct": 0, "wrong": 0, "wrong_nums": []}
        )
        entry["total"] += 1
        ca = r["correct_answer"] or ""
        ua = r["fenbi_user_answer"] or ""
        if ca:
            ans_dist[ca] += 1
        if ua:
            user_dist[ua] += 1
        if m == "数量关系":
            if ua:
                sl_user_dist[ua] += 1
            if ca:
                sl_correct_dist[ca] += 1
        if r["fenbi_is_correct"] is not None:
            entry["answered"] += 1
            seg_idx = (int(r["q_num"]) - 1) // 25
            seg = seg_agg.setdefault(seg_idx, {"ans": 0, "ok": 0})
            seg["ans"] += 1
            if r["fenbi_is_correct"] == 1:
                entry["correct"] += 1
                seg["ok"] += 1
            else:
                entry["wrong"] += 1
                entry["wrong_nums"].append(r["q_num"])
                if r["error_tag"]:
                    err_tags[r["error_tag"]] += 1
                if r["error_category"]:
                    err_cats[r["error_category"]] += 1

    modules_out = []
    for m in XINGCE_MODULES:
        if m not in mod_agg:
            continue
        e = mod_agg[m]
        acc = round(e["correct"] * 100.0 / e["answered"], 1) if e["answered"] else 0.0
        target = MODULE_TARGETS.get(m, 75.0)
        meta = MODULE_ROI_META.get(m, {"avg_q": 20.0, "cost_weight": 1.2})
        gain_q = round(max(0.0, (target - acc) / 100.0 * meta["avg_q"]), 1) if e["answered"] else 0.0
        roi = round(gain_q / meta["cost_weight"], 2) if e["answered"] else 0.0
        modules_out.append(
            {
                **e,
                "accuracy": acc,
                "target": target,
                "gap": round(acc - target, 1),
                "gain_questions": gain_q,
                "roi_score": roi,
            }
        )

    total_q_max = max((int(r["q_num"]) for r in rows), default=0)
    segments = []
    for idx in sorted(seg_agg):
        s = seg_agg[idx]
        start = idx * 25 + 1
        end = min((idx + 1) * 25, total_q_max) if total_q_max else (idx + 1) * 25
        segments.append(
            {
                "label": f"{start}-{end}题",
                "answered": s["ans"],
                "correct": s["ok"],
                "accuracy": round(s["ok"] * 100.0 / s["ans"], 1) if s["ans"] else 0.0,
            }
        )

    # 折算浙江行测百分制估算区间（仅参考）
    total_ans = int(paper["answered_count"] or 0)
    total_ok = int(paper["correct_count"] or 0)
    raw_pct = round(total_ok * 100.0 / total_ans, 1) if total_ans else 0.0
    est_low = round(max(0.0, raw_pct - 2.5), 1)
    est_high = round(min(100.0, raw_pct + 2.5), 1)

    guess_alerts = []
    if sum(sl_user_dist.values()) >= 8:
        top_opt, top_cnt = sl_user_dist.most_common(1)[0]
        total_sl = sum(sl_user_dist.values())
        if top_cnt / total_sl >= 0.55:
            guess_alerts.append(
                f"数量关系 {total_sl} 题中有 {top_cnt} 题选了 {top_opt}（{top_cnt*100/total_sl:.0f}%），"
                f"疑似严重挤占时间后集中蒙题。建议按 A 类 120 分钟配时守住单题止损线。"
            )

    return {
        "paper": dict(paper),
        "modules": modules_out,
        "roi_ranked": sorted(modules_out, key=lambda x: x["roi_score"], reverse=True)[:3],
        "segments": segments,
        "estimate_score": {"raw_pct": raw_pct, "low": est_low, "high": est_high},
        "correct_dist": dict(sorted(ans_dist.items())),
        "user_dist": dict(sorted(user_dist.items())),
        "quant_user_dist": dict(sorted(sl_user_dist.items())),
        "quant_correct_dist": dict(sorted(sl_correct_dist.items())),
        "error_categories": [{"category": k, "count": v} for k, v in err_cats.most_common()],
        "error_tags": [{"tag": k, "count": v} for k, v in err_tags.most_common()],
        "guess_alerts": guess_alerts,
    }


def generate_markdown_review(conn, paper_id: int | None = None) -> tuple[Path, str]:
    REVIEWS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    if paper_id:
        data = compute_paper_analytics(conn, paper_id)
        if "error" in data:
            raise ValueError(data["error"])
        p = data["paper"]
        fname = f"review-paper-{paper_id}-{stamp}.md"
        acc = data["estimate_score"]["raw_pct"]
        lines = [
            f"# 试卷复盘：{p['title']}",
            "",
            f"> 生成时间：{now_iso()} ｜ 正确率：{p['correct_count']}/{p['answered_count']}（{acc:.1f}%）｜ 估分区间：{data['estimate_score']['low']}–{data['estimate_score']['high']}",
            "",
            "## 复盘结论",
            f"- 本卷共 {p['question_count']} 题，答对 {p['correct_count']} 题（**{acc:.1f}%**）。",
            "- 按 **提分性价比（ROI）** 排序，最值得优先补强的模块："
            + "、".join(f"**{m['module']}**（约可追回 {m['gain_questions']} 题）" for m in data["roi_ranked"]),
        ]
        for alert in data["guess_alerts"]:
            lines.append(f"- **节奏警报**：{alert}")
        lines.extend(["", "| 模块 | 正确/作答 | 正确率 | 目标 | 差距 | ROI | 错题号 |", "|---|---|---|---|---|---|---|"])
        for m in data["modules"]:
            nums = ",".join(str(x) for x in m["wrong_nums"][:12]) + ("…" if len(m["wrong_nums"]) > 12 else "")
            lines.append(
                f"| {m['module']} | {m['correct']}/{m['answered']} | {m['accuracy']}% | {m['target']}% | {m['gap']:+.1f}% | {m['roi_score']} | {nums or '-'} |"
            )
        lines.extend(["", "## 错题归因"])
        for c in data["error_categories"]:
            lines.append(f"- 一级「**{c['category']}**」：{c['count']} 题")
        for t in data["error_tags"][:8]:
            lines.append(f"  - 二级 `{t['tag']}`：{t['count']} 题")
        top_mods = [m["module"] for m in data["roi_ranked"][:2]]
        lines.extend(["", "## 关联公式"])
        for wm in top_mods:
            fs = conn.execute(
                "SELECT slug, title, mnemonic FROM formulas WHERE module=? ORDER BY priority DESC LIMIT 2",
                (wm,),
            ).fetchall()
            for f in fs:
                lines.append(f"- `{f['slug']}` **{f['title']}**：{f['mnemonic']}")
        lines.extend(
            [
                "",
                "## 下一步动作",
                f"1. 结合粉笔近期错题，优先把 **{top_mods[0]}** 模块「待归因」项补齐两级错因与「下次看到___就___」触发句。",
                "2. 将高频错题对应的知识点/公式卡背熟，在知识库标记掌握度。",
                "3. 下次在粉笔刷整卷后，导出 PDF 上传到「复盘中心」做前后对比。",
            ]
        )
    else:
        dash = get_dashboard_data(conn)
        ov = dash["overview"]
        fname = f"review-snapshot-{stamp}.md"
        lines = [
            f"# 浙江省考 A 类复盘快照（{today_str()}）",
            "",
            f"> 题库：{ov['total_questions']} 题 ｜ 历史正确率：{ov['history_accuracy']}% ｜ 待归因错题：{ov['wrong_untagged']} 题",
            "",
            "## 复盘结论",
            f"- 按 **性价比（ROI）** 最值得优先复盘的是 **{ov['focus_module']}**。",
            f"- 错题归档中未掌握 {ov['wrong_active']} 道（待归因 {ov['wrong_untagged']} 道，已写复盘笔记 {ov['wrong_with_note']} 道）。",
            f"- 知识点与公式库已掌握 {ov['formula_mastered']}/{ov['formula_total']} 张。",
            "",
            "## 错题归因",
        ]
        for c in dash["error_cat_stats"]:
            lines.append(f"- 一级「**{c['category']}**」：{c['count']} 题")
        for t in dash["error_tag_stats"][:6]:
            lines.append(f"  - 二级 `{t['tag']}`：{t['count']} 题")
        lines.extend(["", "## 关联公式"])
        for f in conn.execute(
            "SELECT slug, title, mnemonic FROM formulas WHERE mastery != 'mastered' ORDER BY priority DESC LIMIT 5"
        ).fetchall():
            lines.append(f"- `{f['slug']}` **{f['title']}**：{f['mnemonic']}")
        lines.extend(
            [
                "",
                "## 下一步动作",
                f"1. 优先把 **{ov['focus_module']}** 的待归因错题补齐二级错因和触发口诀。",
                "2. 回顾「知识点与公式库」中浙江省情、行政复议法与资料分析术语卡片。",
                "3. 下次粉笔模考后重新导出 PDF 并对比各模块 ROI 变化。",
            ]
        )

    md = "\n".join(lines) + "\n"
    out_path = REVIEWS_DIR / fname
    out_path.write_text(md, encoding="utf-8")
    return out_path, md


class KaogongHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        pass

    def _send_json(self, data: Any, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: Path, content_type: str | None = None, cache_control: str | None = None) -> None:
        if not path.is_file():
            self._send_json({"error": "Not found"}, 404)
            return
        data = path.read_bytes()
        ctype = content_type or mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if cache_control:
            self.send_header("Cache-Control", cache_control)
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _is_authenticated(self) -> bool:
        if is_local_direct_request(self.headers):
            return True
        if is_cloudflare_access_authenticated(self.headers):
            return True
        return verify_session_cookie(self.headers.get("Cookie"))

    def _client_key(self) -> str:
        return self.headers.get("CF-Connecting-IP") or self.headers.get("X-Forwarded-For") or self.client_address[0]

    def _redirect(self, location: str) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        def q1(k: str, default: str = "") -> str:
            return qs.get(k, [default])[0]

        # 公开 PWA / 登录资源
        if path == "/login":
            return self._send_file(FRONTEND_DIR / "login.html", "text/html")
        if path == "/manifest.json":
            return self._send_file(FRONTEND_DIR / "manifest.json", "application/manifest+json", "no-cache")
        if path == "/sw.js":
            return self._send_file(FRONTEND_DIR / "sw.js", "application/javascript", "no-cache, no-store, must-revalidate")
        if path in PUBLIC_STATIC_FILES:
            fname, ctype = PUBLIC_STATIC_FILES[path]
            return self._send_file(FRONTEND_DIR / fname, ctype, "public, max-age=86400")
        if path == "/logout":
            self.send_response(302)
            self.send_header("Set-Cookie", f"{SESSION_COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax")
            self.send_header("Location", "/login")
            self.end_headers()
            return

        if not self._is_authenticated():
            if path.startswith("/api/"):
                return self._send_json({"error": "未登录，请先刷新页面重新验证"}, 401)
            return self._redirect("/login")

        if path == "/" or path == "/index.html":
            return self._send_file(FRONTEND_DIR / "index.html", "text/html", "no-cache")
        if path.startswith("/static/"):
            rel = path[len("/static/") :]
            safe = (FRONTEND_DIR / rel).resolve()
            if str(safe).startswith(str(FRONTEND_DIR.resolve())):
                return self._send_file(safe, cache_control="no-cache")
            return self._send_json({"error": "Forbidden"}, 403)
        if path.startswith("/images/"):
            rel = path[len("/images/") :]
            safe = (IMG_DIR / rel).resolve()
            if str(safe).startswith(str(IMG_DIR.resolve())):
                return self._send_file(safe, "image/png", "public, max-age=604800")
            return self._send_json({"error": "Forbidden"}, 403)
        if path == "/imported/review-2026b-zhejiang.html":
            return self._send_file(IMPORTS_DIR / "review-2026b-zhejiang.html", "text/html")

        conn = connect_db()
        try:
            if path == "/api/dashboard":
                dash = get_dashboard_data(conn)
                dash["error_tags"] = ERROR_TAGS
                dash["modules"] = MODULES
                dash["xingce_modules"] = XINGCE_MODULES
                dash["autoloop"] = get_hub_status()
                return self._send_json(dash)

            if path == "/api/autoloop/status":
                return self._send_json(get_hub_status())

            if path == "/api/papers":
                rows = conn.execute(
                    "SELECT * FROM papers ORDER BY source_type ASC, exam_year DESC, id DESC"
                ).fetchall()
                return self._send_json({"papers": [dict(r) for r in rows]})

            m = re.match(r"^/api/papers/(\d+)/analytics$", path)
            if m:
                return self._send_json(compute_paper_analytics(conn, int(m.group(1))))

            if path == "/api/questions":
                where = ["1=1"]
                params: list[Any] = []
                if q1("paper_id"):
                    where.append("q.paper_id = ?")
                    params.append(int(q1("paper_id")))
                if q1("module"):
                    where.append("q.module = ?")
                    params.append(q1("module"))
                status = q1("status")
                if status == "wrong":
                    where.append("q.fenbi_is_correct = 0")
                elif status == "correct":
                    where.append("q.fenbi_is_correct = 1")
                elif status == "starred":
                    where.append("q.is_starred = 1")
                elif status == "unanswered":
                    where.append("q.fenbi_is_correct IS NULL")
                elif status == "visual":
                    where.append("q.has_visual = 1")
                if q1("q"):
                    kw = f"%{q1('q')}%"
                    where.append("(q.stem LIKE ? OR q.options_json LIKE ?)")
                    params.extend([kw, kw])
                if q1("formula_slug"):
                    where.append("w.formula_slug = ?")
                    params.append(q1("formula_slug"))

                limit = min(100, max(1, int(q1("limit", "20"))))
                offset = max(0, int(q1("offset", "0")))
                sql_where = " AND ".join(where)
                total = conn.execute(
                    f"""
                    SELECT COUNT(*) FROM questions q
                    LEFT JOIN wrong_questions w ON w.question_id = q.id
                    WHERE {sql_where}
                    """,
                    params,
                ).fetchone()[0]
                rows = conn.execute(
                    f"""
                    SELECT q.*, p.short_title AS paper_title, p.source_type AS paper_type,
                           w.id AS wrong_id, w.error_category, w.error_tag, w.user_note,
                           w.trigger_rule, w.status AS wrong_status,
                           w.formula_slug, w.next_review_date, w.wrong_count
                    FROM questions q
                    JOIN papers p ON p.id = q.paper_id
                    LEFT JOIN wrong_questions w ON w.question_id = q.id
                    WHERE {sql_where}
                    ORDER BY p.source_type ASC, p.exam_year DESC, q.paper_id DESC, q.q_num ASC
                    LIMIT ? OFFSET ?
                    """,
                    [*params, limit, offset],
                ).fetchall()
                return self._send_json(
                    {
                        "total": total,
                        "limit": limit,
                        "offset": offset,
                        "questions": [row_to_question(r) for r in rows],
                    }
                )

            if path == "/api/questions/render-page":
                qid = int(q1("id", "0"))
                row = conn.execute(
                    "SELECT q.page_num, p.file_path, q.id FROM questions q JOIN papers p ON p.id=q.paper_id WHERE q.id=?",
                    (qid,),
                ).fetchone()
                if not row or not row["file_path"] or not Path(row["file_path"]).is_file():
                    return self._send_json({"error": "原 PDF 文件不可用"}, 404)
                import pymupdf

                out = IMG_DIR / f"fullpage_q{qid}.png"
                if not out.is_file():
                    doc = pymupdf.open(row["file_path"])
                    pidx = max(0, min(len(doc) - 1, int(row["page_num"] or 2) - 1))
                    pix = doc[pidx].get_pixmap(dpi=130, alpha=False)
                    out.parent.mkdir(parents=True, exist_ok=True)
                    pix.save(str(out))
                    doc.close()
                return self._send_json({"url": f"/images/{out.name}"})

            if path == "/api/formulas":
                where = ["1=1"]
                params = []
                if q1("module"):
                    where.append("f.module = ?")
                    params.append(q1("module"))
                if q1("mastery"):
                    where.append("f.mastery = ?")
                    params.append(q1("mastery"))
                if q1("slug"):
                    where.append("f.slug = ?")
                    params.append(q1("slug"))
                if q1("q"):
                    kw = f"%{q1('q')}%"
                    where.append(
                        "(f.title LIKE ? OR f.expression LIKE ? OR f.mnemonic LIKE ? OR f.signal_words LIKE ? OR f.category LIKE ?)"
                    )
                    params.extend([kw, kw, kw, kw, kw])
                rows = conn.execute(
                    f"""
                    SELECT f.*,
                           (SELECT COUNT(*) FROM wrong_questions w WHERE w.formula_slug = f.slug) AS wrong_count
                    FROM formulas f
                    WHERE {' AND '.join(where)}
                    ORDER BY f.priority DESC, f.id ASC
                    """,
                    params,
                ).fetchall()
                return self._send_json({"formulas": [dict(r) for r in rows]})

            if path == "/api/wrong":
                where = ["1=1"]
                params = []
                st = q1("status", "all")
                if st == "untagged":
                    where.append("w.status != 'mastered' AND (w.error_tag = '待归因' OR w.error_category = '待归因')")
                elif st == "high_freq":
                    where.append("w.status != 'mastered' AND w.wrong_count >= 2")
                elif st == "due":
                    where.append("w.status != 'mastered' AND w.next_review_date <= ?")
                    params.append(today_str())
                elif st == "unmastered":
                    where.append("w.status != 'mastered'")
                elif st in ("active", "reviewing", "mastered"):
                    where.append("w.status = ?")
                    params.append(st)
                if q1("module"):
                    where.append("q.module = ?")
                    params.append(q1("module"))
                if q1("error_category"):
                    where.append("w.error_category = ?")
                    params.append(q1("error_category"))
                if q1("error_tag"):
                    where.append("w.error_tag = ?")
                    params.append(q1("error_tag"))
                if q1("formula_slug"):
                    where.append("w.formula_slug = ?")
                    params.append(q1("formula_slug"))
                if q1("q"):
                    kw = f"%{q1('q')}%"
                    where.append("(q.stem LIKE ? OR w.user_note LIKE ? OR w.trigger_rule LIKE ?)")
                    params.extend([kw, kw, kw])
                limit = min(100, max(1, int(q1("limit", "20"))))
                offset = max(0, int(q1("offset", "0")))
                sql_where = " AND ".join(where)
                total = conn.execute(
                    f"""
                    SELECT COUNT(*) FROM wrong_questions w
                    JOIN questions q ON q.id = w.question_id
                    WHERE {sql_where}
                    """,
                    params,
                ).fetchone()[0]
                rows = conn.execute(
                    f"""
                    SELECT w.*, q.q_num, q.module, q.material, q.stem, q.options_json, q.correct_answer,
                           q.image_path, q.has_visual, q.page_num, q.explanation, q.is_starred,
                           p.short_title AS paper_title, p.title AS paper_full_title,
                           f.title AS formula_title, f.expression AS formula_expr,
                           f.mnemonic AS formula_mnemonic, f.pitfalls AS formula_pitfalls
                    FROM wrong_questions w
                    JOIN questions q ON q.id = w.question_id
                    JOIN papers p ON p.id = q.paper_id
                    LEFT JOIN formulas f ON f.slug = w.formula_slug
                    WHERE {sql_where}
                    ORDER BY
                        CASE WHEN w.error_tag = '待归因' THEN 0 ELSE 1 END,
                        w.wrong_count DESC, w.next_review_date ASC, w.id DESC
                    LIMIT ? OFFSET ?
                    """,
                    [*params, limit, offset],
                ).fetchall()
                items = []
                for r in rows:
                    d = dict(r)
                    try:
                        d["options"] = json.loads(d.pop("options_json") or "{}")
                    except Exception:
                        d["options"] = {}
                    items.append(d)
                return self._send_json(
                    {"total": total, "items": items, "error_tree": ERROR_TREE, "error_tags": ERROR_TAGS}
                )

            if path == "/api/wrong/export":
                rows = conn.execute(
                    """
                    SELECT q.module, q.q_num, q.stem, q.correct_answer, w.last_user_answer,
                           w.error_category, w.error_tag, w.user_note, w.trigger_rule,
                           w.wrong_count, p.short_title
                    FROM wrong_questions w
                    JOIN questions q ON q.id = w.question_id
                    JOIN papers p ON p.id = q.paper_id
                    WHERE w.status != 'mastered'
                    ORDER BY q.module, w.wrong_count DESC
                    LIMIT 250
                    """
                ).fetchall()
                out = ["# 浙江省考 A 类错题归档导出", "", f"> 导出时间：{now_iso()} ｜ 共 {len(rows)} 题", ""]
                for i, r in enumerate(rows, 1):
                    out.append(
                        f"### {i}. [{r['module']}] {r['short_title']} #{r['q_num']} · {r['error_category']}/{r['error_tag']}"
                    )
                    out.append(r["stem"].replace("\n", "\n> "))
                    out.append(
                        f"- 你的答案：{r['last_user_answer'] or '无'} ｜ 正确答案：**{r['correct_answer']}** ｜ 错 {r['wrong_count']} 次"
                    )
                    if r["trigger_rule"]:
                        out.append(f"- 触发口诀：{r['trigger_rule']}")
                    if r["user_note"]:
                        out.append(f"- 笔记：{r['user_note']}")
                    out.append("")
                data = "\n".join(out).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/markdown; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="kaogong-wrong-archive.md"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            if path == "/api/wrong/redo-sheet":
                mod_filter = q1("module")
                where = ["w.status != 'mastered'"]
                params: list[Any] = []
                if mod_filter:
                    where.append("q.module = ?")
                    params.append(mod_filter)
                rows = conn.execute(
                    f"""
                    SELECT q.module, q.q_num, q.stem, q.options_json, q.correct_answer,
                           w.error_category, w.error_tag, w.trigger_rule, w.wrong_count, p.short_title
                    FROM wrong_questions w
                    JOIN questions q ON q.id = w.question_id
                    JOIN papers p ON p.id = q.paper_id
                    WHERE {' AND '.join(where)}
                    ORDER BY w.wrong_count DESC, q.module, w.id DESC
                    LIMIT 60
                    """,
                    params,
                ).fetchall()
                q_blocks = []
                a_blocks = []
                for idx, r in enumerate(rows, 1):
                    try:
                        opts = json.loads(r["options_json"] or "{}")
                    except Exception:
                        opts = {}
                    opt_html = "".join(
                        f"<div class='opt'><strong>{html_lib.escape(str(k))}.</strong> {html_lib.escape(str(v))}</div>"
                        for k, v in opts.items()
                    )
                    q_blocks.append(
                        f"<article class='q-item'>"
                        f"<div class='q-meta'>{idx}. [{html_lib.escape(r['module'])}] {html_lib.escape(r['short_title'])} #{r['q_num']} · 错 {r['wrong_count']} 次</div>"
                        f"<div class='q-stem'>{html_lib.escape(r['stem']).replace(chr(10), '<br/>')}</div>"
                        f"<div class='q-opts'>{opt_html}</div>"
                        f"</article>"
                    )
                    rule_txt = f" ｜ 口诀：{html_lib.escape(r['trigger_rule'])}" if r["trigger_rule"] else ""
                    a_blocks.append(
                        f"<li><strong>第 {idx} 题：{html_lib.escape(r['correct_answer'] or '无')}</strong>"
                        f"（{html_lib.escape(r['error_category'])}/{html_lib.escape(r['error_tag'])}{rule_txt}）</li>"
                    )
                page_html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>纯题二刷试卷 · 浙江省考 A 类</title>
<style>
  body{{font-family:-apple-system,BlinkMacSystemFont,'PingFang SC',sans-serif;max-width:860px;margin:0 auto;padding:24px;color:#1d1d1f;line-height:1.65;}}
  .bar{{display:flex;justify-content:space-between;align-items:center;gap:12px;border-bottom:2px solid #1d1d1f;padding-bottom:12px;margin-bottom:20px;flex-wrap:wrap;}}
  .btn{{padding:7px 14px;border-radius:8px;border:1px solid #d2d2d7;background:#fff;cursor:pointer;font-size:13px;}}
  .btn-p{{background:#0071e3;color:#fff;border-color:#0071e3;}}
  .q-item{{padding:14px 0;border-bottom:1px dashed #d2d2d7;page-break-inside:avoid;}}
  .q-meta{{font-size:12.5px;color:#6e6e73;font-weight:600;margin-bottom:4px;}}
  .q-opts{{margin-top:8px;display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:6px 16px;font-size:14px;}}
  .ans-box{{margin-top:28px;padding:16px 20px;background:#f5f5f7;border-radius:12px;}}
  .hidden{{display:none;}}
  @media print{{.no-print{{display:none!important;}} body{{padding:0;}}}}
</style></head><body>
<div class="bar">
  <div><h1 style="margin:0;font-size:20px;">纯题二刷试卷（隐藏答案版）</h1><div style="font-size:12.5px;color:#6e6e73;">生成时间：{now_iso()} · 共 {len(rows)} 题{(' · 模块：' + html_lib.escape(mod_filter)) if mod_filter else ''}</div></div>
  <div class="no-print" style="display:flex;gap:8px;">
    <button class="btn" onclick="document.getElementById('ansBox').classList.toggle('hidden')">显示 / 隐藏答案</button>
    <button class="btn btn-p" onclick="window.print()">打印 / 存为 PDF</button>
  </div>
</div>
{''.join(q_blocks) or '<p>当前暂无未掌握错题，干得漂亮！</p>'}
<section id="ansBox" class="ans-box hidden">
  <h2 style="margin-top:0;font-size:16px;">参考答案与触发口诀</h2>
  <ol style="margin:0;padding-left:20px;font-size:13.5px;">{''.join(a_blocks)}</ol>
</section>
</body></html>"""
                data = page_html.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            if path == "/api/wrong/mnemonics-card":
                rule_rows = conn.execute(
                    """
                    SELECT q.module, w.error_category, w.error_tag, w.trigger_rule, w.user_note, w.wrong_count
                    FROM wrong_questions w
                    JOIN questions q ON q.id = w.question_id
                    WHERE TRIM(COALESCE(w.trigger_rule, '')) != ''
                    ORDER BY q.module, w.wrong_count DESC
                    LIMIT 120
                    """
                ).fetchall()
                formula_rows = conn.execute(
                    """
                    SELECT module, title, expression, mnemonic, pitfalls
                    FROM formulas
                    WHERE mastery != 'mastered' OR priority >= 4
                    ORDER BY module, priority DESC
                    LIMIT 60
                    """
                ).fetchall()
                by_mod: dict[str, list[str]] = {}
                for r in rule_rows:
                    by_mod.setdefault(r["module"], []).append(
                        f"<li><strong>{html_lib.escape(r['trigger_rule'])}</strong>"
                        f" <span class='tag'>{html_lib.escape(r['error_category'])}/{html_lib.escape(r['error_tag'])}</span>"
                        f"{(' · ' + html_lib.escape(r['user_note'][:60])) if r['user_note'] else ''}</li>"
                    )
                f_by_mod: dict[str, list[str]] = {}
                for f in formula_rows:
                    m_txt = f"（口诀：{html_lib.escape(f['mnemonic'])}）" if f["mnemonic"] else ""
                    f_by_mod.setdefault(f["module"], []).append(
                        f"<li><strong>{html_lib.escape(f['title'])}</strong>：{html_lib.escape(f['expression'])}{m_txt}</li>"
                    )
                rule_sections = "".join(
                    f"<div class='card'><h3>{html_lib.escape(mod)} · 触发口诀</h3><ul>{''.join(items)}</ul></div>"
                    for mod, items in by_mod.items()
                ) or "<div class='card'><p>暂无手写触发口诀：在错题归档或飞书发错题截图时自动沉淀「下次看到___就___」。</p></div>"
                formula_sections = "".join(
                    f"<div class='card'><h3>{html_lib.escape(mod)} · 高频必背公式</h3><ul>{''.join(items)}</ul></div>"
                    for mod, items in f_by_mod.items()
                )
                page_html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>考前 1 页触发口诀速背卡 · 浙江省考 A 类</title>
<style>
  body{{font-family:-apple-system,BlinkMacSystemFont,'PingFang SC',sans-serif;max-width:960px;margin:0 auto;padding:20px;background:#f5f5f7;color:#1d1d1f;line-height:1.55;}}
  .top{{display:flex;justify-content:space-between;align-items:center;margin-bottom:16px;flex-wrap:wrap;gap:10px;}}
  .grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(420px,1fr));gap:12px;}}
  .card{{background:#fff;border:1px solid #e5e5ea;border-radius:12px;padding:14px 16px;page-break-inside:avoid;}}
  .card h3{{margin:0 0 8px;font-size:15px;color:#0071e3;border-bottom:1px solid #f0f0f5;padding-bottom:6px;}}
  .card ul{{margin:0;padding-left:18px;font-size:13px;}}
  .card li{{margin-bottom:5px;}}
  .tag{{display:inline-block;padding:1px 6px;border-radius:999px;background:#f0f4ff;color:#1d4ed8;font-size:11px;}}
  .btn{{padding:7px 14px;border-radius:8px;border:none;background:#0071e3;color:#fff;cursor:pointer;font-size:13px;}}
  @media print{{.no-print{{display:none!important;}} body{{background:#fff;padding:0;}}}}
</style></head><body>
<div class="top">
  <div><h1 style="margin:0;font-size:20px;">浙江省考 A 类 · 考前触发口诀与高频公式速背卡</h1><div style="font-size:12px;color:#6e6e73;">更新于 {now_iso()} · 触发口诀 {len(rule_rows)} 条 · 高频公式 {len(formula_rows)} 条</div></div>
  <button class="btn no-print" onclick="window.print()">打印 / 存为 1 页 PDF</button>
</div>
<div class="grid">{rule_sections}{formula_sections}</div>
</body></html>"""
                data = page_html.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            if path == "/api/shenlun":
                rows = conn.execute(
                    "SELECT * FROM shenlun_submissions ORDER BY id DESC LIMIT 30"
                ).fetchall()
                out = []
                for r in rows:
                    d = dict(r)
                    try:
                        d["result"] = json.loads(d.pop("result_json") or "{}")
                    except Exception:
                        d["result"] = {}
                    out.append(d)
                return self._send_json({"items": out})

            if path == "/api/reviews":
                sync_markdown_reviews(conn)
                rows = conn.execute("SELECT * FROM reviews ORDER BY id DESC").fetchall()
                return self._send_json({"reviews": [dict(r) for r in rows]})

            return self._send_json({"error": f"Unknown GET endpoint: {path}"}, 404)
        finally:
            conn.close()

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        body = self._read_json() if self.headers.get("Content-Length") else {}

        if path == "/api/login":
            ok, msg = verify_password(str(body.get("password") or ""), self._client_key())
            if not ok:
                return self._send_json({"error": msg}, 401)
            token = make_session_token()
            is_https = (self.headers.get("X-Forwarded-Proto") or "").lower() == "https" or bool(self.headers.get("CF-Visitor"))
            cookie = f"{SESSION_COOKIE}={token}; Path=/; Max-Age={SESSION_TTL}; HttpOnly; SameSite=Lax"
            if is_https:
                cookie += "; Secure"
            resp = json.dumps({"ok": True}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Set-Cookie", cookie)
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)
            return

        if not self._is_authenticated():
            return self._send_json({"error": "未登录，请先刷新页面重新验证"}, 401)

        conn = connect_db()
        try:
            # 作答/重做记录（主要服务于错题重做与粉笔库对照）
            m = re.match(r"^/api/questions/(\d+)/attempt$", path)
            if m:
                qid = int(m.group(1))
                qrow = conn.execute("SELECT * FROM questions WHERE id = ?", (qid,)).fetchone()
                if not qrow:
                    return self._send_json({"error": "题目不存在"}, 404)
                user_ans = str(body.get("user_answer") or "").strip().upper()
                duration = int(body.get("duration_sec") or 0)
                manual_result = body.get("manual_correct")
                correct_ans = qrow["correct_answer"] or ""
                if correct_ans and user_ans in ("A", "B", "C", "D"):
                    is_ok = 1 if user_ans == correct_ans else 0
                elif manual_result is not None:
                    is_ok = 1 if manual_result else 0
                else:
                    is_ok = None

                conn.execute(
                    """
                    INSERT INTO practice_attempts (question_id, user_answer, is_correct, duration_sec, mode, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (qid, user_ans, is_ok, duration, str(body.get("mode") or "review"), now_iso()),
                )
                wrong_id = None
                if is_ok == 0:
                    wrong_id = upsert_wrong_question(
                        conn, qid, user_answer=user_ans, error_tag=body.get("error_tag"), due_today=True
                    )
                conn.commit()
                return self._send_json(
                    {"ok": True, "is_correct": is_ok, "correct_answer": correct_ans, "wrong_id": wrong_id}
                )

            # 一键从粉笔库收入错题归档
            if path == "/api/wrong/add":
                qid = int(body.get("question_id") or 0)
                qrow = conn.execute("SELECT id, module FROM questions WHERE id = ?", (qid,)).fetchone()
                if not qrow:
                    return self._send_json({"error": "题目不存在"}, 404)
                wid = upsert_wrong_question(
                    conn, qid, user_answer=str(body.get("user_answer") or ""), error_tag=body.get("error_tag")
                )
                conn.commit()
                return self._send_json({"ok": True, "wrong_id": wid})

            m = re.match(r"^/api/questions/(\d+)/star$", path)
            if m:
                qid = int(m.group(1))
                cur = conn.execute("SELECT is_starred FROM questions WHERE id = ?", (qid,)).fetchone()
                if not cur:
                    return self._send_json({"error": "题目不存在"}, 404)
                new_val = 0 if cur["is_starred"] else 1
                conn.execute("UPDATE questions SET is_starred = ? WHERE id = ?", (new_val, qid))
                conn.commit()
                return self._send_json({"ok": True, "is_starred": new_val})

            # 标准 FSRS-5 复习打分 + 关联知识点掌握度联动
            m = re.match(r"^/api/wrong/(\d+)/review$", path)
            if m:
                wid = int(m.group(1))
                row = conn.execute("SELECT * FROM wrong_questions WHERE id = ?", (wid,)).fetchone()
                if not row:
                    return self._send_json({"error": "错题不存在"}, 404)
                quality = int(body.get("quality", 3))
                duration_sec = int(body.get("duration_sec") or 0)
                stab, diff, interval, reps, next_date, status, streak = fsrs_next(
                    float(row["fsrs_stability"] or 0.0),
                    float(row["fsrs_difficulty"] or 5.0),
                    int(row["interval_days"] or 1),
                    int(row["repetitions"] or 0),
                    quality,
                    duration_sec=duration_sec,
                    streak_ok=int(row["streak_ok"] or 0),
                    last_reviewed_at=row["last_reviewed_at"],
                )
                conn.execute(
                    """
                    UPDATE wrong_questions
                    SET fsrs_stability=?, fsrs_difficulty=?, interval_days=?, repetitions=?, streak_ok=?,
                        next_review_date=?, status=?, last_reviewed_at=?
                    WHERE id=?
                    """,
                    (stab, diff, interval, reps, streak, next_date, status, now_iso(), wid),
                )
                conn.execute(
                    "INSERT INTO practice_attempts (question_id, user_answer, is_correct, duration_sec, mode, created_at) VALUES (?, '', ?, ?, 'wrong_review', ?)",
                    (row["question_id"], 1 if quality >= 3 else 0, duration_sec, now_iso()),
                )

                # 联动关联公式/知识点掌握度
                f_slug = row["formula_slug"] or ""
                if f_slug:
                    f_row = conn.execute("SELECT id, mastery FROM formulas WHERE slug=?", (f_slug,)).fetchone()
                    if f_row:
                        cur_m = f_row["mastery"]
                        new_m = cur_m
                        if quality < 3 and cur_m == "mastered":
                            new_m = "fuzzy"
                        elif status == "mastered" and cur_m != "mastered":
                            new_m = "mastered"
                        elif quality >= 4 and cur_m == "unseen":
                            new_m = "fuzzy"
                        if new_m != cur_m:
                            conn.execute(
                                "UPDATE formulas SET mastery=?, last_reviewed_at=? WHERE id=?",
                                (new_m, now_iso(), f_row["id"]),
                            )
                conn.commit()
                return self._send_json(
                    {
                        "ok": True,
                        "scheduler": "FSRS-5",
                        "stability": stab,
                        "difficulty": diff,
                        "status": status,
                        "interval_days": interval,
                        "next_review_date": next_date,
                        "repetitions": reps,
                        "streak_ok": streak,
                        "slow_downgraded": bool(quality >= 4 and duration_sec > 90),
                    }
                )

            # 外部错题快录（支持 OCR 截图或文本直入）
            if path == "/api/wrong/quick-add":
                img_data = str(body.get("image_data_url") or "")
                parsed = {}
                if img_data:
                    parsed = ocr_fenbi_wrong_question(image_data_url=img_data, hint_text=str(body.get("hint") or ""))
                res = ingest_external_wrong_question(
                    conn,
                    module=str(body.get("module") or parsed.get("module") or "判断推理"),
                    stem=str(body.get("stem") or parsed.get("stem") or ""),
                    options=body.get("options") if isinstance(body.get("options"), dict) else parsed.get("options"),
                    correct_answer=str(body.get("correct_answer") or parsed.get("correct_answer") or ""),
                    user_answer=str(body.get("user_answer") or parsed.get("user_answer") or ""),
                    explanation=str(body.get("explanation") or parsed.get("explanation") or ""),
                    error_category=str(body.get("error_category") or parsed.get("error_category") or ""),
                    error_tag=str(body.get("error_tag") or parsed.get("error_tag") or ""),
                    trigger_rule=str(body.get("trigger_rule") or parsed.get("trigger_rule") or ""),
                    user_note=str(body.get("user_note") or parsed.get("user_note") or ""),
                    formula_slug=str(body.get("formula_slug") or ""),
                )
                export_summary_main()
                return self._send_json({"ok": True, **res, "parsed": parsed})

            # 浙江省考 A 类申论采分点 AI 批改
            if path == "/api/shenlun/grade":
                q_title = str(body.get("question_title") or "浙江省考 A 类申论作答").strip()
                q_type = str(body.get("question_type") or "归纳概括").strip()
                max_score = float(body.get("max_score") or 20.0)
                material = str(body.get("material_excerpt") or "").strip()
                ref_pts = str(body.get("ref_points") or "").strip()
                u_ans = str(body.get("user_answer") or "").strip()
                img_data = str(body.get("image_data_url") or "").strip()
                if not u_ans and not img_data:
                    return self._send_json({"error": "请粘贴你的申论作答，或上传手写作答照片"}, 400)
                graded = grade_shenlun(
                    question_title=q_title,
                    question_type=q_type,
                    max_score=max_score,
                    material_excerpt=material,
                    ref_points=ref_pts,
                    user_answer=u_ans,
                    image_data_url=img_data,
                )
                saved_answer = u_ans or graded.get("ocr_text") or "（手写图批改）"
                cur = conn.execute(
                    """
                    INSERT INTO shenlun_submissions
                        (question_title, question_type, max_score, material_excerpt, ref_points, user_answer, score, result_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        q_title,
                        q_type,
                        float(graded.get("max_score") or max_score),
                        material,
                        ref_pts,
                        saved_answer,
                        float(graded.get("score") or 0.0),
                        json.dumps(graded, ensure_ascii=False),
                        now_iso(),
                    ),
                )
                conn.commit()
                return self._send_json({"ok": True, "id": cur.lastrowid, "result": graded})

            # 更新错题归因 / 触发口诀 / 笔记 / 关联公式
            m = re.match(r"^/api/wrong/(\d+)/update$", path)
            if m:
                wid = int(m.group(1))
                fields = []
                params = []
                if "error_tag" in body:
                    tag = str(body["error_tag"])
                    cat = str(body.get("error_category") or resolve_error_category(tag))
                    fields.extend(["error_category = ?", "error_tag = ?"])
                    params.extend([cat, tag])
                elif "error_category" in body:
                    fields.append("error_category = ?")
                    params.append(str(body["error_category"]))
                for col in ("user_note", "trigger_rule", "formula_slug", "status"):
                    if col in body:
                        fields.append(f"{col} = ?")
                        params.append(str(body[col]))
                if fields:
                    params.append(wid)
                    conn.execute(f"UPDATE wrong_questions SET {', '.join(fields)} WHERE id = ?", params)
                    conn.commit()
                return self._send_json({"ok": True})

            # 公式与知识点掌握度 / 自定义新增
            m = re.match(r"^/api/formulas/(\d+)/mastery$", path)
            if m:
                fid = int(m.group(1))
                mastery = str(body.get("mastery") or "unseen")
                if mastery not in ("unseen", "fuzzy", "mastered"):
                    return self._send_json({"error": "invalid mastery"}, 400)
                conn.execute(
                    "UPDATE formulas SET mastery=?, review_count=review_count+1, last_reviewed_at=? WHERE id=?",
                    (mastery, now_iso(), fid),
                )
                conn.commit()
                return self._send_json({"ok": True, "mastery": mastery})

            if path == "/api/formulas":
                title = str(body.get("title") or "").strip()
                expr = str(body.get("expression") or "").strip()
                module = str(body.get("module") or "资料分析").strip()
                if not title or not expr:
                    return self._send_json({"error": "标题与内容不能为空"}, 400)
                slug = f"custom-{dt.datetime.now().strftime('%Y%m%d%H%M%S')}"
                cur = conn.execute(
                    """
                    INSERT INTO formulas
                        (slug, module, category, title, expression, signal_words,
                         mnemonic, pitfalls, example, priority, mastery, is_custom, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 4, 'fuzzy', 1, ?)
                    """,
                    (
                        slug,
                        module,
                        str(body.get("category") or "自定义"),
                        title,
                        expr,
                        str(body.get("signal_words") or ""),
                        str(body.get("mnemonic") or ""),
                        str(body.get("pitfalls") or ""),
                        str(body.get("example") or ""),
                        now_iso(),
                    ),
                )
                conn.commit()
                return self._send_json({"ok": True, "id": cur.lastrowid, "slug": slug})

            if path == "/api/reviews/generate":
                pid = int(body["paper_id"]) if body.get("paper_id") else None
                out_path, md = generate_markdown_review(conn, pid)
                sync_markdown_reviews(conn)
                export_summary_main()
                agent_res = None
                if body.get("notify_autoloop"):
                    agent_res = emit_event(
                        "kaogong.review_requested",
                        subject=f"review-{'paper-'+str(pid) if pid else 'snapshot'}",
                        summary=f"深化浙江省考A类复盘报告：{out_path.name}",
                        detail=f"待核验文件：{out_path.relative_to(ROOT).as_posix()}；用户刷题在粉笔完成，请聚焦错因归类、知识点沉淀与 ROI 对比，不要排每日刷题计划。",
                    )
                return self._send_json({"ok": True, "file": out_path.name, "content_md": md, "autoloop": agent_res})

            if path == "/api/backup":
                out = backup_db()
                return self._send_json({"ok": True, "file": out.name, "size_kb": round(out.stat().st_size / 1024, 1)})

            if path == "/api/autoloop/emit":
                etype = str(body.get("type") or "kaogong.review_requested")
                subject = str(body.get("subject") or "kaogong-ui")
                summary = str(body.get("summary") or "来自公考闭环的复盘请求")
                detail = str(body.get("detail") or "")
                export_summary_main()
                res = emit_event(etype, subject=subject, summary=summary, detail=detail)
                return self._send_json(res)

            if path == "/api/autoloop/run":
                rule_name = str(body.get("rule") or "")
                if not rule_name:
                    return self._send_json({"error": "缺少规则名"}, 400)
                export_summary_main()
                res = trigger_rule(rule_name, subject=str(body.get("subject") or "ui"), reason=str(body.get("reason") or "手动触发"))
                return self._send_json(res)

            if path == "/api/import/pdf":
                filename = Path(str(body.get("filename") or "upload.pdf")).name
                b64 = str(body.get("content_base64") or "")
                if not b64 or not filename.lower().endswith(".pdf"):
                    return self._send_json({"error": "请上传有效的 .pdf 文件"}, 400)
                raw = base64.b64decode(b64.split(",")[-1])
                IMPORTS_DIR.mkdir(parents=True, exist_ok=True)
                target = IMPORTS_DIR / filename
                target.write_bytes(raw)
                from importer.fenbi_pdf import import_pdf_to_db

                result = import_pdf_to_db(target, render_visuals=True)
                export_summary_main()
                return self._send_json({"ok": True, **result})

            return self._send_json({"error": f"Unknown POST endpoint: {path}"}, 404)
        finally:
            conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="公考闭环 HTTP 服务")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8788)
    args = parser.parse_args()

    ensure_auth_config()
    conn = connect_db()
    sync_markdown_reviews(conn)
    conn.close()
    export_summary_main()

    server = ThreadingHTTPServer((args.host, args.port), KaogongHandler)
    print(f"公考闭环已启动 -> http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止服务。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
