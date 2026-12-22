"""agent-autoloop 官方只读 API + CLI emit 协作客户端。

约束：
- 严禁直接打开 ~/.agent-autoloop/hub.db
- 仅 server 端读取 ~/.agent-autoloop/config.json 中的 owner key，绝不向浏览器暴露密钥
- 触发事件通过 `agent-autoloop emit` 或 `agent-autoloop run`（复用已有 local 来源密钥）
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

AUTOLOOP_HOME = Path.home() / ".agent-autoloop"
CONFIG_PATH = AUTOLOOP_HOME / "config.json"


def _find_cli() -> str:
    for candidate in (
        str(Path.home() / ".local" / "bin" / "agent-autoloop"),
        shutil.which("agent-autoloop") or "",
    ):
        if candidate and Path(candidate).exists():
            return candidate
    return "agent-autoloop"


def _load_config() -> dict[str, Any]:
    if not CONFIG_PATH.is_file():
        return {}
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _get_json(url: str, key: str, timeout: float = 3.0) -> dict[str, Any] | list[Any] | None:
    req = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def get_hub_status() -> dict[str, Any]:
    """返回脱敏后的 agent-autoloop 在线状态、近期轮次、等待卡片与定时任务。"""
    cfg = _load_config()
    hub_url = str(cfg.get("url") or "http://127.0.0.1:3350").rstrip("/")
    owner_key = str(cfg.get("owner") or "")
    if not owner_key:
        return {"online": False, "reason": "未找到 ~/.agent-autoloop/config.json", "runs": [], "cards": [], "schedules": []}

    state = _get_json(f"{hub_url}/v1/state", owner_key, timeout=2.5)
    if not isinstance(state, dict):
        return {"online": False, "reason": f"无法连接中台 {hub_url}", "runs": [], "cards": [], "schedules": []}

    runs_raw = state.get("runs") or state.get("recentRuns") or state.get("recent") or []
    if not runs_raw:
        fetched = _get_json(f"{hub_url}/v1/runs", owner_key, timeout=2.5)
        if isinstance(fetched, list):
            runs_raw = fetched
        elif isinstance(fetched, dict):
            runs_raw = fetched.get("runs") or fetched.get("items") or []

    cards_raw = state.get("cards") or state.get("waiting") or []
    workers_raw = state.get("agents") or state.get("online") or []
    schedules_raw = state.get("schedules") or state.get("crons") or state.get("tasks") or []

    def norm_run(r: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": r.get("id") or r.get("run"),
            "rule": r.get("rule") or r.get("name") or "",
            "status": r.get("status") or r.get("state") or "",
            "agent": r.get("agent") or r.get("to") or "",
            "summary": str(r.get("summary") or r.get("result") or "")[:140],
            "started_at": r.get("startedAt") or r.get("started_at") or r.get("at") or "",
        }

    def norm_card(c: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": c.get("id"),
            "title": c.get("title") or "",
            "text": str(c.get("text") or "")[:200],
            "status": c.get("status") or "open",
            "rule": c.get("rule") or "",
            "options": c.get("options") or [],
        }

    def norm_sched(s: dict[str, Any]) -> dict[str, Any]:
        return {
            "name": s.get("name") or s.get("rule") or "",
            "cron": s.get("cron") or s.get("when") or "",
            "next": s.get("next") or s.get("nextAt") or "",
        }

    runs = [norm_run(r) for r in runs_raw[:12] if isinstance(r, dict)]
    cards = [norm_card(c) for c in cards_raw[:10] if isinstance(c, dict)]
    schedules = [norm_sched(s) for s in schedules_raw[:12] if isinstance(s, dict)]

    kaogong_runs = [r for r in runs if "考公" in str(r["rule"])]
    return {
        "online": True,
        "hub_url": hub_url,
        "worker_count": len(workers_raw) if isinstance(workers_raw, list) else 0,
        "waiting_count": len([c for c in cards if c["status"] == "open"]),
        "runs": runs[:8],
        "kaogong_runs": kaogong_runs[:6],
        "cards": cards[:5],
        "schedules": schedules,
    }


def emit_event(
    event_type: str,
    subject: str = "kaogong",
    summary: str = "",
    detail: str = "",
    link: str = "http://127.0.0.1:8788",
) -> dict[str, Any]:
    """调用官方 CLI `agent-autoloop emit` 投递事件（复用 local 密钥）。"""
    cli = _find_cli()
    env = os.environ.copy()
    env["PATH"] = f"{Path.home() / '.local' / 'bin'}:{env.get('PATH', '')}"
    cmd = [cli, "emit", event_type, "--subject", subject[:120]]
    if summary:
        cmd.extend(["--summary", summary[:240]])
    if detail:
        cmd.extend(["--detail", detail[:1800]])
    if link:
        cmd.extend(["--link", link])
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15, env=env)
        return {
            "ok": proc.returncode == 0,
            "stdout": (proc.stdout or "").strip(),
            "stderr": (proc.stderr or "").strip(),
        }
    except Exception as e:
        return {"ok": False, "stdout": "", "stderr": str(e)}


def trigger_rule(rule_name: str, subject: str = "manual", reason: str = "") -> dict[str, Any]:
    """调用官方 CLI `agent-autoloop run <规则>` 立即执行一轮。"""
    cli = _find_cli()
    env = os.environ.copy()
    env["PATH"] = f"{Path.home() / '.local' / 'bin'}:{env.get('PATH', '')}"
    cmd = [cli, "run", rule_name, "--subject", subject[:120]]
    if reason:
        cmd.extend(["--reason", reason[:200]])
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15, env=env)
        return {
            "ok": proc.returncode == 0,
            "stdout": (proc.stdout or "").strip(),
            "stderr": (proc.stderr or "").strip(),
        }
    except Exception as e:
        return {"ok": False, "stdout": "", "stderr": str(e)}
