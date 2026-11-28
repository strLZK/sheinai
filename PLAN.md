# O2 AI 商品审核官 · 实现方案（MVP → 优化）

> 赛题：SHEIN AI 创新挑战赛 Track A / O2，客观 + 作品，总分 100
> 截止：2026-12-09 23:59（与报名同时截止）
> 今日：2026-11-17，剩余 22 天

## 0. 约束与前提

| 项 | 内容 |
|---|---|
| 规则 | 总则 3.0；B001 3.0 / 3.1（唯一差异：小包装阈值 100mm→80mm）；进阶 R001–R060（10 族 × 6 条） |
| 协议 | 1.3.1；五命令 build / infer / annotate / iterate / evaluate |
| 数据 | 公开 64 单元（B001 20 + 10 条代表规则 ×4 + R050 补 4）；隐藏集覆盖 60 条规则、新对象新版式 |
| 资源 | 模型/算力/API 全部自备，主办方不提供；自报费用不计分 |
| 人力 | **1 人全职**，22 天串行推进，范围必须裁剪，不做并行幻想 |
| 模型 | **云 VLM API**（OpenAI 兼容网关），文字与视觉统一走 VLM；本地 OCR 仅作备选方案 |

### 0.1 出题人 briefing 的硬信息（11.18 规格说明截图）

- **评审只追问三问**，报告就按这三问组织：① 规则如何约束实际推理 ② 结论能否回到原始证据 ③ 更新后有没有引入错误。
- **对象边界**：同一包装的多张标签**不可拼接**字段；不要求混拍图检测/分割/逐件输出，多件商品按任务声明与指定规则核验。
- **bbox**：`infer` 可选，`annotate` 必填且按 IoU≥0.5 联合评分。
- **三态口径**：已适用但决定性证据不足 = `applicable` + `ambiguous`（**不是** `unknown`）；调用失败或超时 = `error` + `label=null`，不得伪造业务判断。
- **在线 LLM 交付**：需声明服务商 / 模型名与版本 / 必要参数；Key 从外部配置读取，不硬编码、不进公开提交包；评测按作品声明的配置复现。
- **本题不另设**必交测试报告或演示视频，沿用大赛统一提交要求（O2 视频选交）。
- 60 条进阶规则**全部必做**；每个审核单元只判指定规则与版本。
| 评分 | 基础闭环 45 / 同框架 60 条 30 / 产品化 15 / 插件化 10 |
| 提交 | 方案报告 ≤10 页 + 可验证成果 + 结果文件 + AI 协作记录 + 演示视频（≤5min，选交） |

## 1. MVP 定义（v0.1，第 1–7 天）

### 1.1 范围内

1. 五命令可跑，输出通过 `contracts.py` 与 `output.schema.json`，invalid = 0
2. B001 两版本 20 个公开单元 Q ≥ 0.80，证据可回查
3. 本地自评脚本（复用 `quality.py` / `metric_reference.py` 口径）
4. annotate 公开 3 目标 7/7
5. iterate：baseline hash 校验 + `iteration_report.json`，no_change 与 changed 双路径
6. 结论质量 + 证据依据两个插件，独立进程 + 超时隔离
7. 最小 UI：规则表 / 构建状态 / 证据查看 / 版本对比 / 插件开关

技术栈（单人可维护优先）：Python 3.11 + 标准库 + `requests` + `jsonschema`；UI 用单页 HTML + 轻量后端（FastAPI 或标准库 http.server）；不引入数据库，状态全部落 JSON 文件。


### 1.2 范围外（后续阶段）

- 60 条规则全覆盖、精美前端、演示视频、方案报告

### 1.3 验收命令

```sh
python app.py build    --rules rules.jsonl --config config.json --out build/
python app.py infer    --input data/03_公开开发集/inputs/audit_inputs.jsonl --artifacts build/ --out out/pred.jsonl
python app.py annotate --input ... --targets ... --artifacts build/ --out out/ann.jsonl
python app.py iterate  --base build/ --feedback fb.json --input repair.jsonl --out cand/
python app.py evaluate --plugin plugins:conclusion --inputs ... --outputs ... --references ... --out report.json
# 自评（与官方脚本同口径）
python eval/local.py --inputs ... --references ... --predictions out/pred.jsonl
```

