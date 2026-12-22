#!/usr/bin/env python3
"""「公考闭环」本地 HTTP 服务器（Python 3 标准库，零额外依赖）。

启动：python3 backend/server.py [--port 8788]
"""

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
from backend.autoloop_client import emit_event, get_hub_status, trigger_rule  # noqa: E402
from backend.db import (  # noqa: E402
    ERROR_TAGS,
    MODULES,
    MODULE_TARGETS,
    connect_db,
    get_dashboard_data,
    now_iso,
    row_to_question,
    sm2_next,
    today_str,
    upsert_wrong_question,
)
from scripts.export_summary import main as export_summary_main  # noqa: E402

FRONTEND_DIR = ROOT / "frontend"
IMG_DIR = ROOT / "data" / "question_images"
IMPORTS_DIR = ROOT / "data" / "imports"
REVIEWS_DIR = ROOT / "knowledge" / "reviews"
DAILY_DIR = ROOT / "knowledge" / "daily"


def sync_markdown_reviews(conn) -> None:
    """将 knowledge/reviews 和 knowledge/daily 下 Agent 生成的 Markdown 自动同步到数据库列表。"""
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
               w.error_tag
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
            if r["fenbi_is_correct"] == 1:
                entry["correct"] += 1
            else:
                entry["wrong"] += 1
                entry["wrong_nums"].append(r["q_num"])
                if r["error_tag"]:
                    err_tags[r["error_tag"]] += 1

    modules_out = []
    for m in MODULES:
        if m not in mod_agg:
            continue
        e = mod_agg[m]
        acc = round(e["correct"] * 100.0 / e["answered"], 1) if e["answered"] else 0.0
        target = MODULE_TARGETS.get(m, 75.0)
        modules_out.append({**e, "accuracy": acc, "target": target, "gap": round(acc - target, 1)})

    # 蒙题偏向警报：某一模块中 ≥60% 都选同一个字母且题量≥8
    guess_alerts = []
    if sum(sl_user_dist.values()) >= 8:
        top_opt, top_cnt = sl_user_dist.most_common(1)[0]
        total_sl = sum(sl_user_dist.values())
        if top_cnt / total_sl >= 0.55:
            guess_alerts.append(
                f"数量关系 {total_sl} 题中有 {top_cnt} 题选了 {top_opt}（{top_cnt*100/total_sl:.0f}%），"
                f"疑似严重挤占时间后集中蒙题！建议执行「挑 8 题稳做 + 均匀蒙剩余题」。"
            )

    return {
        "paper": dict(paper),
        "modules": modules_out,
        "correct_dist": dict(sorted(ans_dist.items())),
        "user_dist": dict(sorted(user_dist.items())),
        "quant_user_dist": dict(sorted(sl_user_dist.items())),
        "quant_correct_dist": dict(sorted(sl_correct_dist.items())),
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
        acc = (p["correct_count"] * 100 / p["answered_count"]) if p["answered_count"] else 0
        lines = [
            f"# 试卷复盘：{p['title']}",
            "",
            f"> 生成时间：{now_iso()} ｜ 正确率：{p['correct_count']}/{p['answered_count']}（{acc:.1f}%）",
            "",
            "## 复盘结论",
            f"- 本卷共 {p['question_count']} 题，已作答 {p['answered_count']} 题，答对 {p['correct_count']} 题（**{acc:.1f}%**）。",
        ]
        for alert in data["guess_alerts"]:
            lines.append(f"- **节奏警报**：{alert}")
        lines.extend(["", "| 模块 | 正确/作答 | 正确率 | 目标线 | 差距 | 错题号 |", "|---|---|---|---|---|---|"])
        for m in data["modules"]:
            nums = ",".join(str(x) for x in m["wrong_nums"][:12]) + ("…" if len(m["wrong_nums"]) > 12 else "")
            lines.append(
                f"| {m['module']} | {m['correct']}/{m['answered']} | {m['accuracy']}% | {m['target']}% | {m['gap']:+.1f}% | {nums or '-'} |"
            )
        lines.extend(["", "## 错题归因"])
        for t in data["error_tags"]:
            lines.append(f"- **{t['tag']}**：{t['count']} 题")
        weak_mods = sorted(data["modules"], key=lambda x: x["gap"])[:2]
        lines.extend(["", "## 关联公式"])
        for wm in weak_mods:
            fs = conn.execute(
                "SELECT slug, title, mnemonic FROM formulas WHERE module=? ORDER BY priority DESC LIMIT 2",
                (wm["module"],),
            ).fetchall()
            for f in fs:
                lines.append(f"- `{f['slug']}` **{f['title']}**：{f['mnemonic']}")
        lines.extend(
            [
                "",
                "## 下一步动作",
                f"1. 优先攻克差距最大的 **{weak_mods[0]['module']}**，完成到期错题 SM-2 复习。",
                "2. 资料分析单篇限时 ≤7 分钟，动笔前先写定义式并检查整体口径。",
                "3. 数量关系严格执行 2 分钟止损纪律，挑 8 道套路题 + 均匀蒙剩余题。",
            ]
        )
    else:
        dash = get_dashboard_data(conn)
        ov = dash["overview"]
        fname = f"review-snapshot-{stamp}.md"
        lines = [
            f"# 考公阶段复盘快照（{today_str()}）",
            "",
            f"> 题库：{ov['total_questions']} 题 ｜ 历史正确率：{ov['history_accuracy']}% ｜ 待复习错题：{ov['wrong_due']} 题",
            "",
            "## 复盘结论",
            f"- 当前最薄弱模块为 **{ov['focus_module']}**；累计未掌握错题 {ov['wrong_active']} 道，今日到期 {ov['wrong_due']} 道。",
            f"- 公式库已掌握 {ov['formula_mastered']}/{ov['formula_total']} 张。",
            "",
            "## 错题归因",
        ]
        for t in dash["error_tag_stats"][:6]:
            lines.append(f"- **{t['tag']}**：{t['count']} 题")
        lines.extend(["", "## 关联公式"])
        for f in conn.execute(
            "SELECT slug, title, mnemonic FROM formulas WHERE mastery != 'mastered' ORDER BY priority DESC LIMIT 4"
        ).fetchall():
            lines.append(f"- `{f['slug']}` **{f['title']}**：{f['mnemonic']}")
        lines.extend(
            [
                "",
                "## 下一步动作",
                "1. 先清掉今日到期错题前 10 题（强制先选错误归因再看答案）。",
                "2. 背诵 3 张高优未掌握公式卡，并做 10 道百化分速算热身。",
                f"3. 针对 **{ov['focus_module']}** 做 15 分钟限时专项训练（单题 2 分钟止损）。",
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

    def _send_file(self, path: Path, content_type: str | None = None) -> None:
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

        # 公开登录资源
        if path == "/login":
            return self._send_file(FRONTEND_DIR / "login.html", "text/html")
        if path == "/manifest.json":
            return self._send_file(FRONTEND_DIR / "manifest.json", "application/manifest+json")
        if path == "/static/icon.svg":
            return self._send_file(FRONTEND_DIR / "icon.svg", "image/svg+xml")
        if path == "/logout":
            self.send_response(302)
            self.send_header("Set-Cookie", f"{SESSION_COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax")
            self.send_header("Location", "/login")
            self.end_headers()
            return

        # 其余所有页面/API/图片均受口令保护
        if not self._is_authenticated():
            if path.startswith("/api/"):
                return self._send_json({"error": "未登录，请先访问 /login 登录"}, 401)
            return self._redirect("/login")

        # 静态资源
        if path == "/" or path == "/index.html":
            return self._send_file(FRONTEND_DIR / "index.html", "text/html")
        if path.startswith("/static/"):
            rel = path[len("/static/") :]
            safe = (FRONTEND_DIR / rel).resolve()
            if str(safe).startswith(str(FRONTEND_DIR.resolve())):
                return self._send_file(safe)
            return self._send_json({"error": "Forbidden"}, 403)
        if path.startswith("/images/"):
            rel = path[len("/images/") :]
            safe = (IMG_DIR / rel).resolve()
            if str(safe).startswith(str(IMG_DIR.resolve())):
                return self._send_file(safe, "image/png")
            return self._send_json({"error": "Forbidden"}, 403)
        if path == "/imported/review-2026b-zhejiang.html":
            return self._send_file(IMPORTS_DIR / "review-2026b-zhejiang.html", "text/html")

        # API 路由
        conn = connect_db()
        try:
            if path == "/api/dashboard":
                dash = get_dashboard_data(conn)
                dash["error_tags"] = ERROR_TAGS
                dash["modules"] = MODULES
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

                limit = min(100, max(1, int(q1("limit", "25"))))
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
                           w.id AS wrong_id, w.error_tag, w.user_note, w.status AS wrong_status,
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
                if q1("q"):
                    kw = f"%{q1('q')}%"
                    where.append("(f.title LIKE ? OR f.expression LIKE ? OR f.mnemonic LIKE ? OR f.signal_words LIKE ?)")
                    params.extend([kw, kw, kw, kw])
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
                st = q1("status")
                if st == "due":
                    where.append("w.status != 'mastered' AND w.next_review_date <= ?")
                    params.append(today_str())
                elif st in ("active", "reviewing", "mastered"):
                    where.append("w.status = ?")
                    params.append(st)
                if q1("module"):
                    where.append("q.module = ?")
                    params.append(q1("module"))
                if q1("error_tag"):
                    where.append("w.error_tag = ?")
                    params.append(q1("error_tag"))
                if q1("formula_slug"):
                    where.append("w.formula_slug = ?")
                    params.append(q1("formula_slug"))
                if q1("q"):
                    kw = f"%{q1('q')}%"
                    where.append("(q.stem LIKE ? OR w.user_note LIKE ?)")
                    params.extend([kw, kw])
                limit = min(100, max(1, int(q1("limit", "30"))))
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
                    SELECT w.*, q.q_num, q.module, q.stem, q.options_json, q.correct_answer,
                           q.image_path, q.has_visual, q.page_num, q.explanation,
                           p.short_title AS paper_title, p.title AS paper_full_title,
                           f.title AS formula_title, f.expression AS formula_expr, f.mnemonic AS formula_mnemonic
                    FROM wrong_questions w
                    JOIN questions q ON q.id = w.question_id
                    JOIN papers p ON p.id = q.paper_id
                    LEFT JOIN formulas f ON f.slug = w.formula_slug
                    WHERE {sql_where}
                    ORDER BY
                        CASE WHEN w.next_review_date <= ? AND w.status != 'mastered' THEN 0 ELSE 1 END,
                        w.wrong_count DESC, w.next_review_date ASC, w.id DESC
                    LIMIT ? OFFSET ?
                    """,
                    [*params, today_str(), limit, offset],
                ).fetchall()
                items = []
                for r in rows:
                    d = dict(r)
                    try:
                        d["options"] = json.loads(d.pop("options_json") or "{}")
                    except Exception:
                        d["options"] = {}
                    items.append(d)
                return self._send_json({"total": total, "items": items, "error_tags": ERROR_TAGS})

            if path == "/api/wrong/export":
                rows = conn.execute(
                    """
                    SELECT q.module, q.q_num, q.stem, q.correct_answer, w.last_user_answer,
                           w.error_tag, w.user_note, w.wrong_count, p.short_title
                    FROM wrong_questions w
                    JOIN questions q ON q.id = w.question_id
                    JOIN papers p ON p.id = q.paper_id
                    WHERE w.status != 'mastered'
                    ORDER BY q.module, w.wrong_count DESC
                    LIMIT 120
                    """
                ).fetchall()
                out = ["# 考公错题集导出", "", f"> 导出时间：{now_iso()} ｜ 共 {len(rows)} 题", ""]
                for i, r in enumerate(rows, 1):
                    out.append(f"### {i}. [{r['module']}] {r['short_title']} #{r['q_num']} · {r['error_tag']}")
                    out.append(r["stem"].replace("\n", "\n> "))
                    out.append(f"- 你的答案：{r['last_user_answer'] or '无'} ｜ 正确答案：**{r['correct_answer']}** ｜ 错 {r['wrong_count']} 次")
                    if r["user_note"]:
                        out.append(f"- 笔记：{r['user_note']}")
                    out.append("")
                data = "\n".join(out).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/markdown; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="kaogong-wrong-questions.md"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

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
            return self._send_json({"error": "未登录，请先访问 /login 登录"}, 401)

        conn = connect_db()
        try:
            # 作答提交（练习模式）
            m = re.match(r"^/api/questions/(\d+)/attempt$", path)
            if m:
                qid = int(m.group(1))
                qrow = conn.execute("SELECT * FROM questions WHERE id = ?", (qid,)).fetchone()
                if not qrow:
                    return self._send_json({"error": "题目不存在"}, 404)
                user_ans = str(body.get("user_answer") or "").strip().upper()
                duration = int(body.get("duration_sec") or 0)
                manual_result = body.get("manual_correct")  # True/False for no-key collection questions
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
                    (qid, user_ans, is_ok, duration, str(body.get("mode") or "practice"), now_iso()),
                )
                wrong_id = None
                if is_ok == 0:
                    wrong_id = upsert_wrong_question(
                        conn,
                        qid,
                        user_answer=user_ans,
                        error_tag=body.get("error_tag"),
                        due_today=True,
                    )
                conn.commit()
                return self._send_json(
                    {
                        "ok": True,
                        "is_correct": is_ok,
                        "correct_answer": correct_ans,
                        "wrong_id": wrong_id,
                    }
                )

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

            # 错题 SM-2 复习打分
            m = re.match(r"^/api/wrong/(\d+)/review$", path)
            if m:
                wid = int(m.group(1))
                row = conn.execute("SELECT * FROM wrong_questions WHERE id = ?", (wid,)).fetchone()
                if not row:
                    return self._send_json({"error": "错题不存在"}, 404)
                quality = int(body.get("quality", 3))
                ef, interval, reps, next_date, status = sm2_next(
                    row["ease_factor"], row["interval_days"], row["repetitions"], quality
                )
                conn.execute(
                    """
                    UPDATE wrong_questions
                    SET ease_factor=?, interval_days=?, repetitions=?,
                        next_review_date=?, status=?, last_reviewed_at=?
                    WHERE id=?
                    """,
                    (ef, interval, reps, next_date, status, now_iso(), wid),
                )
                conn.execute(
                    "INSERT INTO practice_attempts (question_id, user_answer, is_correct, mode, created_at) VALUES (?, '', ?, 'wrong_review', ?)",
                    (row["question_id"], 1 if quality >= 3 else 0, now_iso()),
                )
                conn.commit()
                return self._send_json(
                    {
                        "ok": True,
                        "status": status,
                        "interval_days": interval,
                        "next_review_date": next_date,
                        "repetitions": reps,
                    }
                )

            # 更新错题归因 / 笔记 / 关联公式
            m = re.match(r"^/api/wrong/(\d+)/update$", path)
            if m:
                wid = int(m.group(1))
                fields = []
                params = []
                for col in ("error_tag", "user_note", "formula_slug", "status"):
                    if col in body:
                        fields.append(f"{col} = ?")
                        params.append(str(body[col]))
                if fields:
                    params.append(wid)
                    conn.execute(f"UPDATE wrong_questions SET {', '.join(fields)} WHERE id = ?", params)
                    conn.commit()
                return self._send_json({"ok": True})

            # 公式卡掌握度 / 新增自定义公式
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
                    return self._send_json({"error": "标题与公式内容不能为空"}, 400)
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

            # 生成本地结构化复盘报告（可选同步触发 agent-autoloop）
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
                        summary=f"请深化考公复盘报告：{out_path.name}",
                        detail=f"待核验文件：{out_path.relative_to(ROOT).as_posix()}；请读取 data/autoloop_summary.json 给出更锐利的错因诊断与 3 条明日训练动作。",
                    )
                return self._send_json({"ok": True, "file": out_path.name, "content_md": md, "autoloop": agent_res})

            # 一键触发 agent-autoloop 任务
            if path == "/api/autoloop/emit":
                etype = str(body.get("type") or "kaogong.daily_brief")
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

            # 上传新粉笔 PDF（Base64）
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

    # 启动时确保认证配置就绪，并同步一次摘要与复盘文档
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
