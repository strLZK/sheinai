"""生成方案报告正文（不含作品说明单），并输出 PDF 供合并。"""
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

BASE = Path(__file__).resolve().parents[1] / "提交报告"
OUT_DOCX = BASE / "_assets" / "_body.docx"
FIG = BASE / "_assets" / "architecture.png"

HEAD = RGBColor(0x0F, 0x3D, 0x3A)
MUTED = RGBColor(0x55, 0x5F, 0x6D)


def setup(doc: Document) -> None:
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21.0), Cm(29.7)
    section.left_margin = section.right_margin = Cm(2.0)
    section.top_margin = section.bottom_margin = Cm(1.9)
    style = doc.styles["Normal"]
    style.font.name = "等线"
    style.font.size = Pt(10.5)
    style.element.rPr.rFonts.set(qn("w:eastAsia"), "等线")
    style.paragraph_format.line_spacing = 1.35
    style.paragraph_format.space_after = Pt(4)


def h1(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(10)
    p.paragraph_format.space_after = Pt(4)
    run = p.add_run(text)
    run.font.size = Pt(14)
    run.font.bold = True
    run.font.color.rgb = HEAD
    pPr = p._p.get_or_add_pPr()
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "6")
    bottom.set(qn("w:color"), "9FB8B4")
    borders.append(bottom)
    pPr.append(borders)


