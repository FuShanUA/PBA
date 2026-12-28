# 本体平台 POC 原型 · 交接文档

日期：2026-12-14（Asia/Shanghai）
工作目录：`/Users/shanfu/cc/Projects/palantir-blog-archive`
画布根目录：`designs/ontology-writeback/`

## 1. 任务与当前状态

目标：用 claude-design（baoyu-design 技能包里的 Design canvas 技能）做一套“本体构建与管理平台”的 Mockup，重点展示本体的 Action 与写回闭环，兼顾业务规则和狭义静态本体。

当前落盘状态：

- `project/canvas.json` 已写好，规划了 7 块 artboard，标题为“本体平台 POC 原型 · Action 与写回”。
- 没有任何 `.dc.html` artboard 文件被写出来。这是上一轮的问题：研究、规划、重写索引花了很多时间，但没有产出第一块 artboard。
- `/tmp/dtxt.py` 是一个临时文档提取脚本（从 Palantir 归档 HTML 提取正文），可复用。

## 2. 最新要求（必须遵守）

用户在 2026-12-14 明确要求：

1. 参考 Excel 评分表，但把专业内容剥离和抽象。不要把界面和“水务/污水处理厂”强耦合。
2. 水务可以作为其中一个举例，但还要出现电网、电厂、飞机制造、汽车制造等场景。
3. 整体要显得是通用本体平台，不是专门给水务做的。

具体做法：

- 平台本身的 UI 词汇保持通用：对象类型、属性、链接、规则、Action、写回、版本、审计、权限。
- 行业内容只出现在数据层：对象类型名、Action 名、规则名、参数名、示例数据。
- 7 块 artboard 的行业举例要轮换分配，见第 6 节。
- 顶栏放一个工作区/行业选择器（例如“电网调度 / 污水厂调控 / 总装制造”），用这一个控件表达多行业通用性，不需要为每个行业单独做 artboard。

## 3. 素材与读取方式

### 3.1 Palantir Foundry 文档归档

位置：`content/docs/`，约 10870 个 HTML 页面。不要整页读取大文件。

提取脚本（已存在）：

```bash
cd /tmp && python3 dtxt.py <slug> [--zh] [--max N]
```

slug 是 `content/docs/` 下的目录名。例如：

```bash
cd /tmp && python3 dtxt.py foundry-action-types-overview foundry-object-edits-how-edits-applied --max 5000
```

上一轮已读过的关键文档（新会话不必重读，机制已蒸馏在第 4 节；如需原文再按 slug 读）：

- `foundry-object-edits-overview`
- `foundry-object-edits-how-edits-applied`
- `foundry-object-edits-materializations`
- `foundry-object-edits-permission-checks`
- `foundry-object-edits-user-edit-history`
- `foundry-object-edits-schema-migrations`
- `foundry-action-types-overview`
- `foundry-action-types-rules`
- `foundry-action-types-submission-criteria`
- `foundry-action-types-side-effects-overview`
- `foundry-action-types-webhooks`
- `foundry-action-types-action-log`
- `foundry-action-types-action-reverts`
- `foundry-action-types-consistency-guarantees`
- `foundry-action-types-inline-edits`
- `foundry-action-types-permissions`
- `foundry-action-types-read-write-authorizations`
- `foundry-action-types-function-actions-overview`
- `foundry-functions-edits-overview`
- `foundry-action-types-scale-property-limits`
- `foundry-action-types-test-run`
- `foundry-action-types-branching-action-types`
- `foundry-action-types-actions-on-interfaces`
- `foundry-ontology-overview-ontology-scenario`
- `foundry-ontology-temporary-scenario`
- `foundry-ontology-persisted-scenario`
- `foundry-ontologies-review-ontology-proposals`
- `foundry-workshop-scenarios-apply`
- `foundry-object-link-types-allow-editing`
- `foundry-object-link-types-edit-only-properties`
- `foundry-action-types-trigger-schedule-build`
- `foundry-sap-oauth2-writeback`
- `foundry-aip-evals-ontology-edits`
- `foundry-aip-agent-stack`
- `foundry-automate-effect-actions`
- `foundry-forms-overview`
- 博客：`articles/connecting-agents-to-decisions-277dee8ddb40/reader.html`

