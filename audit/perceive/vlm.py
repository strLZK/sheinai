"""云 VLM 感知层：只做事实抽取，不做审核结论。

与判定树的分工：
  感知层回答“图上写着什么 / 能看到什么”
  判定树回答“这些事实是否满足规则”
这样规则改动不需要重新调 prompt，模型幻觉也不会直接变成业务结论。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from audit.perceive.base import Perception, ExtractedField
from audit.perceive.image_check import broad_band_over_field

PROMPT_TEMPLATE = """你是商品合规材料的事实抽取器。你只负责“读”，不负责“判”。

任务：逐张图读出可见的字段行，并按需回答可见性判断。

本次允许使用的字段 key（只能从这里选）：
__FIELDS__

__HINT__

规则：
1. value 只填字段值本身，不要把字段名带进去，不要翻译、不要补全、不要猜。
2. 读不清就 readable=false、value 为空字符串。看不清绝不允许编造。
3. 如果某个标签/证书区域**完整清晰可见**，但其中确实没有某个应有字段，
   把它写进 missing_fields（这说明“不存在”，不是“看不清”）。
   两者必须严格区分：看不清 → readable=false；看得清但没有 → missing_fields。
4. material_id 必须原样使用我给出的 ID。
5. 只输出 JSON，不要代码围栏，不要解释。

输出格式：
{"fields":[{"material_id":"...","key":"__FIRST_FIELD__","value":"...","readable":true,
            "bbox":[x1,y1,x2,y2]}],
 "missing_fields":[{"material_id":"...","key":"__FIRST_FIELD__"}],
 "visual":{"tag_on_outer_package":true,"label_connected":false,"label_obstructed":false},
 "void_material_ids":[]}

visual 的含义（判不了就填 null，不要猜）：
- tag_on_outer_package：承载“型号/材料编号”的那张标签，是否直接印制或粘贴在外包装本体上
- label_connected：若使用了附签（脱离包装的标签），图中能否看出它与包装/商品的连接关系
- label_obstructed：承载字段的标签区域是否有遮挡物、覆盖色块、反光或阴影，
  导致某些字确实看不见。有遮挡填 true，完全清楚填 false，判断不了填 null。
  注意：字段“没印上去”和字段“被挡住”是两件事，前者不属于遮挡。
__EXTRA_VISUAL__
bbox 为整图归一化坐标 0~1；不确定就省略该字段。
"""

RULE_ONLY_PROMPT = """你是商品材料的视觉事实抽取器。只检查本次指定规则，不引入其他规则的附加条件。

指定规则原文：
__RULE_TEXT__

本次只读取字段：__FIELDS__
__HINT__

先记录图片中实际可见的字段和标签边界证据，再报告两字段的标签关系。
看得见两字段不等于已确认同一标签；边界被遮挡、无法确认归属时如实报告 uncertain。
能辨认一个边界同时承载两字段时，不因材料是模拟图、或没有额外贴附证明而报告 uncertain。
材料角色由任务给定，不鉴别现实材料真伪。不要补全看不见的线条，也不要编造坐标。
完整清晰的标签确实缺字段时，把该字段写入 missing_fields；每项必须是
{"material_id":"对应材料ID","key":"缺失字段名"}，不能只写字段名字符串。没有缺失则填 []。
读不清则设 readable=false，不得把读不清当成缺失。

只输出 JSON，不要解释或代码围栏：
{"fields":[{"material_id":"...","key":"__FIRST_FIELD__","value":"...","readable":true,
            "bbox":[x1,y1,x2,y2]}],
 "missing_fields":[],
 "visual":{"label_boundary_evidence":"...","label_relation":"uncertain",
           "labels":[],"label_count":null},
 "void_material_ids":[]}