## 2. 架构

核心思想：**原子检查器 + 规则配置**。不给 60 条规则各写一套 prompt，而是把规则编译成结构化 policy，由统一的判定树驱动。

```
app/                五命令薄壳（argparse，严格对齐评测参数）
audit/
  build/            规则编译：rule_text → policy.json（人工校对）
  perceive/         云 VLM 调用、结构化解析、二次校验、缓存
  engine/           判定树：适用性 → 冲突/例外 → 已证伪 → 未知 → pass
  evidence/         证据装配（material_id / page_index / fact / bbox）
  version/          artifact_manifest、sha256、版本隔离
plugins/            结论质量、证据依据
eval/               本地评测、混淆矩阵、逐规则错例、扰动集
ui/                 最小可操作产品
data/               公开集（只读）
```

### 2.1 规则 policy 结构

```jsonc
{
  "rule_id": "R007", "rule_version": "3.0",
  "applicability": { "all": [ {"field":"category","op":"eq","value":"桌面灯"} ] },
  "checks": [
    {"id":"chk1","type":"field_value_eq","source":"package_tag","field":"型号",
     "compare":"model_normalized","target":"$declared_model",
     "on_mismatch":"reject","on_unreadable":"ambiguous","evidence":"tag_line"}
  ],
  "priority": ["conflict", "special_exception", "proven_fail", "unknown"],
  "evidence_min": {"requires_image": true}
}
```

### 2.2 原子检查器清单（约 15 个，覆盖 60 条）

| 检查器 | 用途 | 典型规则 |
|---|---|---|
| `field_exists` | 字段存在性 / 缺失 vs 不可读 | B001-1、R003 |
| `field_value_eq` | 值相等（NFKC、型号归一、编号正则） | R007、R010 |
| `set_equal` | 型号集合相等（重复不加覆盖） | R008 |
| `count_unique` | 序列号唯一性、数量 | R009 |
| `date_interval` | 真实日期 + 闭区间 + review_date | R048、B001-4 |
| `cross_material_match` | 图↔签↔证编号一致 | B001-3、R049 |
| `duplicate_conflict` | 重复标签/同号文件冲突 → ambiguous | B001-5、R059 |
| `invalid_marker` | 作废排除 | B001-5 |
| `visibility` | 遮挡 / 可读性 | R005 |
| `boundary` | 主视图四边界是否裁切 | R001 |
| `connection` | 附签与载体连接关系同框 | R004、B001-2 |
| `page_coverage` | 证明文件 1..N 页齐全 | R003 |
| `face_coverage` | required_faces 覆盖 | R002 |
| `source_type` | photo / design / render / unknown | R006、R019 |
| `clarify_gap` | 语义缺口 → 澄清项（非 error） | R059、R060 |

### 2.3 判定树（统一，供所有规则复用）

```
1) 适用性求值
   - 明确不适用 → pass / not_applicable / reason=rule_not_applicable
   - 条件未知   → ambiguous / unknown
2) 原文特别冲突或例外（B001-5、R059 同级冲突）
   → 命中即 ambiguous
3) 已证实不满足（有充分证据）
   → reject（其他未识别项不得把它改回 ambiguous）
4) 影响结论的未知（读不清 / 缺必要材料）
   → applicability=applicable + label=ambiguous
   （只有“适用条件本身无法判断”才用 unknown）
5) 全部满足 → pass
```

工具失败 / 超时 / 崩溃 → `execution_status=error`、`label=null`、`error_code` 非空。**error 不是第四类结论。**

## 3. 五命令实现要点

### build