### 3.2 POC 评分表

文件：`/Users/shanfu/Desktop/本体平台POC评分表 copy.xlsx`
Sheet：`POC打分表`，54 行 × 8 列。

读取方式（read-only，不要修改）：

```bash
python3 -c "
import openpyxl
wb = openpyxl.load_workbook('/Users/shanfu/Desktop/本体平台POC评分表 copy.xlsx', data_only=True)
ws = wb['POC打分表']
for r in ws.iter_rows(min_row=1, max_row=54, max_col=8):
    cells=[f'{c.coordinate}={c.value}' for c in r if c.value is not None]
    if cells: print(' | '.join(cells))
"
```

评分表结构（100 分）：

- 第一部分 核心能力考查（Q1–Q8）68 分
  - 数据本体构建能力 5 分：数据源接入与逆向建模
  - 业务本体构建能力 12 分：业务本体构建
  - 业务规则构建能力 5 分
  - 业务动作（Action）构建与管理 12 分
  - 动态写回与自迭代 11 分
  - 业务推演/反事实/业务回放 8 分
  - 权限&安全（一票否决）8 分：错误/越权指令拦截
  - 权限体系 7 分
- 第二部分 搭建过程与平台可维护（Q9–Q10）23 分
  - AI 辅助建模 & FDE 实施能力 14 分
  - 平台可维护能力 9 分
- 第三部分 效果考查（Q11）9 分
  - 场景验证可达 & 准确率（一票否决）9 分：端到端闭环 & 方向一致率

一票否决项（3 条）：

1. AI 错误/越权指令无法拦截、无源推论未被拦截、关键数据缺失时编造数值。
2. 本体触发的数据权限可被绕过（含自然语言提问绕过）。
3. 调控策略选择方向与真实调控策略一致率低于 80%。

重点条目原文（Action 相关，最高优先）：

- C18：定义并管理提升方式切换建议、曝气方式切换建议、控制器参数调整、异常上报、闭环确认等 Action；前置条件、参数合法性及执行权限在平台侧配置并在执行前拦截。（2 分）
- C19：演示动作执行的完整过程（数据经本体、经规则、至动作）。（4 分）
- C20：Action 执行支持审批、可回滚，执行结果写回业务本体形成反馈闭环。（4 分）
- C21：操作流水完整可审计（谁、何时、授权、对象、动作、结果）；演示工作流/定时或条件触发任务编排及适用边界。（2 分）
- C22：模拟表结构、数量或口径变化，平台自动提示本体变更建议。（3 分）
- C23：由变更内容补充本体并扩充版本，展示版本对比、回滚与影响范围提示（受影响规则、Action、指标口径）。（4 分）
- C24：人机交互结果沉淀回本体形成自迭代闭环；说明多环境本体迁移合并。（4 分）

规则相关：

- C13：阈值型、条件组合型、多跳推理型、计量统一表达。（1 分）
- C14：规则脱离代码配置，业务人员或 FDE 在平台内完成新增、修改、停用与启用。（1 分）
- C15：推理过程和依据可见：命中的规则、输入事实、推理路径与结论，不接受仅给结论。（1 分）
- C16：多条策略同时适用时优先级确定化，留裁决留痕；说明公理约束与业务规则的优先级关系，防循环推导。（1 分）
- C17：规则版本管理与生效范围可追溯、可回滚；每条规则有业务依据来源留痕。（1 分）

静态本体相关：

- C9：从场景说明与业务文档出发，自上而下识别业务对象；从非结构化文档、专家知识库、领域语料库自动识别概念、属性、关系并组织成本体模型。（3 分）
- C10：对象层级与继承；属性含名称、类型、定义域、值域与注释；可视化人机协同优化机制。（3 分）
- C11：至少三类关系（从属/包含、因果/影响、业务流转）并说明约束。（2 分）
- C5–C8：数据源管理、自动读取表结构/字段注释/主外键、AI 补全注释、自动建立关联、表间关系可视化、数据与本体类绑定并回读校验、跨表取数。

