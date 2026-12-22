#!/usr/bin/env python3
"""考公复盘产物确定性核验器（零 LLM：SHA-256 + 必填小节检查）。"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
REQUIRED_SECTIONS = ("复盘结论", "错题归因", "关联公式", "下一步动作")
EXCLUDED_DIRS = {".git", "__pycache__", "data", "node_modules"}


def snapshot_hash(root: Path) -> tuple[str, int]:
    root = root.resolve()
    h = hashlib.sha256()
    count = 0
    if not root.exists():
        return f"sha256:{h.hexdigest()}", 0
    files = sorted(
        p
        for p in root.rglob("*")
        if p.is_file()
        and p.suffix.lower() in {".md", ".txt"}
        and not any(part in EXCLUDED_DIRS or part.startswith(".") for part in p.relative_to(root).parts)
    )
    for p in files:
        rel = p.relative_to(root).as_posix()
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(hashlib.sha256(p.read_bytes()).digest())
        h.update(b"\n")
        count += 1
    return f"sha256:{h.hexdigest()}", count


def check_review_file(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"verdict": "FAIL", "path": str(path), "missing": list(REQUIRED_SECTIONS), "reason": "文件不存在"}
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    if len(text) < 80:
        return {"verdict": "FAIL", "path": str(path), "missing": [], "reason": "内容过短（<80 字）"}
    headings = [ln.strip() for ln in text.splitlines() if ln.strip().startswith("#")]
    missing = [sec for sec in REQUIRED_SECTIONS if not any(sec in h for h in headings)]
    sha = f"sha256:{hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]}"
    if missing:
        return {"verdict": "FAIL", "path": str(path), "missing": missing, "sha": sha, "reason": f"缺少小节: {'、'.join(missing)}"}
    return {"verdict": "PASS", "path": str(path), "missing": [], "sha": sha, "chars": len(text)}


def find_latest_review() -> Path | None:
    candidates = []
    for sub in (REPO_ROOT / "knowledge" / "reviews", REPO_ROOT / "knowledge" / "daily"):
        if sub.exists():
            candidates.extend(sub.glob("*.md"))
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def main() -> int:
    parser = argparse.ArgumentParser(description="核验考公复盘 Markdown 产出")
    parser.add_argument("--file", type=Path, help="指定待核验文件路径")
    parser.add_argument("--context", type=Path, help="agent-autoloop 上下文 JSON 文件")
    args = parser.parse_args()

    target = args.file
    if not target and args.context and args.context.is_file():
        try:
            ctx = json.loads(args.context.read_text(encoding="utf-8"))
            detail = str(ctx.get("event", {}).get("detail") or "")
            for token in detail.split():
                if token.endswith(".md"):
                    p = Path(token)
                    if not p.is_absolute():
                        p = REPO_ROOT / p
                    if p.is_file():
                        target = p
                        break
        except Exception:
            pass

    if not target:
        target = find_latest_review()

    if not target:
        sha, cnt = snapshot_hash(REPO_ROOT / "knowledge")
        print(f"核验通过（暂无待审复盘文件，知识库快照 {sha[:23]}…，共 {cnt} 份文档）")
        return 0

    res = check_review_file(target)
    if res["verdict"] == "PASS":
        print(f"PASS · {target.name}（{res['chars']} 字 · {res['sha']}）结构完整：{' / '.join(REQUIRED_SECTIONS)}")
        return 0
    print(f"FAIL · {target.name} · {res['reason']}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
