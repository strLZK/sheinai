"""生成扰动集：只改图，不改规则、不改元数据、不改标签。

用途：检验 Q=1.0 里有多少是“真的读懂了”，有多少是“记住了这 64 张图的样子”。

三种扰动对应三种真实退化：
  rotate  手机拍歪 / 摆放不正
  scale   商品没拍满，四周留白
  jpeg    二次压缩，细笔画发糊

    python perturb/build.py [--rules B001]
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
DEV = ROOT / "O2_AI商品审核官_资料包" / "03_公开开发集"
OUT = ROOT / "perturb" / "data"


def corner_bg(img: Image.Image) -> tuple[int, int, int]:
    """取四角的中位色做背景，避免旋转后出现黑边。"""
    w, h = img.size
    pts = [(2, 2), (w - 3, 2), (2, h - 3), (w - 3, h - 3)]
    pixels = [img.getpixel(p) for p in pts]
    if isinstance(pixels[0], int):
        v = sorted(pixels)[len(pixels) // 2]
        return (v, v, v)
    return tuple(sorted(c[i] for c in pixels)[len(pixels) // 2] for i in range(3))


def v_rotate(img: Image.Image) -> Image.Image:
    bg = corner_bg(img)
    return img.rotate(2.5, resample=Image.Resampling.BICUBIC, expand=False, fillcolor=bg)


def v_scale(img: Image.Image) -> Image.Image:
    bg = corner_bg(img)
    w, h = img.size
    small = img.resize((int(w * 0.93), int(h * 0.93)), Image.Resampling.BICUBIC)
    canvas = Image.new("RGB", (w, h), bg)
    canvas.paste(small, ((w - small.width) // 2, (h - small.height) // 2))
    return canvas


def v_jpeg(img: Image.Image) -> Image.Image:
    import io

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=55)
    buf.seek(0)
    return Image.open(buf).convert("RGB")


def v_crop(img: Image.Image) -> Image.Image:
    """裁掉 3% 边缘：模拟“照片把包装边界裁掉了”，对应 R001 的考点。"""
    w, h = img.size
    dx, dy = int(w * 0.03), int(h * 0.03)
    return img.crop((dx, dy, w - dx, h - dy))


def _patch(img: Image.Image, bbox: tuple[float, float, float, float], fill) -> Image.Image:
    from PIL import ImageDraw

    w, h = img.size
    x1, y1, x2, y2 = bbox
    pad = 0.01
    box = (int((x1 - pad) * w), int((y1 - pad) * h), int((x2 + pad) * w), int((y2 + pad) * h))
    out = img.copy()
    ImageDraw.Draw(out).rectangle(box, fill=fill)
    return out


def v_erase(img: Image.Image, bbox=None) -> Image.Image:
    """用背景色抹掉字段：像素上等于“这里本来就没印字”。"""
    return _patch(img, bbox, corner_bg(img)) if bbox else img


def v_occlude(img: Image.Image, bbox=None) -> Image.Image:
    """用灰色色块盖住字段：看起来就是“被遮挡”，正确结论应是不可读。"""
    if not bbox:
        return img
    return _patch(img, bbox, (150, 150, 150))


VARIANTS = {"rotate": v_rotate, "scale": v_scale, "jpeg": v_jpeg,
            "crop": v_crop, "erase": v_erase, "occlude": v_occlude}
NEEDS_BBOX = {"erase", "occlude"}


def field_bbox(unit_gold: dict | None, material_id: str):
    """从公开标签里取“型号/材料编号”行的 bbox，用于精确遮挡。

    只用于**造测试图**，绝不进入推理路径。
    """
    if not unit_gold:
        return None
    for prefer in ("型号", "材料编"):
        for ev in unit_gold.get("evidence", []):
            if ev.get("material_id") != material_id:
                continue
            for fact in ev.get("visible_facts", []):
                if fact.get("bbox") and str(fact.get("text", "")).startswith(prefer):
                    return tuple(fact["bbox"])
    return None


def rows(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rules", default="B001", help="逗号分隔的 rule_id；默认只取 B001")
    args = ap.parse_args()
    wanted = {x.strip() for x in args.rules.split(",") if x.strip()}

    tasks = [t for t in rows(DEV / "inputs" / "audit_inputs.jsonl") if t["rule_id"] in wanted]
    gold = {g["audit_unit_id"]: g for g in rows(DEV / "references" / "audit_gold.jsonl")}
    if not tasks:
        raise SystemExit(f"no units for rules {wanted}")

    if OUT.exists():
        shutil.rmtree(OUT)

    summary = {}
    for name, fn in VARIANTS.items():
        base = OUT / name
        (base / "inputs").mkdir(parents=True)
        out_tasks = []
        for task in tasks:
            materials = []
            for m in task["materials"]:
                src = DEV / "inputs" / m["relative_path"]
                dst_rel = f"assets/{task['sample_id']}/{Path(m['relative_path']).stem}-{name}.png"
                dst = base / "inputs" / dst_rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                bbox = field_bbox(gold.get(task["audit_unit_id"]), m["material_id"]) if name in NEEDS_BBOX else None
                with Image.open(src) as im:
                    img = im.convert("RGB")
                    out_img = fn(img, bbox) if name in NEEDS_BBOX else fn(img)
                    out_img.save(dst, format="PNG")
                materials.append({**m, "relative_path": dst_rel, "media_type": "image/png"})
            out_tasks.append({**task, "materials": materials})

        (base / "inputs" / "audit_inputs.jsonl").write_text(
            "".join(json.dumps(t, ensure_ascii=False) + "\n" for t in out_tasks), encoding="utf-8")
        refs = [gold[t["audit_unit_id"]] for t in out_tasks]
        (base / "references").mkdir()
        (base / "references" / "audit_gold.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in refs), encoding="utf-8")
        summary[name] = len(out_tasks)
        print(f"{name}: {len(out_tasks)} units -> {base}")

    (OUT / "manifest.json").write_text(
        json.dumps({"rules": sorted(wanted), "variants": summary}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