- 输入 `rules.jsonl`（62 条，已含 `rule_text / required_metadata / material_role_candidates / required_task_fields`）
- 输出 `policy.json`（每规则一条，人工校对过的结构化配置）+ `artifact_manifest.json`
- manifest 每项：`rule_id / rule_version / artifact_version / path / sha256`，目录用 `artifact_hash.py` 口径
- 幂等：清空重建结果一致；非确定性内容必须记录

### infer

- 逐单元：适用性 → 取材料 → OCR/VLM → 检查器 → 合成 → 证据
- 缓存键：`rule_id@version + 材料 sha256 + prompt sha`，版本变更不得复用旧结论
- 单单元异常 → 该单元 `error`，不中断批次
- 原始模型响应写 `<out>.trace.jsonl`
- `artifact_version` 必须等于本次实际产物清单中的版本

### annotate

- 读 `targets.jsonl`，8 字段输出：`annotation_id / audit_unit_id / material_id / page_index / value / status / label / bbox`
- `value` 只取 target 指定内容（含字段名时必含字段名）；NFKC + strip
- `unreadable` → value 必须 null；`invalid_value` → 可读但值违规
- bbox 用整图归一化坐标，x1<x2 且 y1<y2；OCR 行框直接可用
- `label` 是整条规则的结论，不是该文本是否合格

### iterate

- 校验 `feedback.base_artifact_sha256` == 当前 baseline 目录摘要
- 逐条记录 `accept / reject / defer` + 规则原文引用
- 只写新目录，不覆盖 baseline
- 有变更时只重建受影响产物（依赖图），无关规则复用原 hash

### evaluate

- 插件签名 `evaluate(inputs, outputs, references, context) -> dict`
- 报告字段：`plugin_id / plugin_version / input_schema_version / metrics / diagnostics / errors`
- 独立进程、只读副本、超时可配；单插件失败不阻断其他
- 输入只读：不得修改原始输出或真值文件（hash 不变）

### 3.6 模型配置声明（交付物之一）

单独一份 `model.config.json`（示例字段，实际按资料包要求）：

```jsonc
{
  "provider": "…",
  "model": "…",            // 名称与版本
  "params": {"temperature": 0, "max_tokens": 4096},
  "env": {"base_url": "OPENAI_BASE_URL", "key": "OPENAI_API_KEY"},
  "notes": "评测按此文件复现；Key 只从环境变量读取"
}
```

规则：**Key 不硬编码、不进提交包**；运行说明写清五类命令入口与依赖安装；模型可替换，不以模型大小加减分。

## 4. 感知层策略（1 人 + 云 API 版）

**先统一，后拆分**：MVP 阶段所有感知都走同一个云 VLM（OpenAI 兼容接口），不引入本地 OCR。理由是一个人维护两套感知链是纯负担；等 B001 的 20 个单元暴露“文字读不准”再补 OCR，而不是提前装。

| 任务 | MVP 方案 | 何时升级 |
|---|---|---|
| 字段文本（型号 / 编号 / 日期） | VLM 结构化输出 + 程序二次校验（正则、日期、NFKC） | 若 20 单元里字段错误率 >10% → 加本地 OCR 交叉 |
| 视觉事实（边界、遮挡、连接、正视图、警示图） | VLM 输出 `{fact, material_id, bbox, confidence}` | 无需更换 |
| 证据 fact | 模板生成（`型号字段值=EDU-753`） | — |
| bbox | 直接要 VLM 给区域框，`0–1` 归一化 | 标注目标 IoU 不达标再加 OCR 行框 |

三条硬约束：

1. **VLM 只输出 JSON，不输出自由文本进 evidence**；解析失败最多重试 1 次，仍失败记 `error`。
2. **程序做二次事实校验**：VLM 说“型号=EDU-753”，代码必须验证该字符串在 OCR/图像区域可定位，且格式合规。防止编造。
3. **缓存键** = `rule_id@version + 材料 sha256 + prompt sha`；同输入必须同输出。

## 4.1 成本控制（单人自费，必须算）

