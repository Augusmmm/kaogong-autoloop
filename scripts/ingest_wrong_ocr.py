#!/usr/bin/env python3
"""将飞书发来的粉笔错题截图（OCR）或口述错题（文本/语音）自动归因并写入 kaogong.db。"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.ai_tools import (  # noqa: E402
    DEFAULT_BAILIAN_ENV,
    DEFAULT_GPT_ENV,
    _call_chat_completion,
    _extract_json_block,
    _read_env_file,
    ocr_fenbi_wrong_question,
)
from backend.db import ERROR_TREE, XINGCE_MODULES, connect_db, ingest_external_wrong_question  # noqa: E402
from scripts.export_summary import main as export_summary_main  # noqa: E402


def _parse_text_wrong_note(note_text: str) -> dict:
    tree_desc = json.dumps(ERROR_TREE, ensure_ascii=False)
    mods_desc = "、".join(XINGCE_MODULES)
    sys_prompt = (
        "你是浙江省考 A 类行测错题整理专家。把用户口述或文字记录的错题整理为结构化 JSON。\n"
        f"module 必须从以下 6 个中选择：{mods_desc}。\n"
        f"error_category 和 error_tag 必须严格匹配：{tree_desc}\n"
        '仅输出 JSON：{"module":"...","stem":"...","correct_answer":"","user_answer":"","explanation":"...","error_category":"...","error_tag":"...","trigger_rule":"下次看到___就___","user_note":"..."}'
    )
    b_env = _read_env_file(DEFAULT_BAILIAN_ENV)
    g_env = _read_env_file(DEFAULT_GPT_ENV)
    raw = ""
    b_key = b_env.get("BAILIAN_API_KEY") or os.environ.get("BAILIAN_API_KEY") or ""
    msgs = [{"role": "system", "content": sys_prompt}, {"role": "user", "content": note_text}]
    if b_key:
        try:
            raw = _call_chat_completion(
                base_url="https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
                api_key=b_key,
                model="deepseek-v4.1-flash-1214",
                messages=msgs,
                timeout=30.0,
            )
        except Exception:
            raw = ""
    if not raw:
        g_key = g_env.get("GPT_ADVISOR_API_KEY") or os.environ.get("GPT_ADVISOR_API_KEY") or ""
        g_url = g_env.get("GPT_ADVISOR_BASE_URL") or "https://apic1.ohmycdn.com/v1"
        if g_key:
            try:
                raw = _call_chat_completion(
                    base_url=g_url,
                    api_key=g_key,
                    model="google/gemini-3.1-pro-preview",
                    messages=msgs,
                    timeout=30.0,
                )
            except Exception:
                raw = ""
    if raw:
        try:
            return _extract_json_block(raw)
        except Exception:
            pass
    return {
        "module": "判断推理",
        "stem": note_text,
        "error_category": "待归因",
        "error_tag": "待归因",
        "trigger_rule": "",
        "user_note": note_text,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="粉笔截图 OCR / 口述错题入库 kaogong.db")
    parser.add_argument("--image", type=Path, default=None)
    parser.add_argument("--voice-text", default="")
    parser.add_argument("--hint", default="")
    args = parser.parse_args()

    saved_rel_img = ""
    if args.image:
        if not args.image.is_file():
            print(json.dumps({"ok": False, "error": f"找不到图片：{args.image}"}, ensure_ascii=False))
            return 1
        parsed = ocr_fenbi_wrong_question(image_path=args.image, hint_text=args.hint)
        if not parsed.get("stem"):
            print(json.dumps({"ok": False, "error": "图片中未识别到清晰的题目文本"}, ensure_ascii=False))
            return 1
        img_dir = ROOT / "data" / "question_images"
        img_dir.mkdir(parents=True, exist_ok=True)
        ext = args.image.suffix.lower() if args.image.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") else ".png"
        fname = f"feishu_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}{ext}"
        shutil.copy2(args.image, img_dir / fname)
        saved_rel_img = fname
    elif args.voice_text.strip():
        parsed = _parse_text_wrong_note(args.voice_text.strip())
    else:
        print(json.dumps({"ok": False, "error": "请提供 --image 或 --voice-text"}, ensure_ascii=False))
        return 2

    conn = connect_db()
    try:
        res = ingest_external_wrong_question(
            conn,
            module=str(parsed.get("module") or "判断推理"),
            stem=str(parsed.get("stem") or args.voice_text or ""),
            options=parsed.get("options") if isinstance(parsed.get("options"), dict) else {},
            correct_answer=str(parsed.get("correct_answer") or ""),
            user_answer=str(parsed.get("user_answer") or ""),
            explanation=str(parsed.get("explanation") or ""),
            error_category=str(parsed.get("error_category") or ""),
            error_tag=str(parsed.get("error_tag") or ""),
            trigger_rule=str(parsed.get("trigger_rule") or ""),
            user_note=str(parsed.get("user_note") or ""),
            image_path=saved_rel_img,
        )
    finally:
        conn.close()

    try:
        export_summary_main()
    except Exception:
        pass

    print(
        json.dumps(
            {
                "ok": True,
                **res,
                "stem": str(parsed.get("stem") or "")[:240],
                "correct_answer": str(parsed.get("correct_answer") or ""),
                "user_answer": str(parsed.get("user_answer") or ""),
                "explanation": str(parsed.get("explanation") or "")[:280],
                "trigger_rule": str(parsed.get("trigger_rule") or ""),
                "user_note": str(parsed.get("user_note") or ""),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
