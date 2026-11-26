"""按官方模板生成两份提交文档（Word）。"""
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.shared import Cm, Pt

BASE = Path(__file__).resolve().parents[1] / "提交报告"
OUT_SPEC = BASE / "作品说明单-能跑就行队-O2.docx"
OUT_AI = BASE / "AI协作记录-能跑就行队-O2.docx"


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
                    pf.line_spacing = 1.0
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
        pf.line_spacing = 1.0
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


def strip_hints(doc, prefixes: tuple[str, ...]) -> None:
    for para in list(doc.paragraphs):
        text = para.text.strip()
        if text and any(text.startswith(p) for p in prefixes):
            para._element.getparent().remove(para._element)


def build_spec() -> None:
    doc = Document(str(BASE / "作品说明单模板.docx"))
    strip_hints(doc, ("详细的分工、纠错和成本",))
    t = doc.tables

    # 封面：去掉模板提示语，只留标题
    cell_text(t[0].rows[0].cells[0],
              "SHEIN AI 创新挑战赛 · 作品说明单\nO2 AI 商品审核官 · 队伍：能跑就行队")

    # 01 队伍与赛题
    cell_text(t[1].rows[0].cells[1], "能跑就行队")
    cell_text(t[1].rows[0].cells[3], "O2 AI 商品审核官")
    cell_text(t[1].rows[1].cells[1], "1 人（单人参赛）")
    cell_text(t[1].rows[2].cells[1],
              "规则工程与判定树 / 感知与证据 / 产品与评测 / 报告与复现，均由本人完成。")

    # 02 一句话概述
    cell_text(t[2].rows[0].cells[0],
              "把 60 条自然语言审核规则编译成可执行策略：模型只读事实，程序判定，结论带可回查证据。")

    # 03 业务问题
    cell_text(t[3].rows[0].cells[0],
              "审核要同时对得上图、签、证三处材料，规则多且互相牵连，还要区分“已证实不满足”"
              "与“看不清所以不确定”。我们抓住三点：规则是数据而非提示词；结论必须能指回材料与源页码；"
              "版本必须隔离可回滚。放弃端到端大模型直接下结论——边界与遮挡不可控且无法解释。")

    # 04 方法
    cell_text(t[4].rows[0].cells[0],
              "感知与判定分离：感知层只抽事实（字段值、bbox、边界/遮挡/颜色/计数），"
              "判定层用 17 个原子检查器 + 规则配置，按“适用性 → 冲突 → 已证实不满足 → 未知 → 通过”出结论。"
              "60 条规则全部配置化，改一条只重建该条产物；条款索引把结论挂到原文（sha256 冻结）；"
              "B001 3.0/3.1 按内容哈希隔离。")

    # 05 关键结果
    rows = [
        ("公开开发集 审核质量 Q", "零感知纯规则 0.055", "1.000（64/64 正确）",
         "eval/local.py 复算；reports/p2-final.json"),
        ("B001 两版本 Q", "0.173 / 0.173", "1.000 / 1.000", "同上，按规则分组统计"),
        ("标注证据（公开 3 目标）", "—", "7.00 / 7", "quality.score_annotations；out/ann.jsonl"),
        ("扰动测试（20 单元）", "原始 Q=1.000", "几何/压缩 0 损失；遮挡下自信错判 0",
         "perturb/ 六种扰动，report.json"),
    ]
    for i, (metric, base, ours, how) in enumerate(rows, start=1):
        cells = t[5].rows[i].cells
        cell_text(cells[0], metric)
        cell_text(cells[1], base)
        cell_text(cells[2], ours)
        cell_text(cells[3], how)

    # 06 如何复现
    cell_text(t[6].rows[0].cells[1],
              "Windows 11 / Python 3.10.11；主体仅用标准库，扰动集生成需要 Pillow；"
              "视觉模型为 Qwen4-Max（DashScope OpenAI 兼容接口）。")
    cell_text(t[6].rows[1].cells[1],
              "1) cp .env.example .env（填 apikey/base_url/model_name）\n"
              "2) python app.py build --rules <rules> --config <config> --out build --force\n"
              "3) python app.py infer --input <inputs> --artifacts build --out out/pred.jsonl "
              "--perceiver vlm --data-root <inputs> --cache out/cache\n"
              "4) python app.py annotate --input <inputs> --targets <targets> --artifacts build "
              "--out out/ann.jsonl --perceiver vlm --data-root <inputs>\n"
              "5) python eval/local.py --inputs <inputs> --references <gold> --predictions out/pred.jsonl\n"
              "6) python ui/server.py --port 8765；temperature=0，64 单元约 9 分钟。")
    cell_text(t[6].rows[2].cells[1],
              "代码：本项目仓库（app.py / audit/ / plugins/ / ui/ / eval/）；\n"
              "结果：out/pred-final.jsonl、out/ann.jsonl、perturb/report.json；\n"
              "界面：http://127.0.0.1:8765（本地启动）。")
    cell_text(t[6].rows[3].cells[1],
              "需自备模型 API Key（只放在 .env，不进提交包）；无模型时退化为纯规则，"
              "需要视觉判断的单元输出 applicable+ambiguous；42 条规则没有公开样例，"
              "其泛化只能靠合成测试。")

    # 07 一页看点
    cell_text(t[7].rows[0].cells[0],
              "三个数字：公开 64 单元 Q=1.000、B001 两版本 Q=1.000、标注 7/7。\n"
              "三个设计：规则即数据（60 条只改配置）、证据即外键（rule_quote 必须命中条款索引）、"
              "版本即哈希（3.0/3.1 同时可用、互不覆盖）。\n"
              "一个可追问点：R005 遮挡补证我们不看模型对“像不像”的主观判断，而是比对关联键"
              "（材料编号）——这条改动把该项从 0.45 提到 1.00，也是我们认为最值得评审关注的设计。")

    # 08 局限
    cell_text(t[8].rows[0].cells[0],
              "① 42 条规则无公开样例，隐藏集版式变化仍是主要风险；\n"
              "② 边界、遮挡、颜色等视觉判断仍依赖模型；R021 已改为“关系枚举 + 边界证据 + 坐标包含”三重校验，但模型坚持“同一标签”时仍可能误判；\n"
              "③ iterate 目前只识别数值型参数补丁，其余建议只能 no_change/defer；\n"
              "④ 插件为进程级隔离，非容器级；需自备模型与网络。")

    # 09 AI 工具与来源
    tools = [
        ("Qwen4-Max（DashScope 兼容模式）", "视觉事实抽取：字段、bbox、遮挡/边界/颜色判断", "商用 API"),
        ("OpenCode（DeepSeek V4.1 Flash 驱动）", "方案设计、编码、测试、文档起草", "开发工具"),
        ("官方校验器 contracts.py / quality.py", "评分口径本地复算", "赛事公开资料（逐字节拷贝）"),
    ]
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

    # 01 工具与模型
    rows = [
        ("Qwen4-Max（qwen4-max，DashScope 兼容模式）", "视觉字段抽取与视觉判断（遮挡/边界/颜色/计数）", "本人", "开发期约 3–5 美元"),
        ("OpenCode（DeepSeek V4.1 Flash 驱动）", "方案澄清、代码生成与重构、测试编写、文档排版", "本人", "工具订阅内，无额外按量费用"),
        ("官方校验器 contracts.py / quality.py", "本地复算评分口径", "本人", "无（赛事公开资料）"),
    ]
    for i, row in enumerate(rows, start=1):
        for j, value in enumerate(row):
            cell_text(t[1].rows[i].cells[j], value)

    # 02 分工概览
    duty = [
        ("本人负责规则语义、判定树设计与最终判断；AI 负责梳理规则族、给出检查器拆分建议",
         "逐条对照规则原文确认，AI 的每条建议都要能指出依据"),
        ("本人负责架构与关键实现；AI 负责生成初稿、重构和批量配置", "跑全套回归测试与公开集回归，分数下降即回退"),
        ("本人设计扰动与合成用例；AI 负责生成与执行", "人工确认判定语义，不接受“只对样例成立”的修改"),
        ("本人确定结论与数字；AI 负责草稿与排版", "所有数字回溯到 reports/ 与命令输出"),
    ]
    for i, (ai_side, check) in enumerate(duty, start=1):
        cells = t[2].rows[i].cells
        cell_text(cells[1], "本人")
        cell_text(cells[2], ai_side)
        cell_text(cells[3], check)

    # 03 成本与时间
    cell_text(t[3].rows[1].cells[0], "约 55 小时（单人）")
    cell_text(t[3].rows[1].cells[1], "约 3–5 美元（公开集与扰动测试）")
    cell_text(t[3].rows[1].cells[2], "约 15–20 小时")
    cell_text(t[3].rows[1].cells[3], "正式评测 880 单元预估约 6 美元；无模型时为零成本降级运行")

    # 04 协作记录
    log = [
        ("11.17", "读懂题目与评分结构", "赛题说明、规则包、评分细则", "建议“感知/判定/版本”三层架构", "修改后采纳", "保留“规则即数据”，删去端到端方案"),
        ("11.20", "对齐评分口径", "官方 contracts.py / quality.py", "本地评测脚本与测试骨架", "采纳", "参考输出本地 Q=1，口径一致"),
        ("11.21", "B001 判定树", "B001 原文与 20 个样例", "三态判定与检查器拆分", "修改后采纳", "修正“缺失 vs 不可读”混判"),
        ("11.21", "抗扰动验证", "公开图与真值", "六种扰动生成器与对照表", "采纳", "暴露遮挡被误判为缺失"),
        ("11.22", "补齐 60 条规则", "42 条规则原文", "10 个新原语与 42 条策略", "修改后采纳", "全部经合成测试，未在公开集调参"),
        ("11.22", "产品化与中断恢复", "验收细则 16 项操作", "单页 UI 与任务状态机", "采纳", "杀进程后 3/6 → 6/6，0 重复"),
    ]
    for i, (date, task, inp, out, result, note) in enumerate(log, start=1):
        cells = t[4].rows[i].cells
        cell_text(cells[1], date)
        cell_text(cells[2], task)
        cell_text(cells[3], inp)
        cell_text(cells[4], out)
        cell_text(cells[5], result)
        cell_text(cells[6], note)

    # 05 纠错记录
    fixes = [
        ("文本调用返回空字符串", "接口自检发现 completion 全是 reasoning_tokens", "请求里关闭思考模式（enable_thinking=false）", "所有模型调用固定采样参数，并在自检脚本中覆盖", "3"),
        ("零感知把“已提交但未读”判成“未提交”，Q 假性 0.184", "逐条对照真值核对，发现 9 个 reject 是撞上的", "区分 absent / unreadable，只有确认缺失才判 reject", "增加反向测试（遮挡、擦除两类扰动）", "3"),
        ("遮挡字段被判成“缺失”", "扰动集 occlude 暴露 3 例自信错判", "感知层新增 label_obstructed，遮挡时降为 ambiguous", "遮挡专项用例纳入回归", "4"),
    ]
    for i, (err, found, fix, avoid, ref) in enumerate(fixes, start=1):
        cells = t[5].rows[i].cells
        cell_text(cells[1], err)
        cell_text(cells[2], found)
        cell_text(cells[3], fix)
        cell_text(cells[4], avoid)
        cell_text(cells[5], ref)

    # 06 小结
    cell_text(t[6].rows[0].cells[1],
              "把规则包快速变成可执行结构、生成大量合成用例、以及在重构时保持一致风格。")
    cell_text(t[6].rows[1].cells[1],
              "对“看不见”和“不存在”的区分、对样例的过度拟合倾向、以及任何没有原文依据的阈值。"
              "这些必须人工按规则原文把关。")
    cell_text(t[6].rows[2].cells[1],
              "更早建立扰动集和合成用例，把“修一个样例”改成“修一类语义”，减少返工。")

    compact(doc, 9)
    cell_margins(doc)
    doc.save(str(OUT_AI))


if __name__ == "__main__":
    build_spec()
    build_ai_log()
    print("written:")
    print(" ", OUT_SPEC.name)
    print(" ", OUT_AI.name)