| 项 | 量级估算 | 控制手段 |
|---|---|---|
| 公开集自测 | 64 单元 × 每次迭代 | 缓存命中后才复用；只重跑改动涉及的规则 |
| 隐藏集正式运行 | 880 单元 | 与评测同构，单单元 ≤3 次调用 |
| 单单元调用 | 1 次多图 VLM + 必要时 1 次补图 | 图片先降边长到 1280，减少 token |
| 日常调试 | 最大开销 | 用 3–5 个固定单元做 smoke，不做全量 |

经验线：单单元成本控制在 3 次调用内；全量自测一次若超过 ¥20，说明 prompt 或图片体积有问题。


## 5. 排期（1 人全职，22 天串行）

原则：**每个阶段都有“可提交”状态**，随时能在 12.09 交出去；后面的阶段只加分、不返工。

| 阶段 | 日期 | 交付 | 关卡（不过就停在这里交） |
|---|---|---|---|
| P0 骨架 | 11.17–11.19 | 五命令 + 自评脚本 + contracts 校验 | 参考输出本地 Q=1 可复现 |
| P1 B001 | 11.20–11.23 | 云 VLM 感知 + 引擎 + 证据 | 20 单元 Q≥0.8，invalid=0 → **可提交版本 A** |
| P2 60 条 | 11.24–11.27 | 规则配置表 + 批量状态机 + 台账 | 10 条公开规则 Q≥0.6，台账 60/60 → **可提交版本 B** |
| P3 产品化 | 11.28–12.01 | 单页 5 视图 + 16 项操作 | P-TASK 自查 ≥12/16（不求全，求能演示） |
| P4 插件/标注/迭代 | 12.02–12.04 | 2 插件 + 42 目标 + iterate | 公开 3 目标 7/7，插件自查通过 → **可提交版本 C** |
| P5 收口 | 12.05–12.08 | 报告（按评审三问）+ 模型配置声明 + 复现说明（视频选交） | 干净机器可跑通 |
| 提交 | 12.09 上午 | 报名 + 全部材料 | 不卡 23:59 |

单人裁剪决策（提前认了，别到时候纠结）：

| 事项 | 完整方案 | 单人实际做法 |
|---|---|---|
| UI | 5 个独立视图 | 1 个单页，左侧导航 5 个入口，右侧内容区 |
| 60 条规则 | 逐条精细配置 | 先做 15 个检查器能覆盖的 40 条，剩下 20 条用“规则族模板”批量套 |
| 标注 | 42 目标全覆盖 | 先把公开 3 目标做到 7/7，再用同一套流程跑全量 |
| 视频 | 精剪 | **本题不另设必交视频**；真要录就 60–90 秒关键路径，不精剪 |
| 报告 | 精修 | 第 5 天就开始攒素材，最后只做排版 |

时间缓冲：P5 预留 4 天，其中 1 天是**纯缓冲**（大概率会被 P3/P4 的超时吃掉）。


## 6. 评测与防过拟合

- 本地跑：`python eval/local.py` 出 Q / A / U / M / 混淆矩阵 / 逐规则错例
- **扰动集**（已建，`perturb/`）：公开图做旋转、缩放、二次压缩、裁边、擦除、遮挡
  - 跌幅 >15% → 实现依赖版式特征，需回改
  - 结果（20 单元 B001，同一套规则/元数据/标签，只改像素）：

| 扰动 | Q | 自信错判 | 结论 |
|---|---|---|---|
| 原始 | 1.000 | 0 | 基线 |
| rotate 2.5° | 1.000 | 0 | 不依赖像素位置 |
| crop 3% 边缘 | 1.000 | 0 | 裁边不影响 B001 |
| jpeg q55 | 1.000 | 0 | 抗压缩 |
| scale 93% | 1.000 | 0 | 抗缩放/留白 |
| occlude（灰块遮挡） | 0.277 | **0** | 降为 ambiguous，不猜 |
| erase（背景色擦除） | 0.277 | 1 | 像素上等于“没印”，判缺失合理 |

  - 关键结论：**Q 下降不等于变差**。遮挡时信息确实不存在，正确行为是 ambiguous；衡量标准是“自信错判数”= 0。
  - 感知层新增 `label_obstructed` 信号：字段“看不见”与“没印”必须分开，否则会把遮挡误判成缺失。