visual 字段说明：
__EXTRA_VISUAL__
bbox 用整图归一化坐标 0~1；不确定就省略。
"""

DEFAULT_FIELDS = ["型号", "材料编号", "覆盖型号", "有效起始日", "有效截止日"]

def build_prompt(policy: dict | None) -> str:
    spec = (policy or {}).get("extract") or {}
    fields = spec.get("fields") or DEFAULT_FIELDS
    visual = spec.get("visual") or []
    extra = "".join(f"- {v}\n" for v in visual)
    template = RULE_ONLY_PROMPT if spec.get("prompt_scope") == "rule_only" else PROMPT_TEMPLATE
    return (template
            .replace("__FIELDS__", "、".join(fields))
            .replace("__FIRST_FIELD__", fields[0])
            .replace("__HINT__", spec.get("hint", ""))
            .replace("__RULE_TEXT__", spec.get("source_rule_text", ""))
            .replace("__EXTRA_VISUAL__", extra))


def _field_value_text(value: object) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _normalized_bbox(box: object) -> list[float] | None:
    if not isinstance(box, list) or len(box) != 4:
        return None
    if (all(type(v) is int and 0 <= v <= 1000 for v in box)
            and box[2] >= 100 and box[3] >= 100):
        box = [v / 1000 for v in box]
    if (all(type(v) in (int, float) and 0 <= v <= 1 for v in box)
            and box[0] < box[2] and box[1] < box[3]):
        return [float(v) for v in box]
    return None


class ModelError(RuntimeError):
    pass


class VlmPerceiver:
    def __init__(self, base_url: str, api_key: str, model: str, data_root: Path,
                 cache_dir: Path | None = None, timeout: int = 180, retries: int = 1,
                 max_edge: int = 1600, http_retries: int = 3, backoff: float = 1.0):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.data_root = Path(data_root)
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.timeout = timeout
        self.retries = retries
        self.max_edge = max_edge
        self.http_retries = max(0, int(http_retries))
        self.backoff = max(0.0, float(backoff))
        self.call_log: list[dict] = []

    # ---- 基础设施 ----

    def _prepare(self, raw: bytes, media_type: str) -> tuple[bytes, str]:
        """超过 max_edge 的长边才缩放（1440 宽的公开图不受影响，缓存不失效）。"""
        if not media_type.startswith("image/") or self.max_edge <= 0:
            return raw, media_type
        try:
            import io

            from PIL import Image
        except Exception:  # noqa: BLE001
            return raw, media_type
        try:
            with Image.open(io.BytesIO(raw)) as im:
                if max(im.size) <= self.max_edge:
                    return raw, media_type
                im = im.convert("RGB")
                im.thumbnail((self.max_edge, self.max_edge), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, format="JPEG", quality=90)
                return buf.getvalue(), "image/jpeg"
        except Exception:  # noqa: BLE001
            return raw, media_type

    def _cache_path(self, task: dict, prompt: str, blobs: list[bytes]) -> Path | None:
        if self.cache_dir is None:
            return None
        h = hashlib.sha256()
        h.update(self.model.encode())
        h.update(prompt.encode())
        h.update(task["rule_id"].encode())
        h.update(task["rule_version"].encode())
        h.update(json.dumps(task.get("metadata"), ensure_ascii=False, sort_keys=True).encode())
        h.update(str(task.get("review_date", "")).encode())
        # The model sees these identifiers and returns material_id in its response.
        # Reusing a response for another material would attach facts to the old ID.
        materials = [{key: m.get(key) for key in ("material_id", "role", "page_index", "media_type")}
                     for m in task["materials"]]
        h.update(json.dumps(materials, ensure_ascii=False, sort_keys=True).encode())
        for b in blobs:
            h.update(hashlib.sha256(b).digest())
        return self.cache_dir / f"{h.hexdigest()[:32]}.json"

    def _retry_delay(self, attempt: int, retry_after: str | None = None) -> float:
        if retry_after:
            try:
                val = float(retry_after)
                if val >= 0:
                    return min(val, 30.0)
            except ValueError:
                pass
        return self.backoff * (2 ** attempt)

    def _post(self, payload: dict) -> dict:
        data = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json", "Authorization": "Bearer " + self.api_key}
        url = self.base_url + "/chat/completions"
        for attempt in range(self.http_retries + 1):
            req = urllib.request.Request(url, data=data, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return json.load(resp)
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", "replace")[:400]
                retryable = exc.code in (408, 429) or 500 <= exc.code < 600
                if retryable and attempt < self.http_retries:
                    retry_after = exc.headers.get("Retry-After") if exc.headers else None
                    delay = self._retry_delay(attempt, retry_after)
                    if delay > 0:
                        time.sleep(delay)
                    continue
                raise ModelError(f"http_{exc.code}: {body}") from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                if attempt < self.http_retries:
                    delay = self._retry_delay(attempt)
                    if delay > 0:
                        time.sleep(delay)
                    continue
                raise ModelError(f"{type(exc).__name__}: {exc}") from exc
            except Exception as exc:  # noqa: BLE001
                raise ModelError(f"{type(exc).__name__}: {exc}") from exc
        raise ModelError("http_retries_exhausted")

    @staticmethod
    def _parse(raw: str) -> dict:
        text = raw.strip()
        if text.startswith("```"):
            text = text.split("```")[1]
            text = text.removeprefix("json").strip()
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("no JSON object in response")
        return json.loads(text[start:end + 1])

    def reset_calls(self) -> None:
        self.call_log = []

    # ---- 主流程 ----

    def annotation_target(self, task: dict, target: dict) -> dict:
        """Read one target on its specified material and source page."""
        material = next((m for m in task["materials"]
                         if m["material_id"] == target["material_id"]
                         and m["page_index"] == target["page_index"]), None)
        if material is None:
            raise ModelError("annotation_material_not_found")
        path = (self.data_root / material["relative_path"]).resolve()
        if not path.exists():
            raise ModelError(f"material_missing: {material['relative_path']}")
        raw, media_type = self._prepare(path.read_bytes(), material["media_type"])
        prompt = ("你是原图标注员，只处理以下一个标注目标，不判断整题审核结论。\n"
                  f"目标：{target['target']}\n"
                  "只看当前图片及其图例。若目标指定矩阵行列，先按图中印出的行名、列名定位交叉格，"
                  "不得按申报数组顺序推测位置；bbox 必须框该格而不是整张表。"
                  "黑点/空白按图例分别报告“有记录”/“无记录”；斜纹或遮挡无法判断时"
                  "status=unreadable、value=null，bbox 框该格。"
                  "文字目标按原图逐字抄录，要求完整字段行就连字段名、标点与内部空格一起抄。"
                  "目标明确不存在时 status=not_present；目标指向多处而无法唯一定位时 status=uncertain。"
                  "不要猜测或补全。只返回 JSON："
                  '{"status":"value|unreadable|invalid_value|not_present|uncertain",'
                  '"value":"原文或有记录/无记录，其他状态填null",'
                  '"bbox":[x1,y1,x2,y2]或null}。bbox 是整张原图的归一化 xyxy 坐标。')
        cache = None
        if self.cache_dir is not None:
            identity = json.dumps({"model": self.model, "prompt": prompt,
                                   "material_id": material["material_id"],
                                   "page_index": material["page_index"],
                                   "media_type": media_type}, ensure_ascii=False, sort_keys=True)
            digest = hashlib.sha256(identity.encode() + hashlib.sha256(raw).digest()).hexdigest()[:32]
            cache = self.cache_dir / "annotation_target" / f"{digest}.json"
            if cache.exists():
                cached = json.loads(cache.read_text(encoding="utf-8"))
                self.call_log.append({"kind": "annotation_target", "cache_hit": True,
                                      "attempts": 0, "usage": cached.get("usage"),
                                      "raw": cached.get("raw", "")})
                return cached["result"]

        content = [{"type": "text", "text": prompt},
                   {"type": "image_url", "image_url": {"url":
                    f"data:{media_type};base64," + base64.b64encode(raw).decode()}}]
        payload = {"model": self.model,
                   "messages": [{"role": "user", "content": content}],
                   "temperature": 0, "max_tokens": 256, "enable_thinking": False}
        for attempt in range(self.retries + 1):
            obj = self._post(payload)
            raw_text = obj["choices"][0]["message"]["content"] or ""
            self.call_log.append({"kind": "annotation_target", "cache_hit": False,
                                  "attempts": 1, "usage": obj.get("usage"), "raw": raw_text})
            try:
                data = self._parse(raw_text)
                status = data.get("status")
                bbox = _normalized_bbox(data.get("bbox"))
                if status not in ("value", "unreadable", "invalid_value",
                                  "not_present", "uncertain"):
                    raise ModelError("invalid_annotation_target_status")
                if status in ("value", "invalid_value") and not isinstance(data.get("value"), str):
                    raise ModelError("invalid_annotation_target_value")
                if status in ("value", "invalid_value", "unreadable") and bbox is None:
                    raise ModelError("invalid_annotation_target_bbox")
                result = {"status": status,
                          "value": None if status == "unreadable" else data.get("value"),
                          "bbox": bbox}
                break
            except (ValueError, ModelError) as exc:
                if attempt >= self.retries:
                    raise ModelError(f"invalid_annotation_target_output: {exc}") from exc
        if cache is not None:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({"result": result, "raw": raw_text,
                                         "usage": obj.get("usage")}, ensure_ascii=False),
                             encoding="utf-8")
        return result

    def field_name_bbox(self, task: dict, key: str, material_id: str, page_index: int):
        """Locate the field name separately so annotation can cover the whole row."""
        material = next((m for m in task["materials"]
                         if m["material_id"] == material_id
                         and m["page_index"] == page_index), None)
        if material is None:
            return None
        path = (self.data_root / material["relative_path"]).resolve()
        if not path.exists():
            return None
        raw, media_type = self._prepare(path.read_bytes(), material["media_type"])
        prompt = (f'只定位图中字段名“{key}”（包括紧随的冒号），不要框字段值。'
                  '按整张图的宽高归一化，返回 JSON {"bbox":[x1,y1,x2,y2]}。'
                  '如果字段名不存在或无法定位，返回 {"bbox":null}。不要猜坐标或输出其他内容。')
        cache = None
        if self.cache_dir is not None:
            identity = json.dumps({"model": self.model, "prompt": prompt,
                                   "material_id": material_id, "page_index": page_index,
                                   "media_type": media_type}, ensure_ascii=False, sort_keys=True)
            digest = hashlib.sha256(identity.encode() + hashlib.sha256(raw).digest()).hexdigest()[:32]
            cache = self.cache_dir / "field_name" / f"{digest}.json"
            if cache.exists():
                cached = json.loads(cache.read_text(encoding="utf-8"))
                self.call_log.append({"kind": "field_name", "cache_hit": True, "attempts": 0,
                                      "usage": cached.get("usage"), "raw": cached.get("raw", "")})
                return cached["bbox"]

        content = [{"type": "text", "text": prompt},
                   {"type": "image_url", "image_url": {"url":
                    f"data:{media_type};base64," + base64.b64encode(raw).decode()}}]
        obj = self._post({"model": self.model,
                          "messages": [{"role": "user", "content": content}],
                          "temperature": 0, "max_tokens": 64, "enable_thinking": False})
        raw_text = obj["choices"][0]["message"]["content"] or ""
        try:
            bbox = self._parse(raw_text).get("bbox")
        except Exception:  # noqa: BLE001
            bbox = None
        bbox = _normalized_bbox(bbox)
        self.call_log.append({"kind": "field_name", "cache_hit": False, "attempts": 1,
                              "usage": obj.get("usage"), "raw": raw_text})
        if cache is not None and bbox is not None:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({"bbox": bbox, "raw": raw_text,
                                         "usage": obj.get("usage")}, ensure_ascii=False),
                             encoding="utf-8")
        return bbox

    def bbox_only(self, task: dict, key: str, material_id: str):
        """标注兜底：只问“这一行在哪”，不重新抽取字段。调用计入 call_log 并缓存。"""
        prompt = (f'只输出一行 JSON：{{"bbox":[x1,y1,x2,y2]}}，框住图中“{key}”这一整行文字'
                  '（按整图宽高归一化，x1<x2、y1<y2）。找不到就输出 {"bbox":null}。不要输出其他内容。')
        material = next((m for m in task["materials"] if m["material_id"] == material_id), None)
        if material is None:
            return None
        path = (self.data_root / material["relative_path"]).resolve()
        if not path.exists():
            return None
        raw, media_type = self._prepare(path.read_bytes(), material["media_type"])

        cache = None
        if self.cache_dir is not None:
            digest = hashlib.sha256(self.model.encode() + key.encode() + material_id.encode()
                                    + hashlib.sha256(raw).digest()).hexdigest()[:32]
            cache = self.cache_dir / "bbox" / f"{digest}.json"
            if cache.exists():
                cached = json.loads(cache.read_text(encoding="utf-8"))
                self.call_log.append({"kind": "bbox", "cache_hit": True, "attempts": 0,
                                      "usage": cached.get("usage"), "raw": cached.get("raw", "")})
                return cached.get("bbox")

        content = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:{media_type};base64,"
                                                       + base64.b64encode(raw).decode()}},
        ]
        obj = self._post({"model": self.model,
                          "messages": [{"role": "user", "content": content}],
                          "temperature": 0, "max_tokens": 64, "enable_thinking": False})
        text = obj["choices"][0]["message"]["content"] or ""
        usage = obj.get("usage")
        try:
            bbox = self._parse(text).get("bbox")
        except Exception:  # noqa: BLE001
            bbox = None
        bbox = _normalized_bbox(bbox)

        self.call_log.append({"kind": "bbox", "cache_hit": False, "attempts": 1,
                              "usage": usage, "raw": text})
        if cache is not None and bbox is not None:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({"bbox": bbox, "raw": text, "usage": usage},
                                        ensure_ascii=False), encoding="utf-8")
        return bbox

    def read(self, task: dict, policy: dict) -> Perception:
        prompt = build_prompt(policy)
        meta = {k: v for k, v in task["metadata"].items() if k != "material_context"}
        context = ("任务上下文（只读，用于判断本条规则关心什么）：\n"
                   + json.dumps(meta, ensure_ascii=False)
                   + f"\n审核基准日期：{task['review_date']}")
        content: list[dict] = [{"type": "text", "text": prompt},
                               {"type": "text", "text": context}]
        blobs: list[bytes] = []
        for m in task["materials"]:
            path = (self.data_root / m["relative_path"]).resolve()
            if not path.exists():
                raise ModelError(f"material_missing: {m['relative_path']}")
            raw, media_type = self._prepare(path.read_bytes(), m["media_type"])
            blobs.append(raw)
            b64 = base64.b64encode(raw).decode()
            content.append({"type": "text",
                            "text": f"material_id={m['material_id']} role={m['role']} page={m['page_index']}"})
            content.append({"type": "image_url",
                            "image_url": {"url": f"data:{media_type};base64,{b64}"}})

        trace = {"cache_hit": False, "attempts": 0, "raw": "", "usage": None}
        cache = self._cache_path(task, prompt, blobs)
        data = None
        if cache and cache.exists():
            cached = json.loads(cache.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and "data" in cached:
                data = cached["data"]
                trace["raw"] = cached.get("raw", "")
                trace["usage"] = cached.get("usage")
            else:  # 兼容旧缓存（只存了解析结果）
                data = cached
            trace["cache_hit"] = True
        else:
            payload = {
                "model": self.model,
                "messages": [{"role": "user", "content": content}],
                "temperature": 0,
                "max_tokens": 2048,
                "enable_thinking": False,
            }
            for attempt in range(self.retries + 1):
                trace["attempts"] = attempt + 1
                obj = self._post(payload)
                trace["usage"] = obj.get("usage")
                raw = obj["choices"][0]["message"]["content"] or ""
                trace["raw"] = raw
                try:
                    data = self._parse(raw)
                    break
                except Exception as exc:  # noqa: BLE001
                    if attempt >= self.retries:
                        raise ModelError(f"unparseable_model_output: {exc}") from exc

        # 语义重试：规则声明的必需字段不可读时，用聚焦提示再读一次（只重试一次）
        spec = policy.get("extract") or {}
        required = spec.get("fields") or []
        if spec.get("retry_unreadable") and data is not None:
            def _bad_keys(payload_data):
                return {f.get("key") for f in payload_data.get("fields", [])
                        if f.get("key") in required
                        and (not f.get("readable", True) or not f.get("value"))}

            bad = _bad_keys(data)
            for extra in range(2):
                if not bad:
                    break
                focused = (prompt + "\n上一次读取中以下字段不可读："
                           + "、".join(sorted(bad))
                           + "。请只针对这些字段再读一次；即使表格或局部区域被遮挡，"
                             "也要读出其余可辨认的行列，只有该格确实无法辨认时才填 readable=false。")
                content2 = [{"type": "text", "text": focused},
                            {"type": "text", "text": context}] + content[2:]
                try:
                    obj2 = self._post({"model": self.model,
                                       "messages": [{"role": "user", "content": content2}],
                                       "temperature": 0, "max_tokens": 2048,
                                       "enable_thinking": False})
                    raw2 = obj2["choices"][0]["message"]["content"] or ""
                    data2 = self._parse(raw2)
                    by_key = {f["key"]: f for f in data2.get("fields", []) if f.get("key")}
                    merged = []
                    for f in data.get("fields", []):
                        key = f.get("key")
                        better = by_key.get(key)
                        if key in bad and better and better.get("readable") and better.get("value"):
                            merged.append(better)
                        else:
                            merged.append(f)
                    data["fields"] = merged
                    trace.setdefault("retry_unreadable", sorted(bad))
                    trace[f"retry_usage_{extra + 1}"] = obj2.get("usage")
                    trace[f"retry_raw_{extra + 1}"] = raw2
                    # 让 trace 的 raw 与最终采用的数据一致（首次 raw 另存）
                    if any(f.get("key") in bad for f in merged):
                        trace.setdefault("raw_initial", trace["raw"])
                        trace["raw"] = raw2
                except Exception:  # noqa: BLE001 —— 重试失败沿用已有结果
                    break
                bad = _bad_keys(data)

        if cache and data is not None:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(
                {"data": data, "raw": trace["raw"], "usage": trace["usage"]},
                ensure_ascii=False), encoding="utf-8")

        fields = []
        mid_page = {m["material_id"]: m["page_index"] for m in task["materials"]}
        for f in data.get("fields", []):
            if not isinstance(f, dict) or not f.get("key"):
                continue
            bbox = _normalized_bbox(f.get("bbox"))
            mid = str(f.get("material_id", ""))
            fields.append(ExtractedField(
                material_id=mid,
                page_index=int(mid_page.get(mid, 1)),
                key=str(f["key"]),
                value=_field_value_text(f.get("value")),
                readable=bool(f.get("readable", True)),
                bbox=tuple(bbox) if bbox else None,
            ))

        visual = {}
        for k, v in (data.get("visual") or {}).items():
            visual[str(k)] = v if isinstance(v, (bool, int, str, list)) else None
        for mid in data.get("void_material_ids") or []:
            visual[f"void:{mid}"] = True

        # R021 requires a visibly identifiable label boundary. A broad opaque
        # band crossing a field is contrary evidence to a model-supplied
        # "confirmed_same" region, even when that region contains both boxes.
        if task["rule_id"] == "R021" and visual.get("label_relation") == "confirmed_same":
            for field in fields:
                if field.key not in ("型号", "材料编号") or field.bbox is None:
                    continue
                material = next((m for m in task["materials"]
                                 if m["material_id"] == field.material_id
                                 and m["page_index"] == field.page_index), None)
                if material is None:
                    continue
                path = (self.data_root / material["relative_path"]).resolve()
                if broad_band_over_field(path, field.bbox):
                    visual["label_relation"] = "uncertain"
                    visual["boundary_obstruction_detected"] = True
                    trace["image_check"] = {"kind": "broad_band_over_field",
                                            "material_id": field.material_id,
                                            "page_index": field.page_index,
                                            "field": field.key, "result": "obstruction"}
                    break

        # 材料上下文比模型猜测更可靠：标签若读自“包装面实拍”，即视为直接位于外包装上
        ctx = (task["metadata"].get("material_context") or {})
        roles = {m["material_id"]: (m.get("role") or "") for m in task["materials"]}
        if visual.get("tag_on_outer_package") is None:
            for f in fields:
                c = ctx.get(f.material_id) or {}
                # 只有“包装照片”上的标签才能推定在外包装本体上；
                # 单张附签照片也可能带 face_id/source_type，不能据此判 pass。
                if (f.key == "型号" and roles.get(f.material_id) == "package_photos"
                        and c.get("face_id") and c.get("source_type") == "photo"):
                    visual["tag_on_outer_package"] = True
                    break

        absent = set()
        material_ids = {m["material_id"] for m in task["materials"]}
        for item in data.get("missing_fields") or []:
            if isinstance(item, dict) and item.get("key"):
                mid = str(item.get("material_id", ""))
                if mid in material_ids:
                    absent.add((mid, str(item["key"])))
            elif isinstance(item, str) and item.strip() and len(material_ids) == 1:
                # 旧/非规范模型输出仅有一个材料时才可无歧义地补出 material_id。
                absent.add((next(iter(material_ids)), item.strip()))
        unreadable = {(f.material_id, f.key) for f in fields if not f.readable}

        self.call_log.append({"kind": "read", "cache_hit": trace["cache_hit"],
                              "attempts": trace["attempts"], "usage": trace["usage"],
                              "raw": trace["raw"]})

        return Perception(fields=fields, visual=visual, unreadable=unreadable,
                          absent=absent, meta=trace)


def from_env(data_root: Path, cache_dir: Path | None = None) -> VlmPerceiver:
    key = os.environ.get("apikey") or os.environ.get("OPENAI_API_KEY")
    base = os.environ.get("base_url") or os.environ.get("OPENAI_BASE_URL")
    model = os.environ.get("model_name") or os.environ.get("OPENAI_MODEL")
    if not (key and base and model):
        raise ModelError("model_not_configured: need apikey / base_url / model_name")
    return VlmPerceiver(base, key, model, data_root, cache_dir)
