# O2 AI 商品审核官 · 能跑就行队

把 60 条自然语言审核规则编译成可执行策略：**感知层只读事实，判定层只认规则**，
每条结论都带可回查的证据与规则原文引用。

## 运行环境

- Python 3.10+（开发与验证使用 3.10.11）
- 核心运行**仅用标准库**；以下依赖只在工具链中使用：
  - `pillow`：扰动集生成、图片降采样
  - `python-docx`：生成提交文档
  - `pypdf`：合并 PDF
- 视觉模型：Qwen4-Max（DashScope OpenAI 兼容接口），需自备密钥

```bash
pip install -r requirements.txt
cp .env.example .env     # 填入 apikey / base_url / model_name
```

## 五类命令

```bash
# 1) 编译规则：62 个产物 + 条款索引 + manifest
python app.py build --rules <rules.jsonl> --config <config.json> --out build --force

# 2) 审核：输出 predictions + predictions.trace.jsonl
python app.py infer --input <audit_inputs.jsonl> --artifacts build --out out/pred.jsonl \
    --perceiver vlm --data-root <inputs> --cache out/cache
#   没有模型时可去掉 --perceiver vlm，退化为纯规则

# 3) 标注：值 / 状态 / 结论 / bbox
python app.py annotate --input <inputs> --targets <targets> --artifacts build \
    --out out/ann.jsonl --perceiver vlm --data-root <inputs>

# 4) 迭代：反馈 → 候选版本 + 决策报告
python app.py iterate --base build --feedback feedback.json --input repair.jsonl --out cand

# 5) 评测：两个独立插件
python app.py evaluate --plugin plugins.conclusion:evaluate \
    --inputs <inputs> --outputs out/pred.jsonl --references <gold> --out out/report.json
python app.py evaluate --plugin plugins.evidence:evaluate \
    --inputs <inputs> --outputs out/pred.jsonl --references <gold> --out out/report-evidence.json
```

本地评分（与官方同一口径）：

```bash
python eval/local.py --inputs <inputs> --references <gold> --predictions out/pred.jsonl
```

干净压缩包可用 `python tools/package.py` 重新生成。包内保留源码、62 份构建产物
和 `out/pred-public-64.jsonl`；官方资料包需另行下载，密钥、缓存、trace、临时任务
和旧版报告不在压缩包内。公开集预测可配合官方资料包再次运行上面的本地评分命令。

单页控制台：

```bash
python ui/server.py --port 8765   # http://127.0.0.1:8765
```

## 目录

| 路径 | 作用 |
|---|---|
| `audit/build/` | 规则编译、条款索引、manifest |
| `audit/perceive/` | 感知层（VLM / 空感知）与缓存 |
| `audit/engine/` | 判定树与 39 个原子检查器 |
| `audit/commands/` | 五类命令实现 |
| `audit/jobs.py` | 可续跑任务状态机 |
| `plugins/` | 结论质量、证据依据 |
| `eval/` | 本地评分（复用官方校验器） |
| `ui/` | 单页控制台 |
| `perturb/` | 六种扰动集与对照脚本 |
| `tests/` | 94 项回归测试 |
| `vendor/protocol/` | 官方校验器（逐字节拷贝） |

## 模型与密钥

- 声明见 `model.config.json`（provider / model / temperature / max_tokens / enable_thinking）
- 密钥只从环境变量读取：`apikey`、`base_url`（兼容 `OPENAI_API_KEY` / `OPENAI_BASE_URL`）
- 提交包不含任何真实密钥；未配置模型时，需要视觉判断的单元输出 `applicable + ambiguous`

## 已知边界

- 60 条规则全部实现，但只有 10 条有公开样例，其余依靠合成测试
- 遮挡 / 边界 / 颜色 / 计数依赖模型判断，不确定时判 `ambiguous`
- R021 使用规则原文和边界证据核验；R050 支持模型返回结构化组件表。公开开发集
  64 个审核单元在 2026-11-25 的重新调用中全部与参考标签一致。公开集不参与排名，
  隐藏集使用不同对象、布局和字段组合，公开集结果不能代表正式成绩
- `iterate` 目前只识别数值型参数补丁，其余建议记 `no_change` / `defer`
- 插件为进程级隔离，未做容器与网络隔离
- 单单元约 0.007 美元、8 秒；880 个正式单元约 6 美元
- CLI `infer` 默认会在开始处截断输出文件（保证结果干净），中断续跑请用 UI/`Job`
  机制；job 模式逐行落盘，已完成单元不会重做
- 标注目标若拿不到闭框，会先做一次“只问 bbox”的聚焦调用；仍失败则如实记为
  `bbox_missing`，不提交整图框冒充定位