- 纪律：gold 只用于回归测试，不用于规则调参；每个改动须能引出规则原文
- 不读隐藏标签；`references` 只在评测进程可见

### 6.1 反答案映射闸门（机器强制）

`tests/test_no_answer_mapping.py` 扫描 `audit/`，命中即失败：

| 禁止项 | 例子 |
|---|---|
| 具体材料编号 | `if number == "QLAB-753826"` |
| 具体型号 | `if model == "EDU-753"` |
| 实体 ID 字面量 | `u9a8f…` / `s1a8…` / `m727…` |
| 读参考答案 | 任何 `references` / `audit_gold` 路径 |
| 判定层读 ID | `engine/` 与 `policies.py` 里出现 `sample_id` / `audit_unit_id` |

允许的常量只有两类：**格式**（`QLAB-[0-9]{6}`）与**阈值**（100 / 80），且必须能引出规则原文。
同类违规还包括按文件顺序、文件名、图片尺寸、材料数量推断结论——这些机器拦不住，人工评审时按同一标准判。

验证方式：往 `audit/engine/` 放一个故意违规的文件，测试必须报出 `文件:行号` 并失败。

## 7. 风险清单

| 风险 | 影响 | 应对 |
|---|---|---|
| 隐藏集版式变化 | 质量骤降 | 优先吃 metadata.scenario / material_context；禁止图像启发式 |
| OCR 中文/字体识别差 | 全盘失分 | 先测 20 个 B001 单元，不行就换 RapidOCR/云 OCR |
| VLM 幻觉 | 证据语义错误 | fact 模板化，只接受结构化 JSON + bbox |
| 时间不够 | 60 条做不完 | 保基础 45 + 插件 10，60 条按族逐步扩 |
| 误用 ambiguous | A/U 双杀 | 判定树统一，error 与 ambiguous 严格分离 |
| 重复/错版本输出 | 单元 invalid | 输出前跑 contracts 校验，一次重输出上限 |

## 8. 优化路线（MVP 之后）

1. **v0.2 广度**：60 条规则配置补全 → 覆盖率与 Q 同步提升
2. **v0.3 深度**：困难/挑战样本（多步依赖、分组关联、证据筛选）
3. **v0.4 产品**：16 项操作 + 双评审体验（界面一致性、异常反馈）
4. **v0.5 插件**：版本比较、异常隔离、内容型证据判定（非仅结构）
5. **v1.0 交付**：报告叙事（方法论 = 原子检查器 + 规则配置）、AI 协作记录、视频

## 9. 已确认前提

- [x] 人力：**1 人全职**，单人报名
- [x] 路线：**先纯规则（A）**，跑通判定树后再接 VLM
- [x] 模型：主 **Qwen3.8-Max**（多模态），批量/兜底 **Qwen3.8-Flash**；GLM 5.3 旗舰为纯文本，如需 GLM 只能用 Flash/FlashX
- [x] Key：**提交包不含具体 Key**，只提供配置说明与环境变量名
- [x] UI：**单页 5 入口**，收口后再考虑前端优化
- [x] 报告：**中文，≤10 页**（前 2 页《作品说明单》）
- [x] 视频：**暂不考虑**

## 10. 进度