抽象要求：评分表里的“曝气方式切换”“液位”“溶解氧”等是水务示例。做 UI 时要换成通用词 + 多行业例子，例如“运行模式切换”“安全下限阈值”“计量指标口径”，具体数据分别用电厂机组、电网馈线、飞机总装工位、汽车焊装线的例子。

## 4. Foundry 写回机制蒸馏（新会话直接用）

### 4.1 单一入口

所有写操作收敛到 Action。Action 等于一个事务，按用户定义逻辑改变一个或多个对象、属性、链接。Workshop、Object Explorer、OSDK、REST API、Automate、Agent 都调用同一份 Action Type 配置，校验和权限只写一次。新对象类型默认只允许通过 Action 编辑。

### 4.2 Action Type 四段结构

1. 参数（Parameters）：类型化输入。来源：表单、宿主应用变量、对象参数属性、静态值、当前用户/时间。支持默认值、过滤、覆盖、可见性。可绑定 value type 复用校验。
2. 规则（Rules）：把参数翻译成本体编辑。create object、modify objects、create-or-modify、delete objects、create link、delete link、interface 级规则、function rule。多条规则编译成“每个对象一条 edit”，顺序影响结果。函数规则不能与其他本体规则共存。
3. 提交条件（Submission criteria）：决定能否提交。条件模板：Current user、Parameter、Execution context，AND/OR/NOT 组合。这是把业务逻辑编码进编辑权限的核心。
4. 副作用（Side effects）：通知、webhook、触发 schedule 重算。

### 4.3 编辑层与源数据分离

用户编辑不写回 backing dataset，而是进独立持久层（OSv2 是带 offset 追踪的队列）。编辑立即作用于对象数据库索引。原始数据和编辑后数据同时可查，权限分别授予。materialization 可选，把“源数据 + 编辑”合并成最新快照供下游。edit-only property 不映射列，纯靠编辑填充。

### 4.4 事务语义与规模上限

ACID，单批原子提交。写模式：batched（默认，自己读不到自己的写）和 staged（读得到）。冲突检测在对象粒度。上限：单次 50 个对象类型、10000 个对象、单条 edit 3MB、批量调用 10000 次（函数化未开批量执行时降到 20）。

### 4.5 审计与撤销

四种变化追踪不可互换：Action log（决策：谁、上下文、参数、结果，建模成对象并链接被编辑对象）、Edit history（对象的每次直接编辑）、Action metrics（成功率、P95、失败分类）、Monitoring（告警）。Action log 只记成功。撤销很弱：仅提交后 toast 一次机会、仅本人、仅最近一次编辑、不撤销副作用。没有撤销单条编辑的通用机制。

### 4.6 Schema 演进

改主键、换数据源、改属性类型、删有编辑的属性都是破坏性变更，必须走迁移框架（drop all property edits 等），否则编辑丢失。

### 4.7 沙箱与评审

Scenario 是本体之上的编辑沙箱（what-if、多方案对比、agent 评估），临时/持久化两种，默认 31 天 TTL，每 10 分钟 rebase。Apply scenario 事务性合并回主干。提交条件可区分“在 Scenario 中执行”和“对主干执行”。Action Type 可在全局分支上测试，分支上默认不执行 webhook。Test run 模拟提交，返回建议编辑、执行日志、副作用预览，不落库。本体定义变更走 proposal（PR 式评审）。

### 4.8 外部写回

Webhook 两个位置语义不同：Writeback webhook 在所有规则之前执行，失败则本体不落任何编辑，只能一个，错误直接给用户；Side effect webhook 在规则之后，可多个、无序、尽力而为。实际模式：一次决策编排多种通道（API、原生连接器、异步文件）。

### 4.9 Agent 写回

Action 自动作为 tool 暴露给 agent。默认 agent 只能 stage 进 scenario，交人评审；信任建立后可有选择地自动闭环。

## 5. 设计系统（已定，直接沿用）

方向名：工业控制台 / Dense utilitarian console（安静、克制、高密度、可扫描）。

字体（Google Fonts，helmet 里一个 css2 link）：

```text
https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500&family=IBM+Plex+Sans:wght@400;500;600;700&family=Noto+Sans+SC:wght@400;500;700&display=swap
```

