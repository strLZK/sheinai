# O2 AI 商品审核官 · Token 在燃烧

首次体验产品可按 [评委体验步骤](docs/评委体验步骤.md) 操作；B001 两版本的 SOP 与建设记录见 [建设说明](docs/B001-建设说明.md)。

把 60 条自然语言审核规则编译成可执行策略：**感知层只读事实，判定层只认规则**，
每条结论都带可回查的证据与规则原文引用。

## 运行环境

- Python 3.10+（开发与验证使用 3.10.11）
- 依赖划分（版本已全部锁定于 `requirements.txt`，含传递依赖）：
  - 核心判定层与纯规则模式**仅用标准库**
  - `pillow`（运行时依赖）：使用 `--perceiver vlm` 时必需（R021 局部图像遮挡核验）；图片降采样与扰动集生成亦使用
  - `python-docx`（工具链依赖，含传递依赖 `lxml`、`typing-extensions`）：生成提交 Word 文档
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

单页控制台：

```bash
python ui/server.py --port 8765   # http://127.0.0.1:8765
# 无本地资料包（如在解压后的提交包内）也可直接启动并浏览规则/版本/构建；
# 如需在界面内运行推理或评测，可通过 --kit 或分别指定路径：
python ui/server.py --port 8765 --kit <资料包目录>
# 或单独指定：--rules <rules.jsonl> --data-root <inputs目录> --references <audit_gold.jsonl>
```

## 目录

| 路径 | 作用 |
|---|---|
| `audit/build/` | 规则编译、条款索引、manifest |
| `audit/perceive/` | 感知层（VLM / 空感知）与缓存 |
| `audit/engine/` | 判定树与 40 个原子检查器 |
| `audit/commands/` | 五类命令实现 |
| `audit/jobs.py` | 可续跑任务状态机 |
| `plugins/` | 结论质量、证据依据 |
| `eval/` | 本地评分（复用官方校验器） |
| `ui/` | 单页控制台 |
| `perturb/` | 六种扰动集与对照脚本 |
| `tests/` | 回归测试（以实际运行数量为准） |
| `vendor/protocol/` | 官方校验器（逐字节拷贝） |

## 模型与密钥

- 声明见 `model.config.json`（provider / model / temperature / max_tokens / enable_thinking）
- 密钥只从环境变量读取：`apikey`、`base_url`（兼容 `OPENAI_API_KEY` / `OPENAI_BASE_URL`）
- 提交包不含任何真实密钥；未配置模型时，需要视觉判断的单元输出 `applicable + ambiguous`

## 已知边界

- 60 条规则全部实现，但只有 10 条有公开样例，其余依靠合成测试
- 遮挡 / 边界 / 颜色 / 计数依赖模型判断，不确定时判 `ambiguous`
- **R021 边界判定**：采用“关系枚举（confirmed_same / separate / uncertain）+ 边界证据描述 +
  逐标签框与坐标包含”的契约，模型必须先给证据再下结论；公开集 4/4。
  但结论仍依赖模型自述——若它坚持“同一标签”并给出能包住两字段的大框，仍可能误判，
  这是设计上的已知风险，未对样例做特判
- `iterate` 目前只识别数值型参数补丁，其余建议记 `no_change` / `defer`
- 插件为进程级隔离，未做容器与网络隔离
- 单单元约 0.007 美元、8 秒；880 个正式单元约 6 美元
- CLI `infer` 默认会在开始处截断输出文件（保证结果干净），中断续跑请用 UI/`Job`
  机制；job 模式逐行落盘，已完成单元不会重做
- 标注目标若拿不到闭框，会先做一次“只问 bbox”的聚焦调用；仍失败则如实记为
  `bbox_missing`，不提交整图框冒充定位