| 日期 | 内容 | 结果 |
|---|---|---|
| 11.20 | 官方校验器入库、本地评测口径对齐 | 参考输出 Q=1.000，4 项测试通过 |
| 11.20 | `build` 产物 + manifest | 62 条，幂等，0 哈希不匹配 |
| 11.21 | 感知层接口 + 判定树 + B001 策略 | 三态判定、冲突优先、证据强制，16 项测试通过 |
| 11.21 | 纯规则基线（零感知） | B001 Q=0.173/0.173，总分 Q=0.055，invalid=0 |
| 11.22 | 扰动集 6 种变体 | 几何/压缩 0 损失；遮挡下自信错判 0 |
| 11.22 | 通用检查原语 + 18 条规则策略 | 64 单元 **Q=0.989（63/64）**，0 error，进阶块 15.72/16 |
| 11.22 | 感知层改为按规则声明抽取 | 46 项测试通过（含 13 项规则语义测试） |
| 11.22 | **补齐剩余 42 条规则**（60/60 全覆盖） | 62 个产物；新增 10 个原语；65 项测试通过；dev 无回归 Q=0.989 |
| 11.22 | 条款索引 + `rule_quote` | 104 条条款；证据插件报出 0 条不可核验引用 |
| 11.22 | `annotate` 公开 3 目标 | **7.00 / 7** |
| 11.22 | `evaluate` 双插件（子进程 + 超时 + 只读校验） | conclusion Q=0.989；evidence 覆盖率 0.969、bad_quote 0 |
| 11.22 | `iterate` 端到端（accept / reject / no_change） | 只重建 1 条受影响产物，manifest 版本同步 |
| 11.22 | 单页 UI（5 入口 + 16 项操作） | 规则/构建/证据/版本/插件五页可操作；重启后状态保持 |
| 11.22 | 中断恢复（任务状态机 + 增量落盘） | 杀进程后重启续跑：3/6 → 6/6，0 重复；**16/16 全覆盖** |
| 11.22 | 提交材料（说明单 / 正文 / AI 记录） | 方案报告 7 页（前 2 页为说明单）；AI 记录仅 Word |
| 11.23 | P0 修复：版本库 + 激活绑定 + 基线只读 | 激活候选后输出 `artifact_version=87b1…`；回滚后 `9266…` |
| 11.23 | trace / 台账 / 模型声明 | 64 条 trace（cache_hit 100%）；台账 60 行；runtime 内嵌 `model_declaration` |
| 11.23 | run-vs-run 比较（子进程读真值） | 修复 0 / 新增 0 / 都对 16 / 都错 48 |
| 11.23 | 打包脚本 + README + 依赖说明 | 148 个文件 / 1.2 MB，不含 `.env`，含 trace 与台账 |
| 11.23 | iterate 决策归因细分（6 类 reason_code） | 实测：accept / reject / defer / already_implemented / already_satisfied |
| 11.23 | 二次 review 修复 | labels/label_count 复核、证据页按 run 取版本、cache 带 raw、bbox 聚焦兜底、台账口径固定 |
| 11.23 | 最终全量刷新（清缓存重跑） | 64/64 trace 带 raw+usage；Q=0.989；报告 7 页 |
| 11.24 | 加固：label 信号自洽 + bbox 调用入账 | 枚举/计数矛盾（含 count=0）→ambiguous；标注 trace 记录 bbox 调用、全部 read raw |
| 11.24 | 同源复跑（缓存全命中，零调用） | 预测/两份 trace/评测报告/台账/包 均晚于最终代码 |
| 11.26 | 采纳分支修复（R021 关系契约 + R050 JSON + gitignore） | 公开集 **64/64，Q=1.000**；R021 4/4（原错例→boundary_unclear）；R050 8/8 |
| 11.26 | P1 几何化：新增 `geometry_evidence`，迁 5 条规则 | R024/R027/R030/R029/R026 改用坐标/计数；R026 4/4；公开集仍 64/64；100 项测试 |
| 11.28 | 在 main 实现三项增强（参考分支，不合并历史） | 产物哈希校验、反馈建议原文校验、视觉/标注改进；**115 项测试**；公开集 64/64；标注 7/7 |

记录一条踩坑：零感知时把“已提交但未读”判成“未提交证明文件”，会误撞 reject 真值（Q 假性 0.184）。已修正为“不可读 → applicable+ambiguous”。


