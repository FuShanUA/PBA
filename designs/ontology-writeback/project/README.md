# 本体构建与管理平台原型（中英文双语版）

更新时间：2026-12-14（Asia/Shanghai）

## 1. 架构概览

画布根目录：`/Users/shanfu/cc/Projects/palantir-blog-archive/designs/ontology-writeback`

参考 Palantir Foundry Ontology Manager 的信息架构与核心机制，重构为 9 块标准画板（3×3），并通过共享上传脚本资产 (`om_bundle.js`) 实现：

1. **全局场景同步切换**（`localStorage` `om_global_scenario` + `storage` 事件 + Tweaks `scenario`）：`grid`（电网调度本体）、`water`（污水厂调控本体）、`auto`（汽车焊装本体）、`aero`（飞机总装本体）。
2. **全局中英文隔离切换**（`localStorage` `om_global_lang` + `storage` 事件 + Tweaks `lang`）：
   - **中文版（默认 `zh`）**：所有导航、标签、表头、按钮、状态标签与正文均使用纯中文，仅在显示接口/字段英文标识（如 `feeder_id`、`switchFeederSupplyMode`）及必要技术缩写（`OSv2`、`Webhook`、`UTC`、`P95`、`ACID`、`DAG`）时保留英文。
   - **英文版（`en`）**：完整的英文 Ontology Manager 界面与全量英文业务数据。

## 2. 校验与打开命令

```bash
node /Users/shanfu/.agents/skills/claude-design/scripts/artifact.mjs check /Users/shanfu/cc/Projects/palantir-blog-archive/designs/ontology-writeback
node /Users/shanfu/.agents/skills/claude-design/scripts/artifact.mjs open /Users/shanfu/cc/Projects/palantir-blog-archive/designs/ontology-writeback
```