根元素 font-family：`'IBM Plex Sans', 'Noto Sans SC', system-ui, sans-serif`；代码和 ID 用 `'IBM Plex Mono', monospace`。

色板（全部内联，静态 token 不做成 hole）：

- ground `#F2F4F2`
- panel `#FFFFFF`
- ink `#151A18`
- muted `#4E5754`
- faint `#6E7875`
- border `#D9DED9`
- border strong `#C3CAC4`
- primary/accent `#0E5C53`（松绿，可作 data-props color tweak）
- primary hover `#0A4A43`
- primary tint `#E4EFEC`
- amber `#9A6413`，tint `#FBF0DC`
- blue `#2C5580`，tint `#E6EDF5`
- brick `#993327`，tint `#F8E9E6`

硬规则：

- 禁止彩色竖线、竖条、左边框 accent、侧边条纹、竖分隔线作装饰（AGENTS.md 全局规则）。用留白、字号字重对比、横向 accent、面板填充。
- 卡片圆角不超过 6px。
- 按钮和可点击行 hit target 至少 44px。
- 文本对比至少 4.5:1。
- 图标用内联 stroke SVG，不用 emoji。
- 真实控件元素：`<button>`、`<a href>`、`<input>` 加 `<label>`；icon-only 按钮加 `aria-label`。
- 布局用 flex/grid 加 gap，不用 inline flow。
- PAGE（web app screen）：`expand: "fill"`、流体根、无根 px 宽、`min-height: 100vh`、`flex-wrap: wrap`、内容 `flex: 999 1 560px; min-width: 0`。
- 这是原创设计，不是复刻 Palantir UI（版权规则）。

## 6. Artboard 计划（7 块，行业举例轮换）

画布布局：3 列 × 3 行，第 3 行只有 1 块。x = 0 / 1520 / 3040，y = 0 / 1720 / 3440，w = 1440，h = 1300。

### 6.1 `Main.dc.html` — Action Type 编辑器（配置态）

行业举例：电网调度。Action Type：`switchFeederSupplyMode`（切换馈线供电方式）。

结构：深色顶栏（品牌、面包屑、工作区/行业选择器、环境 pill）→ 左侧导航（7 项，跨 artboard 链接）→ 主区（页头、6 个 tab、面板）→ 右栏（Test run、规模限制）。

Tab：参数 / 规则 / 前置条件与拦截 / 副作用 / 审批与回滚 / 权限与审计。

要点：

- 参数表：对象引用、多选字符串、带定义域的浮点、带值域的整数、多行字符串、规则引擎输出、当前用户、当前时间。来源分用户输入、宿主应用、规则输出、上下文。
- 规则卡：Modify object（改运行模式、设定值、执行频率、审计字段）、Create object（Action 执行记录）、Create link 两条（执行记录连设备、执行记录连命中规则）。
- 前置条件树：AND 组合，条件类型分阈值型、优先级裁决、条件组合、权限、行级权限、来源约束（无源推论拦截）、幂等、执行上下文。每条带失败提示。
- 副作用三卡：Writeback Webhook（前置，失败即中止，只能一个）、Notification（后置）、Schedule build（后置）。附“分支上默认不执行 webhook”。
- 审批与回滚：高危动作双人复核、提交后允许撤销（注明限制）、Action Log 强制、编辑历史、只允许带 Log 的 Action、批量执行。
- 权限与审计：Read/Write authorization、行级隔离（按组织和站点）、字段脱敏（查询、导出、展示）、审计六要素（谁、何时、授权、对象、动作、结果）、快照固化禁止回溯改判。
- 右栏 Test run：建议的变更（当前值到目标值）、执行明细（加载元数据、依赖校验、前置条件、参数合法性、计算编辑、副作用已跳过）、规模限制表。

### 6.2 `ActionRun.dc.html` — Action 执行与执行前拦截

行业举例：电厂。Action：`adjustUnitLoad`（机组负荷调整）。

要点：

