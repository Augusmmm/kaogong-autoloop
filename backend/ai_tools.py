"""公考闭环 AI 工具层：浙江省考 A 类申论采分点批改 + 粉笔错题截图多模态 OCR 归因。

密钥仅从本机私有环境文件读取（~/.agent-autoloop/gpt-advisor.env / bailian.env），绝不硬编码。
"""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from backend.db import ERROR_TREE, XINGCE_MODULES

DEFAULT_GPT_ENV = Path.home() / ".agent-autoloop" / "gpt-advisor.env"
DEFAULT_BAILIAN_ENV = Path.home() / ".agent-autoloop" / "bailian.env"


def _read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    try:
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return values


def _extract_json_block(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
    if m:
        raw = m.group(1)
    else:
        start = raw.find("{")
        end = raw.rfind("}")
        if start >= 0 and end > start:
            raw = raw[start : end + 1]
    return json.loads(raw)


def _call_chat_completion(
    *,
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    timeout: float = 75.0,
) -> str:
    payload = json.dumps(
        {
            "model": model,
            "messages": messages,
            "temperature": 0.2,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/chat/completions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "KaogongAutoloop/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError("模型未返回 choices")
    msg = choices[0].get("message") or {}
    content = msg.get("content")
    if isinstance(content, list):
        return "\n".join(str(p.get("text") or "") for p in content if isinstance(p, dict)).strip()
    return str(content or "").strip()


def _image_to_data_url(image_path: Path) -> str:
    mime, _ = mimetypes.guess_type(str(image_path))
    if not mime or not mime.startswith("image/"):
        mime = "image/png"
    b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def grade_shenlun(
    *,
    question_title: str,
    question_type: str = "归纳概括",
    max_score: float = 20.0,
    material_excerpt: str = "",
    ref_points: str = "",
    user_answer: str = "",
    image_data_url: str = "",
) -> dict[str, Any]:
    """按浙江省考 A 类申论阅卷标准逐条核对采分点、漏掉关键词并给出规范词改写。"""
    gpt_env = _read_env_file(DEFAULT_GPT_ENV)
    bailian_env = _read_env_file(DEFAULT_BAILIAN_ENV)

    sys_prompt = (
        "你是浙江省公务员考试（A 类综合管理）资深申论阅卷专家。\n"
        "请严格对照浙江省考 A 类按点给分、重视基层治理规范表述与总分结构的标准进行批改。\n"
        "必须只输出一个合法 JSON 对象（不要额外解释），格式如下：\n"
        "{\n"
        '  "score": 14.5,\n'
        '  "max_score": 20,\n'
        '  "ocr_text": "如果上传了手写图，这里放完整转写文本；否则空字符串",\n'
        '  "points_hit": [{"point": "已命中的采分点", "score_got": 3, "comment": "简评"}],\n'
        '  "points_missed": [{"point": "漏掉或表达不准的采分点", "score_lost": 2, "fix": "如何补写"}],\n'
        '  "missing_keywords": ["漏掉的高频采分关键词1", "关键词2"],\n'
        '  "formal_rewrites": [{"before": "口语化原句", "after": "申论规范公文改写"}],\n'
        '  "overall_advice": "1-2句最关键的提分建议"\n'
        "}"
    )

    user_text = (
        f"【题型】{question_type}（满分 {max_score} 分）\n"
        f"【题目】{question_title or '浙江省考 A 类申论作答'}\n"
        + (f"【材料节选】\n{material_excerpt[:2500]}\n" if material_excerpt else "")
        + (f"【参考要点/标准答案】\n{ref_points[:2000]}\n" if ref_points else "")
        + (f"【考生作答】\n{user_answer[:4000]}\n" if user_answer else "【考生作答】见附图中手写/截图作答，请先完整识别文字再批改。\n")
    )

    if image_data_url:
        api_key = gpt_env.get("GPT_ADVISOR_API_KEY") or os.environ.get("GPT_ADVISOR_API_KEY") or ""
        base_url = gpt_env.get("GPT_ADVISOR_BASE_URL") or "https://apic1.ohmycdn.com/v1"
        if not api_key:
            raise RuntimeError("未配置多模态密钥（~/.agent-autoloop/gpt-advisor.env）")
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": sys_prompt},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_text},
                    {"type": "image_url", "image_url": {"url": image_data_url}},
                ],
            },
        ]
        raw = _call_chat_completion(
            base_url=base_url,
            api_key=api_key,
            model="google/gemini-3.1-pro-preview",
            messages=messages,
        )
    else:
        # 文本批改优先用百炼套餐（零额外花费），失败回退 OhMyGPT Gemini
        b_key = bailian_env.get("BAILIAN_API_KEY") or os.environ.get("BAILIAN_API_KEY") or ""
        messages = [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_text},
        ]
        raw = ""
        if b_key:
            try:
                raw = _call_chat_completion(
                    base_url="https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
                    api_key=b_key,
                    model="deepseek-v4.1-flash-1214",
                    messages=messages,
                )
            except Exception:
                raw = ""
        if not raw:
            api_key = gpt_env.get("GPT_ADVISOR_API_KEY") or os.environ.get("GPT_ADVISOR_API_KEY") or ""
            base_url = gpt_env.get("GPT_ADVISOR_BASE_URL") or "https://apic1.ohmycdn.com/v1"
            if not api_key:
                raise RuntimeError("未配置 AI 批改密钥（bailian.env / gpt-advisor.env）")
            raw = _call_chat_completion(
                base_url=base_url,
                api_key=api_key,
                model="google/gemini-3.1-pro-preview",
                messages=messages,
            )

    parsed = _extract_json_block(raw)
    parsed["max_score"] = float(parsed.get("max_score") or max_score)
    try:
        parsed["score"] = float(parsed.get("score") or 0.0)
    except (TypeError, ValueError):
        parsed["score"] = 0.0
    for k in ("points_hit", "points_missed", "missing_keywords", "formal_rewrites"):
        if not isinstance(parsed.get(k), list):
            parsed[k] = []
    parsed["overall_advice"] = str(parsed.get("overall_advice") or "").strip()
    parsed["ocr_text"] = str(parsed.get("ocr_text") or "").strip()
    return parsed


