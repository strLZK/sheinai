"""生成方案报告用的架构图（PIL，无第三方绘图依赖）。"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parents[1] / "提交报告" / "_assets" / "architecture.png"
FONT = "C:/Windows/Fonts/msyh.ttc"
BOLD = "C:/Windows/Fonts/msyhbd.ttc"

W, H = 1720, 980
INK = (28, 31, 35)
LINE = (120, 128, 138)
FILL = (247, 249, 250)
BRAND = (15, 118, 110)
BRAND_FILL = (236, 253, 245)


def font(size: int, bold: bool = False):
    return ImageFont.truetype(BOLD if bold else FONT, size)


def box(draw, xy, title, lines, accent=False):
    x1, y1, x2, y2 = xy
    draw.rounded_rectangle(xy, radius=14, fill=BRAND_FILL if accent else FILL,
                           outline=BRAND if accent else (203, 213, 225), width=3)
    draw.text((x1 + 20, y1 + 14), title, font=font(26, True), fill=BRAND if accent else INK)
    y = y1 + 58
    for line in lines:
        draw.text((x1 + 20, y), line, font=font(21), fill=(55, 65, 81))
        y += 32


def arrow(draw, start, end, width=3):
    draw.line([start, end], fill=LINE, width=width)
    (x1, y1), (x2, y2) = start, end
    dx, dy = x2 - x1, y2 - y1
    length = max((dx * dx + dy * dy) ** 0.5, 1)
    ux, uy = dx / length, dy / length
    size = 14
    left = (x2 - ux * size - uy * size * 0.6, y2 - uy * size + ux * size * 0.6)
    right = (x2 - ux * size + uy * size * 0.6, y2 - uy * size - ux * size * 0.6)
    draw.polygon([end, left, right], fill=LINE)


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)

    d.text((60, 40), "O2 审核链路：感知只读事实，判定只认规则", font=font(36, True), fill=INK)
    d.text((60, 92), "结论 = f(规则配置, 输入事实)；模型不参与判定，引用由条款索引解析",
           font=font(22), fill=(90, 98, 110))

    box(d, (60, 150, 720, 270), "输入",
        ["规则包：B001 两版本 + R001–R060（62 条）",
         "任务：申报信息 + 包装图 / 附签 / 证明文件"])
    box(d, (780, 150, 1240, 270), "build：规则编译",
        ["规则 → 可执行策略（39 个原语组合）",
         "条款索引 104 条（sha256 冻结）+ manifest"])
    box(d, (1290, 150, 1680, 270), "版本隔离",
        ["3.0 / 3.1 独立产物",
         "artifact_version = 内容哈希"], accent=True)

    box(d, (60, 340, 780, 520), "感知层（只读事实，不做判断）",
        ["云 VLM：字段值 / bbox / 边界 / 遮挡 / 颜色 / 计数",
         "严格区分：缺失 ≠ 不可读 ≠ 被遮挡",
         "输出结构化 JSON；单单元失败记 error，不伪造结论"], accent=True)
    box(d, (840, 340, 1200, 520), "感知缓存",
        ["图片哈希+规则版本+prompt",
         "同一输入同一输出；重跑零成本"])
    box(d, (1240, 340, 1680, 520), "证据装配",
        ["(material_id, page_index, fact, bbox)",
         "rule_quote 必须命中条款索引，防编造"])

    box(d, (60, 590, 900, 770), "判定树（只判定，不看图）",
        ["适用性 → 冲突/例外 → 已证实不满足 → 影响结论的未知 → 全部满足",
         "39 个原子检查器按规则配置执行；规则版本由任务字段指定",
         "三态：pass / reject / ambiguous；调用失败记 error（label=null）"], accent=True)
    box(d, (960, 590, 1680, 770), "iterate（受控升级）",
        ["建议 → 用原文裁定：accept / reject / no_change",
         "只重建受影响产物；保护集不回归才允许激活",
         "失败保留 baseline，可回滚"])

    box(d, (60, 840, 900, 940), "输出（协议 1.3.1）",
        ["pass / reject / ambiguous + 证据 + rule_quote + artifact_version"])
    box(d, (960, 840, 1680, 940), "评测",
        ["本地 Q = 0.7A + 0.3U；双插件：结论质量 / 证据依据"])

    arrow(d, (390, 270), (390, 340))
    arrow(d, (780, 210), (900, 210))
    arrow(d, (1240, 210), (1290, 210))
    arrow(d, (420, 520), (420, 590))
    arrow(d, (780, 430), (840, 430))
    arrow(d, (900, 680), (960, 680))
    arrow(d, (480, 770), (480, 840))
    arrow(d, (900, 890), (960, 890))

    img.save(OUT, dpi=(300, 300))
    print("figure ->", OUT)


if __name__ == "__main__":
    main()
