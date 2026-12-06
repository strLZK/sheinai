"""按官方模板生成两份提交文档（Word）：作品说明单 + 全队合并版 AI 协作记录。

注意：遵循官方模板“不要写入密钥、令牌、账号或真实个人信息”及“成员分工写角色和负责内容即可”的要求，
文中统一以“队长”“队员”指代两位成员，不写入真实姓名。
"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from docx import Document
from docx.shared import Cm, Pt

BASE = Path(__file__).resolve().parents[1] / "提交报告"
TEAM_NAME = "Token 在燃烧"
OUT_SPEC = BASE / "作品说明单-Token在燃烧-O2.docx"
OUT_AI = BASE / "AI协作记录-Token在燃烧-O2.docx"


def compact(doc, size: int = 9) -> None:
    """表格内统一字号、行距，并把行高改为自动（否则模板固定行高会留大片空白）。"""
    from docx.enum.table import WD_ROW_HEIGHT_RULE

    for table in doc.tables:
        for row in table.rows:
            row.height = None
            row.height_rule = WD_ROW_HEIGHT_RULE.AUTO
            for cell in row.cells:
                for p in cell.paragraphs:
                    pf = p.paragraph_format
                    pf.space_before = Pt(0)
                    pf.space_after = Pt(0)
                    pf.line_spacing = 1.08
                    for run in p.runs:
                        run.font.size = Pt(size)


def drop_page_breaks(doc) -> None:
    """去掉模板里写死的分页符，让内容自然流动（官方只要求篇幅，不要求固定分页）。"""
    from docx.oxml.ns import qn

    for br in list(doc.element.body.iter(qn("w:br"))):
        if br.get(qn("w:type")) == "page":
            br.getparent().remove(br)


def tighten(doc) -> None:
    for section in doc.sections:
        section.left_margin = section.right_margin = Cm(1.6)
        section.top_margin = section.bottom_margin = Cm(1.4)


def tight_paragraphs(doc, size: int = 10) -> None:
    for p in doc.paragraphs:
        if not p.text.strip():
            continue
        pf = p.paragraph_format
        pf.space_before = Pt(2)
        pf.space_after = Pt(1)
        pf.line_spacing = 1.05
        for run in p.runs:
            run.font.size = Pt(size)


def cell_margins(doc, top=15, start=60, bottom=15, end=60) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    for table in doc.tables:
        mar = OxmlElement("w:tblCellMar")
        for tag, value in (("w:top", top), ("w:start", start),
                           ("w:bottom", bottom), ("w:end", end)):
            el = OxmlElement(tag)
            el.set(qn("w:w"), str(value))
            el.set(qn("w:type"), "dxa")
            mar.append(el)
        table._tbl.tblPr.append(mar)


def cell_text(cell, text: str) -> None:
    cell.text = ""
    lines = str(text).split("\n")
    p = cell.paragraphs[0]
    p.add_run(lines[0])
    for line in lines[1:]:
        p = cell.add_paragraph()
        p.add_run(line)


def ensure_data_rows(table, count: int) -> None:
    """当数据行数多于模板预置行数时，克隆最后一行结构以保留列宽与边框样式。"""
    while len(table.rows) < count + 1:
        template_tr = table.rows[-1]._tr
        new_tr = deepcopy(template_tr)
        table._tbl.append(new_tr)


def strip_hints(doc, prefixes: tuple[str, ...]) -> None:
    for para in list(doc.paragraphs):
        text = para.text.strip()
        if text and any(text.startswith(p) for p in prefixes):
            para._element.getparent().remove(para._element)


def build_spec() -> None:
    doc = Document(str(BASE / "作品说明单模板.docx"))
    strip_hints(doc, ("详细的分工、纠错和成本",))
    t = doc.tables

    # 封面：去掉模板提示语，只留标题与新队名
    cell_text(t[0].rows[0].cells[0],
              f"SHEIN AI 创新挑战赛 · 作品说明单\nO2 AI 商品审核官 · 队伍：{TEAM_NAME}")

    # 01 队伍与赛题
    cell_text(t[1].rows[0].cells[1], TEAM_NAME)
    cell_text(t[1].rows[0].cells[3], "O2 AI 商品审核官")
    cell_text(t[1].rows[1].cells[1], "2 人")
    cell_text(
        t[1].rows[2].cells[1],
        "队长：整体架构与判定树、60 条规则基线、Agent 架构对照实验、多材料与稳定性加固、终版联调；\n"
        "队员：独立复现审查、R021/R050 契约修复、B001 两版治理记录、证据内容双核验插件、Web 产品闭环与体验文档。"
    )

    # 02 一句话概述（严格 ≤ 60 字）
    summary_60 = "将60条审核规则编译为可执行策略：视觉模型只抽事实，确定性引擎判定，每条结论均附可回查证据与原文。"
    assert len(summary_60) <= 60, len(summary_60)
    cell_text(t[2].rows[0].cells[0], summary_60)

    # 03 业务问题
    cell_text(
        t[3].rows[0].cells[0],
        "商品合规须在包装图、附签、证明文件间交叉核对，既要拦截明确违规，又要区分“看不清/遮挡（ambiguous）”与“确认缺失（reject）”，"
        "工具故障记 error 不伪造结论。我们抓住：规则即数据、证据可回查、多材料顺序无关、版本哈希隔离；"
        "主动放弃：① 端到端大模型直判（边界与版本不可控）；② 多步 Agent 框架（实测降分、新增 2 例误判，且耗时约 7×、调用与 Token 约 10×）。"
    )

    # 04 方法与技术路线
    cell_text(
        t[4].rows[0].cells[0],
        "单次结构化感知 + 确定性判定树 + 哈希治理：① 感知层（Qwen4-Max，temperature=0）只抽字段值、bbox 与视觉关系，配 429/5xx/超时重试与局部像素遮挡复核；"
        "② 判定层由 40 个原子原语 + 62 份策略驱动，多材料按任务序全量校验（任一违规即 reject 并附对照证据），固定按“适用性→冲突→不满足→未知→通过”裁决；"
        "③ B001 3.0/3.1 自动生成绑定原文与产物 SHA-256 的治理记录；证据插件同时核验引用结构与参考事实/坐标重叠。"
    )

    # 05 关键结果
    rows = [
        ("公开集审核质量 Q", "零感知 0.055；Agent 框架降分+新增 2 误判",
         "1.000（64/64，0 error）", "eval/local.py；eval/reports/p2-final.json"),
        ("B001 两版本 Q 与治理", "纯规则 0.173 / 0.173",
         "1.000 / 1.000（SOP-产物哈希一致）", "docs/governance/B001@3.0,3.1.json"),
        ("标注证据与证据插件", "仅结构核验",
         "7.00 / 7；不支持事实 0 条", "validate_annotations.py；report-evidence.json"),
        ("稳健性与效率对照", "Agent：约 7× 耗时、10× 调用与 Token",
         "几何/压缩 0 损失；遮挡 0 错判；155 项测试通过（配 O2_KIT_DIR 全跑，无包跳过依赖项）", "perturb/report.json；本地消融；unittest"),
    ]
    for i, (metric, base, ours, how) in enumerate(rows, start=1):
        cells = t[5].rows[i].cells
        cell_text(cells[0], metric)
        cell_text(cells[1], base)
        cell_text(cells[2], ours)
        cell_text(cells[3], how)

    # 06 如何复现
    cell_text(
        t[6].rows[0].cells[1],
        "Windows 11 / Python 3.10.11；判定层仅用标准库，VLM 依赖 Pillow==12.3.0（含传递依赖均已锁定）；模型 Qwen4-Max（DashScope 兼容接口）。"
    )
    cell_text(
        t[6].rows[1].cells[1],
        "1) pip install -r requirements.txt && cp .env.example .env（填 apikey/base_url/model_name）\n"
        "2) python app.py build --rules <rules> --config <config> --out build --force\n"
        "3) python app.py infer --input <inputs> --artifacts build --out out/pred.jsonl --perceiver vlm --data-root <inputs> --cache out/cache --resume\n"
        "4) python app.py annotate --input <tasks> --targets <targets> --artifacts build --out out/ann.jsonl --perceiver vlm --data-root <inputs> --cache out/cache\n"
        "5) python eval/local.py --inputs <inputs> --references <gold> --predictions out/pred.jsonl\n"
        "6) python ui/server.py --port 8765 --kit <资料包>（不传 --kit 仅浏览规则/版本，审核需指定 --kit；见 docs/评委体验步骤.md；temperature=0，约 4–9 分钟，视网络）。"
    )
    cell_text(
        t[6].rows[2].cells[1],
        "代码与文档：app.py、audit/、plugins/、ui/、eval/、docs/；结果：out/pred-final.jsonl、out/ann.jsonl、eval/reports/；界面：http://127.0.0.1:8765。"
    )
    cell_text(
        t[6].rows[3].cells[1],
        "需自备模型 API Key（仅存 .env，不进提交包）；无模型退化为纯规则输出 applicable+ambiguous；50 条无公开图像规则靠合成测试验证。"
    )

    # 07 给评委的一页看点
    cell_text(
        t[7].rows[0].cells[0],
        "三个结果：公开 64 单元 Q=1.000、B001 双版本 Q=1.000、标注 7.0/7（证据内容不支持 0 条；155 项测试配 O2_KIT_DIR 全过，无资料包自动跳过依赖项）。\n"
        "三个设计：规则即数据（多材料顺序无关+对照证据）、证据结构与内容双核验、B001 原文-SOP-产物哈希强绑定。\n"
        "两个实证取舍：① R005 遮挡补证比对材料编号关联键而非主观判断；② 本地实测多步 Agent 架构准确率反降（新增 2 误判）且耗时约 7×、调用/Token 约 10×，故坚持确定性判定树。"
    )

    # 08 局限与风险
    cell_text(
        t[8].rows[0].cells[0],
        "① 50 条进阶规则无公开图像样例，隐藏集新版式仍是主要风险；② 边界/遮挡/颜色仍依赖 VLM 观测，R021 极端贴合双签仍有误判可能；"
        "③ iterate 仅自动应用可核对原文的数值补丁，其余记 defer/no_change；④ 插件为子进程级隔离，未做容器隔离。"
    )

    # 09 AI 工具与来源声明
    tools = [
        ("Qwen4-Max（DashScope 兼容接口）", "视觉事实抽取（字段、bbox、边界/遮挡/颜色/计数）", "商用 API"),
        ("OpenCode（DeepSeek V4.1 Flash）", "首版基线架构、60 条策略初稿与扰动脚本", "开发工具"),
        ("Codex 编程助手", "R021/R050 修复、Agent 消融实验、治理记录、双核验插件与 UI", "开发工具"),
        ("Google Gemini 4", "代码审查、多材料顺序无关与对照证据、重试/隔离加固与联调", "开发工具"),
        ("官方校验器 contracts.py / quality.py", "协议校验与评分口径本地复算（非 AI）", "赛事公开资料"),
    ]
    ensure_data_rows(t[9], len(tools))
    for i, (name, where, lic) in enumerate(tools, start=1):
        cells = t[9].rows[i].cells
        cell_text(cells[0], name)
        cell_text(cells[1], where)
        cell_text(cells[2], lic)

    drop_page_breaks(doc)
    tighten(doc)
    compact(doc, 8)
    tight_paragraphs(doc, 9.5)
    cell_margins(doc, top=10, bottom=10, start=50, end=50)
    doc.save(str(OUT_SPEC))


def build_ai_log() -> None:
    doc = Document(str(BASE / "AI协作记录模板.docx"))
    strip_hints(doc, ("填写要点", "不够写可以复制表格行"))
    t = doc.tables

    cell_text(
        t[0].rows[0].cells[0],
        f"SHEIN AI 创新挑战赛 · AI 协作记录\nO2 AI 商品审核官 · 队伍：{TEAM_NAME}（2 人全队合并记录）"
    )

    # 01 使用的 AI 工具与模型
    rows = [
        ("Qwen4-Max（qwen4-max，DashScope 兼容接口）", "包装图、附签与证明文件的运行时视觉事实提取及标注框定位", "队长、队员", "开发、扰动与对照实验合计约 6–8 美元（按账单计）"),
        ("OpenCode（DeepSeek V4.1 Flash 驱动）", "项目首版基线架构、40 个检查原语与 60 条规则配置初稿、扰动脚本", "队长", "工具额度内，无额外按量费用"),
        ("Codex 编程助手", "独立复现、R021/R050 提示词与契约修复、Agent 架构对照实验、B001 治理记录、证据内容核验与 Web 流程完善", "队员、队长", "平台订阅内，未单独按次计费"),
        ("Google Gemini 4", "全库隐患审查、多材料顺序无关与对照证据重构、VLM 退避重试、坏记录隔离、CLI 续跑与分支合入联调", "队长", "平台额度内，无额外按量费用"),
        ("官方公开校验工具 contracts.py / quality.py（非 AI）", "核对审核/标注输出协议、复算公开样例得分与防回归", "队长、队员", "无"),
    ]
    ensure_data_rows(t[1], len(rows))
    for i, row in enumerate(rows, start=1):
        for j, value in enumerate(row):
            cell_text(t[1].rows[i].cells[j], value)

    # 02 分工概览
    duty = [
        ("队长拆解赛题与三态判定架构；队员独立复现并回到原文核查边界条款",
         "OpenCode / Codex 协助梳理 10 个规则族、产物依赖与审核流程",
         "逐条对照公开规则原文核实阈值（如 100/80 mm）与三态口径，拒绝无原文依据的推断"),
        ("队长主导基线编码、Agent 消融实验与稳定性加固；队员主导 R021/R050 修复、治理材料、证据双核验与 UI 改造",
         "OpenCode 生成基线初稿；Codex / Gemini 4 辅助定位缺陷、生成补丁与单测",
         "逐行审查 git diff，运行反答案映射闸门与 155 项单元测试，降分或增复杂度即回退/弃用"),
        ("队长设计六类像素扰动与多材料反序用例；队员设计 R021 四态核对、标注压力测试与历史版本隔离检查",
         "AI 辅助生成合成测试数据、模拟反馈包与批量验证脚本",
         "严格区分公开开发集与隐藏集泛化，核查材料 ID、页码、bbox 重叠与对照证据，禁止单图硬编码"),
        ("队长统筹方案报告、台账与最终封包；队员编写 B001 建设说明与评委视角完整体验步骤",
         "AI 辅助整理表格、架构图脚本与操作文档初稿",
         "在真实 Web 界面逐步走查按钮、版本号与报告数字，发现文实不符立即补代码或改文档"),
    ]
    for i, (human_side, ai_side, check) in enumerate(duty, start=1):
        cells = t[2].rows[i].cells
        cell_text(cells[1], human_side)
        cell_text(cells[2], ai_side)
        cell_text(cells[3], check)

    # 03 成本与时间
    cell_text(t[3].rows[1].cells[0], "全队合计约 80–90 小时（队长基线/实验/联调约 60h，队员复现/修复/产品化约 25–30h）")
    cell_text(t[3].rows[1].cells[1], "Qwen4-Max API 约 6–8 美元（含公开集复跑、扰动集与 Agent 10× Token 对照实验）；编程助手在订阅额度内")
    cell_text(t[3].rows[1].cells[2], "约 25–30 小时（主要节省在 60 条配置样板、155 项回归测试与前端重构）")
    cell_text(t[3].rows[1].cells[3], "正式评测 880 单元单次约 6 美元；未配密钥时可零成本降级运行")

    # 04 协作记录（按 Git 提交与真实协作时间线）
    log = [
        ("11.17–11.22", "全链路 Baseline 搭建与 60 条覆盖", "赛题说明、62 条规则原文、官方校验器（队长 → OpenCode / DeepSeek V4.1 Flash）",
         "产出感知/判定/版本三层骨架、40 个原语、60 条配置、扰动集与首版 UI（提交 3e11cb8..0e942e4）", "修改后采纳",
         "放弃端到端直判；修正零感知与遮挡混判，公开集达 63/64（Q=0.989）"),
        ("11.24", "标签信号自洽与标注用量入账", "二次走查发现的计数矛盾与 bbox 漏记问题（队长 → OpenCode）",
         "补齐 labels/label_count 矛盾降级逻辑，将 bbox_only 纳入 trace（提交 27a8a72、668eb7e）", "采纳",
         "保证缓存命中与真实调用的 trace 字段一致"),
        ("11.25–11.26", "队员 Review 与 R021/R050 攻关", "GitHub 基线代码、R021 四例原图、R050 表格返回（队员 → Codex；队长合入扩展）",
         "优化 policy 提示词与标签关系证据契约、修复 R050 JSON 解析，打出 64/64 通过的验证包（a91261e、c1ee882；主线合入 11d840e、e6fd2f4）", "修改后采纳",
         "公开集首次达 64/64（Q=1.000）；队长受启发新增 geometry_evidence 迁移 5 条几何规则"),
        ("11.28", "参考队员修复进行二轮增强", "队员分支的哈希/反馈/视觉改进思路（队员 c70b1eb..4d1f190；队长重构 df045f1、588ab58）",
         "实现推理前产物哈希强校验、反馈建议原文核验、局部横带遮挡像素检测及 R050 重试 trace 一致性", "修改后采纳",
         "回归测试扩至 115 项，公开集 64/64、公开标注 7.0/7"),
        ("11.29", "Agent 架构改造与同集对照实验", "主线流水线与公开开发集 64 单元（队长 → Codex 本地实验分支）",
         "构建多步自主规划/工具调用 Agent 审核框架并与确定性主线跑同题对照", "弃用",
         "实测 Agent 未带来准确率收益，反而新增 2 条误判，且耗时约 7 倍、调用与 Token 约 10 倍，果断放弃合入"),
        ("11.29", "Gemini 4 全库审查与稳定性加固", "全库源码、多材料合成反序用例、提交包结构（队长 → Google Gemini 4）",
         "修复单值 get() 顺序依赖并补对照证据；加 VLM 429/5xx/超时重试、坏记录单条隔离、CLI 续跑重试预算、依赖全锁定与无资料包 Web 启动（8c00355）", "采纳",
         "解决隐藏集批量运行断批与多材料顺序翻转隐患，测试增至 129 项"),
        ("12.03", "证据双核验、B001 治理与产品闭环", "评分细则过程/插件/体验项、UI 实操痛点（队员 → Codex）",
         "证据插件升级 v1.1.0（结构+参考事实/坐标双核验）；生成 B001 两版治理记录；补齐 UI 历史运行溯源、反馈预览、规则原文查看与评委体验文档（fdf708b..9dca863）", "修改后采纳",
         "补齐 L-FUNC-12、B-SOP 与双评委走查闭环，本地 154 项测试通过"),
        ("12.04", "终版分支合入联调与回归验收", "合并后的完整主线 + 真实 VLM 全量重跑（队长 → Google Gemini 4）",
         "定位并修复治理测试硬编码路径、整行遮挡标注漏合并字段名框、证据插件未剥离括号附注三处问题（提交 a9db65e）", "采纳",
         "155/155 测试全过，公开集 Q=1.000，标注恢复 7.0/7，content_unsupported=0"),
    ]
    ensure_data_rows(t[4], len(log))
    for i, (date, task, inp, out, result, note) in enumerate(log, start=1):
        cells = t[4].rows[i].cells
        cell_text(cells[0], str(i))
        cell_text(cells[1], date)
        cell_text(cells[2], task)
        cell_text(cells[3], inp)
        cell_text(cells[4], out)
        cell_text(cells[5], result)
        cell_text(cells[6], note)

    # 05 纠错记录
    fixes = [
        ("早期把“未读清/被遮挡”与“字段缺失”混同，零感知撞上 9 个 reject（假性 Q=0.184），遮挡扰动出现自信错判",
         "队长逐条核对真值并用 occlude 扰动集测试暴露",
         "严格拆分 absent / unreadable / label_obstructed，仅区域完整清晰且无该字段才判 reject，遮挡降级 ambiguous",
         "将反向扰动与无感知基线纳入回归验证", "1"),
        ("R021 初版把两字段可读且位置接近直接判为同标签，边界未知样本误判通过",
         "队员逐张比对官方 4 例原图、模型返回与规则原文发现",
         "拆分为边界证据描述 + 关系枚举 + 标签框包含 + 局部横带遮挡像素复核，证据不足保持 uncertain",
         "覆盖分签、缺项、遮挡、边界不明四类场景，严禁对单张公开图写特判", "3"),
        ("AI 生成的多步 Agent 架构在边界样本上反复自我推翻并强行定案，新增 2 条误判且耗时约 7×、Token 约 10×",
         "队长在本地用同一套 64 单元与模型参数做受控对照实验发现",
         "弃用 Agent 循环框架，坚持“单次结构化事实抽取 + 确定性判定树”架构",
         "任何架构升级先看同基准准确率、错误分布与调用成本，不为概念堆砌复杂度", "5"),
        ("通用检查器沿用 percept.get() 只取首个值，双材料一好一坏时结论随模型返回顺序翻转且缺对照证据",
         "队长结合 Gemini 4 审查构造正反序双材料合成用例实测暴露",
         "新增 values() 并按任务材料序全量校验，任一材料违规即 reject，证据先列违规项再附“（对照）”",
         "对单字段与双侧比较原语补齐正反序一致性回归测试", "6"),
        ("AI 初版治理材料回填直接写入冻结基线目录破坏 iterate 哈希，且体验文档写了“查看原文”但界面漏做按钮",
         "队员核对写入前后目录哈希，并按评委体验文档逐页实操界面发现",
         "撤销基线目录写入、交付文件独立存 docs/governance/；补齐单条规则原文接口与界面查看入口",
         "冻结基线严禁事后改写；所有操作文档发布前必须在真实界面逐步走通", "7"),
        ("分支合入后整行标注跳过了字段名框合并（遮挡题从 7.0 跌至 4.67），且新证据插件把括号附注连进字段值误报不支持",
         "队长合入后用真实 VLM 跑全量 infer / annotate / evaluate 交叉验收发现",
         "在整行标注分支补回 field_name_bbox 同行合并，并在证据插件提取字段值前剥离末尾括号说明",
         "跨分支合入不仅跑 mock 单测，必须重跑带真实模型的端到端评测与官方校验器", "8"),
    ]
    ensure_data_rows(t[5], len(fixes))
    for i, (err, found, fix, avoid, ref) in enumerate(fixes, start=1):
        cells = t[5].rows[i].cells
        cell_text(cells[0], str(i))
        cell_text(cells[1], err)
        cell_text(cells[2], found)
        cell_text(cells[3], fix)
        cell_text(cells[4], avoid)
        cell_text(cells[5], ref)

    # 06 小结
    cell_text(
        t[6].rows[0].cells[1],
        "快速把 60 条自然语言规则映射为结构化策略、批量补齐 155 项边界测试，以及把底层审核能力组织成评委可直观操作的界面与治理文档。"
    )
    cell_text(
        t[6].rows[1].cells[1],
        "①“看不清/被遮挡”与“不存在”的合规边界；② 视觉证据是否真能支撑结论（而非仅文件存在或坐标靠近）；"
        "③ 架构选型幻觉（如重型 Agent 反而降分增耗）与跨分支合并时的哈希/契约细节——这些必须由人回到规则原文与实测数据把关。"
    )
    cell_text(
        t[6].rows[2].cells[1],
        "从第一天就建立两人共享的“多材料反序 + 遮挡边界 + 基线哈希只读 + 真实模型端到端验收”四道自动闸门；"
        "由人先锁定业务判定契约与评分不变量，再让不同专长的 AI 工具分段实现与交叉审查。"
    )

    compact(doc, 9)
    cell_margins(doc)
    doc.save(str(OUT_AI))


if __name__ == "__main__":
    build_spec()
    build_ai_log()
    print("written:")
    print(" ", OUT_SPEC.name)
    print(" ", OUT_AI.name)
