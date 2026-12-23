# 长期决策记录（Decisions）

> 只记录本人确认或明确授权的长期偏好；一次性选择不要写这里。

- [2026-12-23] [考试目标] 目标切换为 **浙江省考 A 类（综合管理）**；行测与申论知识点按 A 类口径整理。
- [2026-12-23] [定位边界] **刷题仍在粉笔 App/网页完成**；本软件**不安排每日学习计划或打卡任务**，聚焦：**错题归档与两级错因诊断、知识点/公式/易混辨析整理、单卷与跨卷 ROI 复盘、触发口诀沉淀**。
- [2026-12-22] [部署] Mac 作为唯一数据源常驻（`com.eugin.kaogong-autoloop` + `com.eugin.cloudflared-kaogong`），通过 **`https://kaogong.eugin.dpdns.org`** + **Cloudflare Access（Only Me）** 单层邮箱验证码访问；Windows/手机直接固定为 PWA 桌面应用，停用 `Windows 同步公考闭环`。
- [2026-12-22] [备份与缓存] PWA Service Worker（`sw.js`）一律采用 Network-First（绝不缓存 Cloudflare Access 跳转）；SQLite 每日 03:00 自动在线热备份（保留 30 份）。
- [2026-12-22] [集成] 通过 `agent-autoloop` 官方只读 HTTP API 与 `emit` / `run` 协作；严禁直接读取 `hub.db`。