def ocr_fenbi_wrong_question(
    *,
    image_path: Path | None = None,
    image_data_url: str = "",
    hint_text: str = "",
) -> dict[str, Any]:
    """用多模态视觉模型识别粉笔错题截图并输出结构化错题与两级归因。"""
    gpt_env = _read_env_file(DEFAULT_GPT_ENV)
    api_key = gpt_env.get("GPT_ADVISOR_API_KEY") or os.environ.get("GPT_ADVISOR_API_KEY") or ""
    base_url = gpt_env.get("GPT_ADVISOR_BASE_URL") or "https://apic1.ohmycdn.com/v1"
    if not api_key:
        raise RuntimeError("未配置多模态识别密钥（~/.agent-autoloop/gpt-advisor.env）")

    data_url = image_data_url or (_image_to_data_url(image_path) if image_path else "")
    if not data_url:
        raise ValueError("缺少错题图片")

    tree_desc = json.dumps(ERROR_TREE, ensure_ascii=False)
    mods_desc = "、".join(XINGCE_MODULES)
    sys_prompt = (
        "你是浙江省考 A 类行测错题整理专家。请精准识别这张粉笔/公考错题截图里的题干、选项、正确答案、考生错选答案与解析，"
        "并给出两级错因分类和一条可直接背诵的触发口诀。\n"
        f"module 必须从以下 6 个中选择：{mods_desc}。\n"
        f"error_category 和 error_tag 必须严格匹配以下映射表：{tree_desc}\n"
        "必须只输出合法 JSON 对象：\n"
        "{\n"
        '  "is_question": true,\n'
        '  "module": "资料分析",\n'
        '  "stem": "完整题干（含关键数据）",\n'
        '  "options": {"A": "...", "B": "...", "C": "...", "D": "..."},\n'
        '  "correct_answer": "C",\n'
        '  "user_answer": "B",\n'
        '  "explanation": "简洁核心解析（1-3句）",\n'
        '  "error_category": "知识",\n'
        '  "error_tag": "公式盲区",\n'
        '  "trigger_rule": "下次看到___就___",\n'
        '  "user_note": "易错点一句话提醒"\n'
        "}"
    )

    user_parts: list[dict[str, Any]] = [
        {"type": "text", "text": f"请识别这张错题截图并输出 JSON。{('补充说明：' + hint_text) if hint_text else ''}"},
        {"type": "image_url", "image_url": {"url": data_url}},
    ]
    raw = _call_chat_completion(
        base_url=base_url,
        api_key=api_key,
        model="google/gemini-3.1-pro-preview",
        messages=[
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_parts},
        ],
    )
    parsed = _extract_json_block(raw)
    if parsed.get("module") not in XINGCE_MODULES:
        parsed["module"] = "判断推理"
    if not isinstance(parsed.get("options"), dict):
        parsed["options"] = {}
    return parsed
