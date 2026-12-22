# 公考闭环（Kaogong Autoloop）

基于本机 `agent-autoloop` 构建的个人考公学习软件，直接复用你在 `~/Downloads` 中的**粉笔导出 PDF 题库**，打通：

**基本公式速记 → 粉笔刷题（2 分钟止损计时） → SM-2 错题集 → 试卷/错题复盘 → agent-autoloop 自动定时复查与飞书提醒**

## 启动方式

```bash
bash /Users/eugin/.gemini/antigravity/scratch/kaogong-autoloop/scripts/start.sh
```

打开浏览器访问：`http://127.0.0.1:8788`

## 常用脚本

- 重新导入粉笔题库：`python3 importer/import_all.py`
- 导出精简摘要快照：`python3 scripts/export_summary.py`
- 运行确定性核验器：`python3 scripts/verify_kaogong.py`
- 运行单元测试：`python3 -m unittest discover -s tests -v`

## 与 `agent-autoloop` 的协作边界

- 状态读取走官方只读 HTTP API（`GET /v1/state`、`GET /v1/runs`），绝不直读 `hub.db`。
- 事件触发复用本机已有 `local` 来源密钥（`agent-autoloop emit` / `run`），不新增密钥。
- 生成的复盘报告写入 `knowledge/reviews/`，由 `kaogong-verifier`（零 LLM）校验四个必填小节：`复盘结论 / 错题归因 / 关联公式 / 下一步动作`。