- 执行时序（横向步骤）：数据 → 本体 → 规则 → 动作 → 审批 → 写回 → 效果回看。
- 执行前拦截面板：3 条被拦截样例（越权 Action、无源推论、关键数据缺失），每条展示拦截原因、触发的提交条件、证据链。
- 拦截率统计口径：样本数、拦截数、100%。
- 推理依据面板：命中规则、输入事实、推理路径、结论，不接受只给结论。
- 审批流：提交人不等于复核人，复核记录不可删改。
- 关键测点缺失：输出区间与置信度并转人工，不编造数值。

### 6.3 `ActionWriteback.dc.html` — 写回闭环、版本与审计流水

行业举例：汽车制造。Action：`changeWeldingProcessParameter`（焊装工艺参数变更）。

要点：

- 编辑层与源数据分离示意：源数据集（MES/DCS 原值）+ 编辑层（offset 队列）→ 读时融合 → materialization（可选快照）。
- 版本对比：v12 到 v13，破坏性变更（改属性类型、删有编辑的属性）触发迁移提示，影响范围列出受影响规则、Action、指标口径。
- 回滚：版本回滚 + Action 撤销（注明限制：仅最近一次编辑、不撤销副作用）。
- 操作流水表：谁、何时、授权、对象、动作、结果六要素齐备，可反查原始数据行（含 IoT 时序明细）、规则版本、模型版本。
- 快照固化：数据行 + 规则版本 + 模型版本，禁止回溯改判。
- 人机交互沉淀：提问、纠正、确认写回本体，形成自迭代闭环。

### 6.4 `ActionOrchestration.dc.html` — Action 清单、触发编排与双人复核

行业举例：混合行业目录（体现通用性）。Action 列表同时出现：

- 电网：切换馈线供电方式
- 水务：切换曝气运行方式
- 电厂：调整机组负荷
- 飞机制造：切换工位装配顺序
- 汽车制造：变更焊装工艺参数

抽象 Action 类型：运行模式切换建议、控制参数调整、异常上报、闭环确认、外部系统下发。

要点：

- Action 目录表：名称、apiName、对象类型、触发方式、审批要求、状态、最近执行。
- 触发编排：人工、条件触发（对象集变化）、定时、工作流、Agent 调用，每种标注适用边界。
- 高危动作双人复核：提交人不等于复核人，复核记录不可删改。
- 执行统计：成功率、P95、失败分类。

### 6.5 `Rules.dc.html` — 业务规则与推理依据

行业举例：水务和电网各一条，其余用通用词。

要点：

- 规则四形态：阈值型（上下限、区间）、条件组合型（事件叠加波动）、多跳推理型、计量统一型（单位口径换算）。
- 无代码配置：新增、修改、停用、启用。
- 推理过程面板：命中规则、输入事实、推理路径、结论，逐条可核查。
- 优先级裁决：安全优先于效率，裁决留痕；公理约束与业务规则的优先级关系；防循环推导。
- 版本管理与生效范围：可追溯、可回滚；每条规则有业务依据来源留痕。

### 6.6 `Ontology.dc.html` — 业务本体（静态部分）

行业举例：飞机制造。本体：机型、部件、工序、工位、供应商、质检项。

要点：

- 对象层级与继承树。
- 属性五要素：名称、类型、定义域、值域、注释。
- 三类关系：从属/包含、因果/影响、业务流转，各带约束说明。
- AI 抽取加人机协同：从文档、知识库、语料库自动识别概念属性关系，人工确认、调整、驳回，确认后入版本。
- 数据源绑定与回读校验状态。

### 6.7 `DataSource.dc.html` — 数据源接入与逆向建模

行业举例：电厂（DCS/SCADA、MES、ERP 多源）。

要点：

- 数据源管理：连接、类型、状态。
- 自动读取表结构、字段注释、主键、外键。
- AI 自动补全字段注释（置信度 + 人工确认）。
- 自动建立关联（外键、名称相似度、业务规则）。
- 表间关系可视化。
- 数据与本体类绑定并回读校验。
- 跨表取数问题 + 实际执行的查询语句及结果。

## 7. claude-design 技能硬约束（必须遵守）

技能位置：`/Users/shanfu/.agents/skills/claude-design/`
脚本：`/Users/shanfu/.agents/skills/claude-design/scripts/artifact.mjs`