def h2(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(6)
    p.paragraph_format.space_after = Pt(2)
    run = p.add_run(text)
    run.font.size = Pt(11.5)
    run.font.bold = True
    run.font.color.rgb = HEAD


def para(doc: Document, text: str, size: float = 10.5) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.first_line_indent = Pt(21)
    run = p.add_run(text)
    run.font.size = Pt(size)


def bullets(doc: Document, items: list[str]) -> None:
    for item in items:
        p = doc.add_paragraph(style="List Bullet")
        p.paragraph_format.space_after = Pt(2)
        run = p.add_run(item)
        run.font.size = Pt(10.5)


def caption(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run(text)
    run.font.size = Pt(8.5)
    run.font.color.rgb = MUTED


def table(doc: Document, header: list[str], rows: list[list[str]], widths: list[float],
          size: float = 9) -> None:
    t = doc.add_table(rows=1, cols=len(header))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, text in enumerate(header):
        cell = t.rows[0].cells[i]
        cell.text = ""
        run = cell.paragraphs[0].add_run(text)
        run.font.size = Pt(size)
        run.font.bold = True
        shading = OxmlElement("w:shd")
        shading.set(qn("w:fill"), "EDF7F4")
        cell._tc.get_or_add_tcPr().append(shading)
    for row in rows:
        cells = t.add_row().cells
        for i, text in enumerate(row):
            cells[i].text = ""
            run = cells[i].paragraphs[0].add_run(text)
            run.font.size = Pt(size)
    for row in t.rows:
        for i, width in enumerate(widths):
            row.cells[i].width = Cm(width)
    doc.add_paragraph().paragraph_format.space_after = Pt(0)


def build() -> None:
    doc = Document()
    setup(doc)

    h1(doc, "一、业务理解与关键约束")
    para(doc, "商家向平台提交商品申报信息、包装实拍图、附签和关联证明文件，平台需要判断"
              "这些材料是否满足指定规则，并为每个结论留下可回查的事实与证据。真正的难点不在"
              "“识别文字”，而在三处材料的交叉核对：同一件商品要在图、签、证之间对得上型号与"
              "材料编号；规则之间互相牵连；遇到冲突或看不清时，还要区分“不满足”与“不确定”。")
    para(doc, "我们把题目的约束归纳为四条，它们直接决定了方案形态：")
    bullets(doc, [
        "规则是文本且会更新：60 条进阶规则 + B001 两个版本，必须能低成本地变成可执行逻辑；",
        "版本必须隔离：同一张 90 mm 附签图，在 3.0 下是 pass、在 3.1 下是 reject，不能“取最新版本”；",
        "结论只有三态：pass / reject / ambiguous；工具失败必须记 error，不能伪装成 ambiguous；",
        "证据必须可回查：材料、源页码、事实、版本与运行轨迹要能对应上，引用不能由模型自由生成。",
    ])
    para(doc, "因此我们放弃“端到端大模型直接给结论”：它在边界、遮挡和版本差异上不可控，也无法解释"
              "为什么判成 reject。取而代之的是“感知只读事实、判定只认规则”的分工，"
              "模型输出的是可核验的事实而不是业务结论。")

    h1(doc, "二、方案总览")
    doc.add_picture(str(FIG), width=Cm(17.0))
    caption(doc, "图 1  O2 审核链路：感知、判定、版本与迭代的职责边界")
    para(doc, "整条链路由五类命令串起来，与协议 1.3.1 一一对应：")
    table(doc,
          ["命令", "输入 → 输出", "职责"],
          [["build", "规则包 → 策略产物 + 条款索引 + manifest", "把规则编译成数据，冻结哈希"],
           ["infer", "任务 → pass / reject / ambiguous + 证据", "感知事实、执行判定树、装配证据"],
           ["annotate", "标注目标 → 值 / 状态 / 结论 / bbox", "复用同一套感知与判定"],
           ["iterate", "反馈包 → 候选版本 + 决策报告", "用原文裁定建议，只重建受影响产物"],
           ["evaluate", "输出 + 真值 → 插件报告", "结论质量与证据依据，独立进程隔离"]],
          [2.0, 6.4, 8.4])
    para(doc, "四个设计决定贯穿全文：规则即数据（改一条规则只改配置）、证据即外键"
              "（rule_quote 必须命中条款索引）、版本即哈希（产物版本由内容决定）、"
              "失败即隔离（单单元异常不污染批次）。")

    h1(doc, "三、规则可执行化")
    h2(doc, "3.1 原子检查器 + 规则配置")
    para(doc, "60 条规则如果各写一段代码，既无法复用也无法增量更新。我们把判定能力拆成 39 个"
              "原子检查器，规则只声明“用哪些检查器、参数是什么、失败对应什么结论”。例如 R041 的"
              "全部实现就是一条配置：")
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.6)
    run = p.add_run('{"type": "weight_diff", "fields": ["正面重量","背面重量"], "tolerance": 0.01}')
    run.font.name = "Consolas"
    run.font.size = Pt(9)
    run.font.color.rgb = RGBColor(0x1F, 0x4E, 0x4A)
    para(doc, "39 个原语按能力分为五组，规则按需组合：")
    table(doc,
          ["能力组", "代表原语", "覆盖的典型考点"],
          [["字段与文本", "field_present / field_regex / text_contains / text_order",
            "字段缺失、编号格式、警示语缺字、步骤顺序"],
           ["数值与单位", "numeric / numeric_pair / range_contains / percent_sum / weight_diff",
            "容量 L↔mL、净重≤总重、区间包含、百分比合计"],
           ["日期与版本", "date_pair / date_window / version_match / version_prefix",
            "起止日有序、生产后 30 天、版本精确、OLD-/NEW- 前缀"],
           ["结构与关联", "set_equals / unique_serials / three_way / declared_pairs / spec_match",
            "型号集合、序列号唯一、三方编号、组件配对"],
           ["视觉与几何", "visual_flag / visual_value / occlusion / cut_crossing / dot_color",
            "边界、遮挡、空心圆、切线穿越、颜色编码"]],
          [3.0, 7.8, 6.0])
    para(doc, "这样做的直接收益：新增一条规则通常只是十几行 JSON；改动影响面可枚举；"
              "同一能力被多条规则复用时不需要复制代码。")

    h2(doc, "3.2 判定树与三态语义")
    para(doc, "所有检查器共享同一棵判定树，顺序按总则固定：适用性 → 单条规则的冲突/例外 → "
              "已证实不满足 → 影响结论的未知 → 全部满足。这个顺序本身就是考点：只要存在已证实的"
              "不满足项，其他未识别项就不能把 reject 改成 ambiguous；而 B001 第 5 项的"
              "材料冲突优先级又高于一般的不满足项。")
    table(doc,
          ["情形", "applicability", "label", "说明"],
          [["明确不适用", "not_applicable", "pass", "规则不施加约束"],
           ["适用条件无法判断", "unknown", "ambiguous", "记录缺失条件"],
           ["已适用，但决定性证据不足", "applicable", "ambiguous", "看不清 ≠ 不满足"],
           ["调用失败 / 超时", "—", "error (label=null)", "不得伪造业务结论"]],
          [5.2, 3.6, 3.2, 4.8])

    h2(doc, "3.3 条款索引：引用是外键，不是写作")
    para(doc, "build 阶段把总则、口径补充与 62 条规则切成 104 条可引用条款，每条带 sha256。"
              "判定时按 reason_code 查 cite_map，把原文填进 evidence.rule_quote；证据插件再校验"
              "该引文必须是索引中的精确子串。模型全程不接触原文，因此不会编造条款；"
              "公开集 64 个单元上，不可核验引用为 0。")

    h1(doc, "四、感知层设计")
    para(doc, "感知层只回答“图上写着什么、能看到什么”，不回答“是否合规”。它输出结构化 JSON："
              "字段值（型号、材料编号、日期、重量等）、bbox，以及边界是否完整、是否遮挡、"
              "颜色、图标数量等判断。判定层完全不看图，因此规则改动不需要重新调 prompt。")
    para(doc, "最容易出错的是三件事的区分，我们在数据结构和提示词上分别做了约束：")
    table(doc,
          ["情况", "感知信号", "判定结果"],
          [["区域清晰、字段确实不存在", "missing_fields", "reject（确认缺失）"],
           ["字迹模糊、无法辨认", "readable=false", "ambiguous（证据不足）"],
           ["被物体/色块遮挡", "label_obstructed=true", "ambiguous（不得判缺失）"]],
          [6.0, 5.2, 5.6])
    para(doc, "模型选型上，主模型为 Qwen4-Max（多模态、支持中文细字识别），调用时关闭思考模式、"
              "temperature=0；缓存键由“模型 + prompt + 规则版本 + 每张图的字节哈希”组成，"
              "保证同输入同输出、且 3.0/3.1 不会串缓存。单单元异常只影响该单元，记为 error。")

    h1(doc, "五、实验与结果")
    h2(doc, "5.1 公开集")
    para(doc, "公开开发集共 64 个单元（B001 20 个，10 条代表规则 40 个，R050 补 4 个）。"
              "本地评测直接复用官方 contracts.py / quality.py 的口径，参考输出可复现 Q=1.000。")
    table(doc,
          ["指标", "零感知（纯规则）", "接入视觉模型", "说明"],
          [["总体 Q（微平均）", "0.055", "1.000", "64/64 单元联合正确"],
           ["B001 3.0 / 3.1", "0.173 / 0.173", "1.000 / 1.000", "版本隔离生效"],
           ["进阶规则块（10 条）", "0.00 / 16", "16.00 / 16", "按规则求均值"],
           ["invalid / error", "0 / 0", "0 / 0", "单单元错误隔离"]],
          [5.4, 4.4, 4.0, 3.0])
    h2(doc, "5.2 迭代过程")
    table(doc,
          ["阶段", "改动", "B001 Q", "结论"],
          [["v0", "纯规则（无视觉）", "0.173", "证明链路可用，但不看图不能定案"],
           ["v1", "接入 Qwen4-Max", "0.587", "字段读到了，缺“缺失/不可读”的区分"],
           ["v2", "增加 missing_fields 与 material_context 兜底", "0.897", "载体与缺失语义修正"],
           ["v3", "非法日期按 reject 处理", "1.000", "与规则原文一致"]],
          [2.2, 8.2, 3.0, 3.4])
    h2(doc, "5.3 稳健性")
    para(doc, "为防止“记住这 64 张图”，我们用公开图生成六种扰动（只改像素，规则、元数据与真值不变）：")
    table(doc,
          ["扰动", "模拟什么", "Q", "自信错判"],
          [["rotate / scale / crop", "拍歪、没拍满、裁边", "1.000", "0"],
           ["jpeg（quality 55）", "二次压缩发糊", "1.000", "0"],
           ["occlude（灰块遮挡）", "字段被遮住", "0.277", "0"],
           ["erase（背景色擦除）", "字段没印", "0.277", "1"]],
          [5.0, 6.2, 3.0, 3.0])
    para(doc, "遮挡下 Q 下降是正确行为：信息确实不在图里。真正的衡量标准是“自信错判”——"
              "输出确定结论但答案是错的。occlude 下该指标为 0，说明系统在看不见时选择 ambiguous，"
              "而不是猜一个答案。erase 的 1 例错判我们保留不修：像素上那就是一张没印型号的标签。")

    h1(doc, "六、版本隔离与迭代")
    para(doc, "B001 的 3.0 与 3.1 只有一处差异（小包装阈值 100 mm → 80 mm），但它会让同一张图"
              "得到相反结论：")
    table(doc,
          ["任务版本", "包装最长边", "载体要求", "结论"],
          [["3.0", "90 mm", "< 100 mm，可用附签", "pass"],
           ["3.1", "90 mm", "≥ 80 mm，须在外包装", "reject"]],
          [3.0, 3.4, 7.0, 3.4])
    para(doc, "实现上是四层隔离：两份独立产物（B001@3.0 / B001@3.1）、内容哈希 artifact_version、"
              "按任务字段选择版本（不取最新）、缓存键包含版本。组织方会用隐藏集里的版本对照组成组校验，"
              "任一组员不合法或结论错误，整组不得分。")
    para(doc, "迭代不是“改代码”，而是“用原文裁定建议”。实测三条建议的处理：")
    table(doc,
          ["教师建议", "决策", "依据"],
          [["阈值应为 100 mm", "accept", "B001@3.0#2 明确 100 mm，当前配置 110 不一致"],
           ["建议改成 90 mm 更合理", "reject", "原文无 90 mm；不得自行新增阈值"],
           ["记得检查页码", "no_change", "该条与当前实现一致，改动只增加风险"]],
          [6.0, 2.6, 8.2])
    para(doc, "采纳时只重建受影响的那一条产物并重算 manifest，其余 61 条复用原哈希；"
              "候选是否激活由保护集是否回归决定，失败则保留 baseline。")

    h1(doc, "七、局限与后续工作")
    bullets(doc, [
        "覆盖：60 条规则已全部实现，但只有 10 条有公开样例，其余依靠合成测试；隐藏集换版式仍是主要风险。",
        "感知：边界、遮挡、颜色、计数等判断仍依赖模型；R021 改为“关系枚举 + 边界证据 + 坐标包含”三重校验后，公开集已全对，但模型坚持“同一标签”时仍可能误判。",
        "迭代：目前只识别数值型参数补丁，其他建议只能 no_change / defer，可扩展为补丁 DSL。",
        "隔离：插件是进程级隔离，未做容器与网络隔离；如评测要求无网络运行，需补 Dockerfile。",
        "成本：单单元约 0.007 美元、8 秒；880 个正式单元约 6 美元，可在评测预算内复现。",
    ])
    para(doc, "下一步优先做两件事：一是把 42 条无样例规则逐条与原文再对一遍，并为高风险视觉规则"
              "补合成用例；二是把 iterate 的补丁能力从“数值参数”扩展到“字段清单与规则引用”，"
              "让更多正确建议能够被真正采纳。")

    doc.save(str(OUT_DOCX))
    print("body ->", OUT_DOCX)


if __name__ == "__main__":
    build()
