"""模型连通性 + 多模态自检。

用法：
    python tools/check_model.py            # 文本 + 识图各一次
    python tools/check_model.py --unit u…  # 指定 B001 单元做识图

只读 .env 里的 apikey / base_url / model_name，不打印密钥。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEV = ROOT / "O2_AI商品审核官_资料包" / "03_公开开发集"


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def mask(s: str) -> str:
    return "***" if len(s) <= 8 else s[:4] + "***" + s[-2:]


def rows(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def call(base: str, key: str, payload: dict, timeout: int = 180) -> tuple[dict | None, str, float]:
    url = base.rstrip("/") + "/chat/completions"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
    )
    started = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.load(resp), "", time.monotonic() - started
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        return None, f"HTTP {exc.code}: {body[:500]}", time.monotonic() - started
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}", time.monotonic() - started


def pick_unit(unit_id: str | None) -> dict:
    tasks = rows(DEV / "inputs" / "audit_inputs.jsonl")
    b001 = [t for t in tasks if t["rule_id"] == "B001"]
    if unit_id:
        for t in b001:
            if t["audit_unit_id"] == unit_id:
                return t
    # 优先选同时有包装图与证明文件的单元
    for t in b001:
        roles = {m["role"] for m in t["materials"]}
        if "package_photos" in roles and "certificate_pages" in roles:
            return t
    return b001[0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--unit", default=None)
    args = ap.parse_args()

    load_env(ROOT / ".env")
    key = os.environ.get("apikey") or os.environ.get("OPENAI_API_KEY")
    base = os.environ.get("base_url") or os.environ.get("OPENAI_BASE_URL")
    model = os.environ.get("model_name") or os.environ.get("OPENAI_MODEL")
    if not (key and base and model):
        print("missing config: need apikey / base_url / model_name in .env")
        return 2

    print(f"base_url = {base}")
    print(f"model    = {model}")
    print(f"apikey   = {mask(key)}")

    # 1) 文本
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": "只回复两个字：可用"}],
        "temperature": 0,
        "max_tokens": 16,
    }
    obj, err, dt = call(base, key, payload)
    print("\n[text] ", end="")
    if obj is None:
        print(f"FAILED ({dt:.2f}s) {err}")
        return 1
    msg = obj["choices"][0]["message"]["content"]
    usage = obj.get("usage", {})
    print(f"OK ({dt:.2f}s) -> {msg!r}  tokens={usage}")

    # 2) 识图
    task = pick_unit(args.unit)
    meta = task["metadata"]
    print(f"\n[vision] unit={task['audit_unit_id']} rule={task['rule_id']}@{task['rule_version']}")
    print(f"         declared_model={meta.get('declared_model')} "
          f"edge={meta.get('package_longest_edge_mm')}")

    content: list[dict] = [{
        "type": "text",
        "text": (
            "这是一份商品审核材料。只做一件事：从图片中逐字读出可见的字段行。\n"
            "输出严格 JSON，不要代码围栏，格式：\n"
            '{"fields":[{"material_id":"<用我给的材料ID>","key":"型号|材料编号|覆盖型号|有效起始日|有效截止日",'
            '"value":"<逐字文本，不含字段名>","readable":true}]}\n'
            "读不清的字段不要猜，readable=false、value 置空字符串。"
        ),
    }]
    for m in task["materials"]:
        path = (DEV / "inputs" / m["relative_path"]).resolve()
        if not path.exists():
            print(f"         missing asset: {m['relative_path']}")
            continue
        b64 = base64.b64encode(path.read_bytes()).decode()
        content.append({"type": "text", "text": f"material_id={m['material_id']} role={m['role']} page={m['page_index']}"})
        content.append({"type": "image_url", "image_url": {"url": f"data:{m['media_type']};base64,{b64}"}})

    payload = {"model": model, "messages": [{"role": "user", "content": content}],
               "temperature": 0, "max_tokens": 1024}
    obj, err, dt = call(base, key, payload)
    print("         ", end="")
    if obj is None:
        print(f"FAILED ({dt:.2f}s) {err}")
        return 1
    raw = obj["choices"][0]["message"]["content"]
    print(f"OK ({dt:.2f}s) tokens={obj.get('usage', {})}")
    print("\n--- raw ---")
    print(raw[:1500])
    try:
        data = json.loads(raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip())
        print("\n--- parsed ---")
        for f in data.get("fields", []):
            print(f"  {f.get('key')}: {f.get('value')!r} readable={f.get('readable')}")
    except Exception as exc:  # noqa: BLE001
        print(f"\nJSON parse failed: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