新会话开始时必须先完整读 `SKILL.md`，然后读 `artifact-type/reference/format.md` 和 `craft.md`（做图还要读 `diagrams.md`）。

流程约束：

1. 只写 `<root>/project/` 下的文件。
2. `project/canvas.json` 先写，然后第一块 artboard，两个文件写完后立刻 `open` 给用户 URL。
3. 一次只写一块 artboard（Creating 第 6 步：WRITE ONE artboard, only then write the next）。
4. 每块写完跑 `check`，`problems` 为 0 才算完。
5. 除非用户要求，不要验证：不要截图、不要 Playwright、不要读回文件检查布局。
6. `open` 一次即可，后续复用。
7. 命令：
   - `node /Users/shanfu/.agents/skills/claude-design/scripts/artifact.mjs check <root>`
   - `node /Users/shanfu/.agents/skills/claude-design/scripts/artifact.mjs open <root>`

`.dc.html` 骨架要点：

- `<script src="./support.js"></script>` 这一行原样保留，绝不自己写 support.js。
- `<helmet>` 里放 Google Fonts link、`body{margin:0}`、`a` 和 `a:hover` 颜色。
- 根元素内联 `font-family`。
- 必须有 `<script type="text/x-dc" data-dc-script data-props='...'>` 块，`class Component extends DCLogic`，classic JS。
- `{{hole}}` 只做点路径查找，不做表达式。
- 事件用 `onClick="{{ handler }}"`，handler 从 `renderVals()` 返回。
- 条件用 `<sc-if value="{{ cond }}" hint-placeholder-val="{{ true }}">`。
- 循环用 `<sc-for list="{{ items }}" as="item" hint-placeholder-count="3">`。
- 交互选中态：state + 每项挂 handler，样式对象放 `renderVals()` 里。
- `data-props` 单引号 JSON，`$preview` 必须有。
- 跨 artboard 链接：`<a href="ActionRun.dc.html">`，样式写在 `<a>` 上。
- 所有非 void 元素都显式闭合，所有属性都加引号。

## 8. 上一轮卡住的原因与规避

原因：

1. 反复重写 `canvas.json`（先 6 块、改 12 块、又改 7 块），每次都因为 patch 上下文不匹配失败，然后重读、重写。
2. 在写第一块 artboard 之前做了过多内容规划（每块的内容清单越写越细），没有先落盘。
3. 用户连续“继续”时，没有及时止损，继续在规划层打转。

规避（新会话必须执行）：

1. 先写 `Main.dc.html`，写完立刻 `open`。规划已经在本文件第 6 节，不要再展开。
2. `canvas.json` 已经写好且正确（7 块），不要重写它。除非用户要求改布局。
3. 每块 artboard 一次写完，不要中途停下来重新规划。
4. 如果 `apply_patch` 失败，直接用 `Delete File` 加 `Add File` 两步，不要反复猜上下文。
5. 内容按第 6 节的要点写，不要临时发明新结构。

## 9. 下一步执行顺序（新会话照此做）

1. 读 `HANDOFF.md`（本文件）。
2. 读 claude-design 的 `SKILL.md`、`format.md`、`craft.md`。
3. 确认 `project/canvas.json` 存在且是 7 块规划（已确认）。
4. 写 `project/Main.dc.html`（按第 6.1 节，电网举例）。
5. 跑 `node .../artifact.mjs open designs/ontology-writeback`，把 URL 给用户。
6. 跑 `check`，修到 0。
7. 依次写 `ActionRun.dc.html`、`ActionWriteback.dc.html`、`ActionOrchestration.dc.html`、`Rules.dc.html`、`Ontology.dc.html`、`DataSource.dc.html`，每块写完跑一次 `check`。
8. 全部完成后跑一次 `check`，把画布 URL 和文件位置告诉用户。

## 10. 其他注意事项

- 本仓库的 `AGENTS.md` 有上下文保护规则：不要读大 JSON 全文、不要截图、优先 DOM 断言。做 claude-design 时同样适用（skill 本身也禁止未经要求的验证）。
- 用户偏好中文交流。
- 日期时间用 Asia/Shanghai。
- 不要把评分表里的水务专业词直接当 UI 文案；先抽象成通用词，再在示例数据里给多行业实例。
