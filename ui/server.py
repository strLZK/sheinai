"""单页可操作产品：本地 HTTP 服务，零第三方依赖。

设计原则：
  * 只做现有命令的薄封装，不另写业务逻辑
  * 五类对象落 JSON（规则 / 构建 / 审核结果 / 版本 / 插件配置）
  * 所有状态在 ui/state.json，重启界面后对象 ID 不变（P-TASK-16）

    python ui/server.py [--port 8765]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

STATE = ROOT / "ui" / "state.json"
RUNS = ROOT / "ui" / "runs"
JOBS_DIR = ROOT / "ui" / "jobs"
VERSIONS = ROOT / "ui" / "versions"
KIT_DIR = Path(os.environ["O2_KIT_DIR"]) if os.environ.get("O2_KIT_DIR") else (ROOT / "O2_AI商品审核官_资料包")
DEFAULT_RULES = Path(os.environ["O2_RULES"]) if os.environ.get("O2_RULES") else (KIT_DIR / "04_最小对接样例" / "rules.jsonl")
DEFAULT_CONFIG = Path(os.environ["O2_CONFIG"]) if os.environ.get("O2_CONFIG") else (KIT_DIR / "04_最小对接样例" / "config.json")
DEFAULT_DATA = Path(os.environ["O2_DATA_ROOT"]) if os.environ.get("O2_DATA_ROOT") else (KIT_DIR / "03_公开开发集" / "inputs")
DEFAULT_GOLD = Path(os.environ["O2_REFERENCES"]) if os.environ.get("O2_REFERENCES") else (KIT_DIR / "03_公开开发集" / "references" / "audit_gold.jsonl")
BUILD = ROOT / "build"


def configure_paths(kit: str | None = None, rules: str | None = None,
                    config: str | None = None, data_root: str | None = None,
                    references: str | None = None) -> None:
    """允许通过 CLI 参数覆盖外部资料/数据路径，不依赖仓库内是否存在资料包。"""
    global KIT_DIR, DEFAULT_RULES, DEFAULT_CONFIG, DEFAULT_DATA, DEFAULT_GOLD
    if kit:
        KIT_DIR = Path(kit).resolve()
        DEFAULT_RULES = KIT_DIR / "04_最小对接样例" / "rules.jsonl"
        DEFAULT_CONFIG = KIT_DIR / "04_最小对接样例" / "config.json"
        DEFAULT_DATA = KIT_DIR / "03_公开开发集" / "inputs"
        DEFAULT_GOLD = KIT_DIR / "03_公开开发集" / "references" / "audit_gold.jsonl"
    if rules:
        DEFAULT_RULES = Path(rules).resolve()
    if config:
        DEFAULT_CONFIG = Path(config).resolve()
    if data_root:
        DEFAULT_DATA = Path(data_root).resolve()
    if references:
        DEFAULT_GOLD = Path(references).resolve()


def _resolved_rules_path() -> Path:
    state = load_state()
    saved = state.get("rules_path")
    if saved and Path(saved).exists():
        return Path(saved)
    return DEFAULT_RULES


def _rules_from_artifacts(adir: Path) -> list[dict]:
    """当外部 rules.jsonl 不在提交包内时，直接从已编译产物读取规则清单。"""
    rules_dir = adir / "engine" / "rules"
    if not rules_dir.exists():
        return []
    items = []
    for p in sorted(rules_dir.glob("*.json")):
        try:
            a = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if a.get("rule_id") and a.get("version"):
            items.append({
                "rule_id": a["rule_id"],
                "version": a["version"],
                "title": a.get("title", ""),
                "rule_text": a.get("rule_text", ""),
                "line": 0,
            })
    return items

PLUGINS = {
    "conclusion": {"module": "plugins.conclusion:evaluate", "label": "结论质量", "enabled": True},
    "evidence": {"module": "plugins.evidence:evaluate", "label": "证据依据", "enabled": True},
}

LOCK = threading.Lock()
STATE_LOCK = threading.Lock()
CURRENT: dict = {"job_id": None, "stop": None}


# ---------------------------------------------------------------- 状态

def load_state() -> dict:
    if STATE.exists():
        state = json.loads(STATE.read_text(encoding="utf-8"))
    else:
        state = {}
    state.setdefault("plugins", {k: v["enabled"] for k, v in PLUGINS.items()})
    state.setdefault("active", "baseline")
    state.setdefault("runs", [])
    state.setdefault("imported_rules", 0)
    state.setdefault("last_infer", None)
    state.setdefault("last_evaluate", {})
    return state


def save_state(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    with STATE_LOCK:
        STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def latest_run(state: dict) -> Path | None:
    run = state.get("last_infer")
    return RUNS / run if run else None


# ---------------------------------------------------------------- 版本库

def ensure_baseline() -> str:
    """baseline 只创建一次，之后只读。"""
    state = load_state()
    vid = state.get("baseline_version")
    if vid and (VERSIONS / vid / "artifact_manifest.json").exists():
        return vid
    VERSIONS.mkdir(parents=True, exist_ok=True)
    vid = "baseline"
    dst = VERSIONS / vid
    if dst.exists():
        shutil.rmtree(dst)
    if (BUILD / "artifact_manifest.json").exists():
        shutil.copytree(BUILD, dst)
    else:
        rules_path = _resolved_rules_path()
        if not rules_path.exists():
            raise FileNotFoundError(
                f"未找到预构建产物 {BUILD}，也未找到规则文件 {rules_path}；请通过 --rules/--kit 指定。"
            )
        from audit.build import compile_rules
        cfg_path = DEFAULT_CONFIG
        if not cfg_path.exists():
            cfg_path = dst.parent / "_empty_config.json"
            cfg_path.write_text("{}\n", encoding="utf-8")
        compile_rules.build(rules_path, cfg_path, dst, force=True)
    state["baseline_version"] = vid
    state["active_version"] = vid
    save_state(state)
    return vid


def active_version() -> tuple[str, Path]:
    state = load_state()
    vid = state.get("active_version")
    if not vid or not (VERSIONS / vid / "artifact_manifest.json").exists():
        vid = ensure_baseline()
    return vid, VERSIONS / vid


def new_version(label: str, source: Path | None = None) -> tuple[str, Path]:
    """从零构建或复制出一个新版本目录；绝不覆盖已有版本。"""
    VERSIONS.mkdir(parents=True, exist_ok=True)
    vid = time.strftime("%Y%m%d-%H%M%S") + "-" + label
    dst = VERSIONS / vid
    if dst.exists():
        raise FileExistsError(vid)
    if source is not None:
        shutil.copytree(source, dst)
    else:
        rules_path = _resolved_rules_path()
        if not rules_path.exists():
            if (BUILD / "artifact_manifest.json").exists():
                shutil.copytree(BUILD, dst)
                return vid, dst
            raise FileNotFoundError(
                f"未找到规则文件 {rules_path}；请通过 --rules/--kit 指定，或先导入规则文件。"
            )
        from audit.build import compile_rules
        cfg_path = DEFAULT_CONFIG
        if not cfg_path.exists():
            cfg_path = VERSIONS / "_empty_config.json"
            cfg_path.write_text("{}\n", encoding="utf-8")
        compile_rules.build(rules_path, cfg_path, dst, force=True)
    return vid, dst


def set_active(vid: str) -> dict:
    if not (VERSIONS / vid / "artifact_manifest.json").exists():
        return {"error": "version_not_found", "version": vid}
    state = load_state()
    state["active_version"] = vid
    save_state(state)
    return {"active": vid}


def working_version() -> tuple[str, Path]:
    """单条构建等工作动作落在工作版本上；若当前是 baseline，先复制出来。"""
    vid, path = active_version()
    state = load_state()
    if vid == state.get("baseline_version"):
        vid2, path2 = new_version("work", source=path)
        set_active(vid2)
        return vid2, path2
    return vid, path


# ---------------------------------------------------------------- 业务动作

def import_rules(path: Path) -> dict:
    from audit.version.artifacts import read_jsonl

    errors, items, seen = [], [], set()
    if not path.exists():
        return {"total": 0, "unique": 0, "errors": [{"line": 0, "error": "file_not_found"}]}
    for lineno, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append({"line": lineno, "error": f"invalid_json: {exc}"})
            continue
        if not row.get("rule_id") or not row.get("version") or not row.get("rule_text"):
            errors.append({"line": lineno, "error": "missing rule_id/version/rule_text"})
            continue
        key = f"{row['rule_id']}@{row['version']}"
        if key in seen:
            errors.append({"line": lineno, "error": f"duplicate {key}"})
            continue
        seen.add(key)
        items.append({"rule_id": row["rule_id"], "version": row["version"],
                      "title": row.get("title", ""), "line": lineno})
    return {"total": len(items) + len(errors), "unique": len(items), "errors": errors, "items": items}


def build_one(rule_id: str | None, version: str | None) -> dict:
    from audit.build import compile_rules
    from audit.version.artifacts import content_version, manifest_entry, read_jsonl, write_json

    vid, adir = working_version()
    manifest_path = adir / "artifact_manifest.json"
    if not manifest_path.exists():
        return {"ok": False, "error": "version_manifest_missing"}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    rules_path = _resolved_rules_path()
    if rules_path.exists():
        rules = read_jsonl(rules_path)
    else:
        rules = _rules_from_artifacts(adir)
    target = [r for r in rules if r["rule_id"] == rule_id and (version is None or r["version"] == version)]
    if not target:
        return {"ok": False, "error": "rule_not_found"}
    runtime = json.loads((adir / "engine" / "runtime.json").read_text(encoding="utf-8"))
    runtime_sha = content_version(runtime)
    for row in target:
        compiled = compile_rules.compile_rule(row)
        compiled["runtime_sha256"] = runtime_sha
        rel = f"engine/rules/{compiled['rule_id']}@{compiled['version']}.json"
        write_json(adir / rel, compiled)
        entry = manifest_entry(compiled["rule_id"], compiled["version"],
                               compiled["artifact_version"], rel, adir)
        manifest["entries"] = [e for e in manifest["entries"]
                               if not (e["rule_id"] == compiled["rule_id"]
                                       and e["rule_version"] == compiled["version"])] + [entry]
    write_json(manifest_path, manifest)
    return {"ok": True, "built": len(target), "version": vid,
            "rules": [f"{r['rule_id']}@{r['version']}" for r in target]}


def run_infer(perceiver: str, limit: int, data_root: str | None = None) -> dict:
    from audit.commands.infer import infer
    from audit.config import load_env

    load_env(ROOT / ".env")
    root = Path(data_root) if data_root else DEFAULT_DATA
    input_file = root / "audit_inputs.jsonl"
    if not input_file.exists():
        return {"error": "input_not_found", "path": str(input_file),
                "hint": "未找到审核输入文件；请启动时通过 --data-root 或 --kit 指定数据目录。"}
    RUNS.mkdir(parents=True, exist_ok=True)
    vid, adir = active_version()
    name = time.strftime("%Y%m%d-%H%M%S") + f"-{perceiver}"
    out = RUNS / f"{name}.jsonl"
    tasks = rows(input_file)[:limit] if limit else rows(input_file)
    tmp_input = RUNS / f"{name}.input.jsonl"
    tmp_input.write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in tasks), encoding="utf-8")
    perceiver_obj = None
    if perceiver == "vlm":
        from audit.perceive.vlm import from_env

        perceiver_obj = from_env(root, cache_dir=ROOT / "out" / "cache")
    infer(tmp_input, adir, out, perceiver=perceiver_obj, data_root=root)
    state = load_state()
    state.setdefault("run_versions", {})[out.name] = vid
    save_state(state)
    return {"run": out.name, "units": len(tasks), "version": vid,
            "path": str(out.relative_to(ROOT))}


def version_dir_for_run(run: Path, preds: list[dict]) -> Path:
    """按 run 找它实际使用的产物目录：先查记录，再用 artifact_version 反查。"""
    state = load_state()
    vid = (state.get("run_versions") or {}).get(run.name)
    if vid and (VERSIONS / vid / "artifact_manifest.json").exists():
        return VERSIONS / vid
    want = {f"{p.get('rule_id')}@{p.get('rule_version')}": p.get("artifact_version") for p in preds}
    best, best_hits = None, -1
    for d in VERSIONS.iterdir():
        mp = d / "artifact_manifest.json"
        if not mp.exists():
            continue
        entries = json.loads(mp.read_text(encoding="utf-8")).get("entries", [])
        hits = sum(1 for e in entries
                   if want.get(f"{e['rule_id']}@{e['rule_version']}") == e["artifact_version"])
        if hits > best_hits:
            best, best_hits = d, hits
    return best or active_version()[1]


def unit_detail(unit_id: str) -> dict:
    state = load_state()
    run = latest_run(state)
    if not run or not run.exists():
        return {"error": "no_run"}
    preds = {r["audit_unit_id"]: r for r in rows(run)}
    if unit_id not in preds:
        return {"error": "unit_not_found"}
    run_input = run.with_suffix(".input.jsonl")
    task = next((t for t in rows(run_input) if t["audit_unit_id"] == unit_id), None)
    if task is None:
        task = next((t for t in rows(DEFAULT_DATA / "audit_inputs.jsonl") if t["audit_unit_id"] == unit_id), None)
    if task is None:
        pred = preds[unit_id]
        task = {
            "audit_unit_id": unit_id,
            "rule_id": pred.get("rule_id", ""),
            "rule_version": pred.get("rule_version", ""),
            "materials": [],
        }
    adir = version_dir_for_run(run, list(preds.values()))
    artifacts = {}
    for p in (adir / "engine" / "rules").glob("*.json"):
        a = json.loads(p.read_text(encoding="utf-8"))
        artifacts[f"{a['rule_id']}@{a['version']}"] = a
    key = f"{task['rule_id']}@{task['rule_version']}"
    artifact = artifacts.get(key, {})
    citations_path = adir / "engine" / "citations.json"
    citations = json.loads(citations_path.read_text(encoding="utf-8")) if citations_path.exists() else {}
    cite_entry = citations.get(f"{key}#1", {})
    return {
        "unit": preds[unit_id],
        "task": task,
        "version": adir.name,
        "rule": {"rule_id": task["rule_id"], "version": task["rule_version"],
                 "text": artifact.get("rule_text", ""), "citation": cite_entry},
        "materials": task["materials"],
    }


def list_versions() -> dict:
    ensure_baseline()
    state = load_state()
    items = []
    for d in sorted(VERSIONS.iterdir()):
        manifest_path = d / "artifact_manifest.json"
        if not manifest_path.exists():
            continue
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        items.append({
            "id": d.name,
            "entries": len(manifest.get("entries", [])),
            "active": d.name == state.get("active_version"),
            "baseline": d.name == state.get("baseline_version"),
        })
    return {"versions": items, "active": state.get("active_version"),
            "baseline": state.get("baseline_version")}


def compare_runs(baseline_run: str, candidate_run: str) -> dict:
    """真值只在独立子进程里出现（L-STRUCT-04）。"""
    import subprocess
    import tempfile

    base = RUNS / baseline_run
    cand = RUNS / candidate_run
    if not base.exists() or not cand.exists():
        return {"error": "run_not_found"}
    inputs_path = DEFAULT_DATA / "audit_inputs.jsonl"
    if not inputs_path.exists() or not DEFAULT_GOLD.exists():
        missing = [str(p) for p in (inputs_path, DEFAULT_GOLD) if not p.exists()]
        return {"error": "data_not_found", "missing": missing,
                "hint": "请启动时通过 --data-root/--references 或 --kit 指定数据与真值路径。"}
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "diff.json"
        proc = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "compare_runs.py"),
             "--inputs", str(inputs_path),
             "--references", str(DEFAULT_GOLD),
             "--baseline", str(base), "--candidate", str(cand), "--out", str(out)],
            cwd=str(ROOT), capture_output=True, text=True, timeout=120,
        )
        if proc.returncode != 0 or not out.exists():
            return {"error": "compare_failed", "detail": (proc.stderr or "")[:300]}
        return json.loads(out.read_text(encoding="utf-8"))


def latest_non_baseline() -> str | None:
    state = load_state()
    baseline = state.get("baseline_version")
    items = [d.name for d in VERSIONS.iterdir() if (d / "artifact_manifest.json").exists()]
    items = sorted(x for x in items if x != baseline)
    return items[-1] if items else None


def activate(version_id: str) -> dict:
    return set_active(version_id)


def rollback() -> dict:
    state = load_state()
    return set_active(state.get("baseline_version") or ensure_baseline())


def evaluate_plugin(plugin_id: str) -> dict:
    from audit.commands.evaluate import evaluate

    if plugin_id not in PLUGINS:
        return {"error": "unknown_plugin"}
    state = load_state()
    if state.get("plugins", {}).get(plugin_id) is False:
        return {"error": "plugin_disabled", "plugin_id": plugin_id,
                "note": "插件已禁用：不调用、不影响其他插件"}
    run = latest_run(state)
    if not run or not run.exists():
        return {"error": "no_run"}
    inputs_path = DEFAULT_DATA / "audit_inputs.jsonl"
    if not inputs_path.exists() or not DEFAULT_GOLD.exists():
        missing = [str(p) for p in (inputs_path, DEFAULT_GOLD) if not p.exists()]
        return {"error": "data_not_found", "missing": missing,
                "hint": "请启动时通过 --data-root/--references 或 --kit 指定数据与真值路径。"}
    out = ROOT / "ui" / f"report-{plugin_id}.json"
    return evaluate(PLUGINS[plugin_id]["module"], inputs_path,
                    run, DEFAULT_GOLD, out, root=ROOT)



# ---------------------------------------------------------------- 可续跑任务

def _perceiver_for(kind: str, root: Path):
    if kind != "vlm":
        return None
    from audit.perceive.vlm import from_env

    return from_env(root, cache_dir=ROOT / "out" / "cache")


def _publish(job) -> None:
    """把任务结果同步成“最近一次运行”，供证据页与插件页读取。"""
    from audit.jobs import read_jsonl

    RUNS.mkdir(parents=True, exist_ok=True)
    target = RUNS / f"{job.root.name}.jsonl"
    rows_ = read_jsonl(job.out_path)
    target.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows_), encoding="utf-8")
    state = load_state()
    state["last_infer"] = target.name
    state.setdefault("run_versions", {})[target.name] = job.state.get("version")
    if target.name not in state["runs"]:
        state["runs"].append(target.name)
    save_state(state)


def _run_job(job, stop, perceiver_kind: str) -> None:
    from audit.commands.infer import infer
    from audit.config import load_env

    load_env(ROOT / ".env")
    data_root = Path(job.state.get("data_root") or DEFAULT_DATA)
    artifacts = Path(job.state.get("artifacts") or active_version()[1])
    job.set_status("running")
    try:
        infer(job.root / "input.jsonl", artifacts, job.out_path,
              perceiver=_perceiver_for(perceiver_kind, data_root), data_root=data_root,
              job=job, stop=stop)
        job.set_status("stopped" if stop.is_set() else "done")
    except Exception as exc:  # noqa: BLE001
        job.set_status(f"error: {type(exc).__name__}: {exc}"[:200])
    finally:
        _publish(job)


def start_job(perceiver: str, limit: int, data_root: str | None = None) -> dict:
    from audit.jobs import Job

    root = Path(data_root) if data_root else DEFAULT_DATA
    input_file = root / "audit_inputs.jsonl"
    if not input_file.exists():
        return {"error": "input_not_found", "path": str(input_file),
                "hint": "未找到审核输入文件；请启动时通过 --data-root 或 --kit 指定数据目录。"}
    tasks = rows(input_file)
    if limit:
        tasks = tasks[:limit]
    if not tasks:
        return {"error": "empty_input", "path": str(input_file)}
    job_root = JOBS_DIR / (time.strftime("%Y%m%d-%H%M%S") + f"-infer-{perceiver}")
    job = Job(job_root, "infer", [t["audit_unit_id"] for t in tasks])
    job.state["data_root"] = str(root)
    vid, adir = active_version()
    job.state["artifacts"] = str(adir)
    job.state["version"] = vid
    job.set_status("pending")
    (job_root / "input.jsonl").write_text(
        "".join(json.dumps(t, ensure_ascii=False) + "\n" for t in tasks), encoding="utf-8")
    stop = threading.Event()
    CURRENT.update(job_id=job_root.name, stop=stop)
    threading.Thread(target=_run_job, args=(job, stop, perceiver), daemon=True).start()
    return job.counts()


def stop_job() -> dict:
    stop = CURRENT.get("stop")
    if stop is not None:
        stop.set()
    job_id = CURRENT.get("job_id")
    return {"stopping": True, "job_id": job_id}


def resume_job(job_id: str) -> dict:
    from audit.jobs import Job

    job = Job.open(JOBS_DIR / job_id)
    stop = threading.Event()
    CURRENT.update(job_id=job_id, stop=stop)
    kind = "vlm" if "vlm" in job_id else "null"
    threading.Thread(target=_run_job, args=(job, stop, kind), daemon=True).start()
    return job.counts()


def job_status(job_id: str | None = None) -> dict:
    from audit.jobs import Job

    if not job_id:
        job_id = CURRENT.get("job_id")
    if not job_id:
        return {"error": "no_job"}
    job = Job.open(JOBS_DIR / job_id)
    counts = job.counts()
    counts["items"] = [{"id": i["id"], "status": i["status"]} for i in job.state["items"]][:200]
    return counts


# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "O2UI/1.0"

    def log_message(self, fmt, *args):  # 静默默认日志
        return

    def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_GET(self):
        parsed = urlparse(self.path)
        path, qs = parsed.path, parse_qs(parsed.query)
        try:
            if path in ("/", "/index.html"):
                return self._send(200, (ROOT / "ui" / "index.html").read_bytes(), "text/html; charset=utf-8")
            if path == "/api/state":
                return self._json(load_state())
            if path == "/api/rules":
                manifest = {}
                _, adir = active_version()
                mp = adir / "artifact_manifest.json"
                if mp.exists():
                    manifest = {f"{e['rule_id']}@{e['rule_version']}": e
                                for e in json.loads(mp.read_text(encoding="utf-8"))["entries"]}
                rules_path = _resolved_rules_path()
                raw_items = (import_rules(rules_path).get("items", [])
                             if rules_path.exists() else _rules_from_artifacts(adir))
                items = [dict(r, built=f"{r['rule_id']}@{r['version']}" in manifest,
                              artifact_version=manifest.get(f"{r['rule_id']}@{r['version']}", {}).get("artifact_version"),
                              sha256=manifest.get(f"{r['rule_id']}@{r['version']}", {}).get("sha256", "")[:12])
                         for r in raw_items]
                return self._json({"rules": items, "count": len(items),
                                   "built": sum(1 for i in items if i["built"]),
                                   "source": str(rules_path) if rules_path.exists() else str(adir / "engine" / "rules")})
            if path == "/api/units":
                state = load_state()
                run = latest_run(state)
                if not run or not run.exists():
                    return self._json({"units": []})
                preds = rows(run)
                return self._json({"units": [{"id": p["audit_unit_id"], "rule": p["rule_id"],
                                              "version": p["rule_version"], "label": p.get("label"),
                                              "applicability": p.get("applicability"),
                                              "reason_code": p.get("reason_code"),
                                              "evidence": len(p.get("evidence") or [])} for p in preds]})
            if path == "/api/unit":
                return self._json(unit_detail(qs.get("id", [""])[0]))
            if path == "/api/versions":
                return self._json(list_versions())
            if path == "/api/runs":
                RUNS.mkdir(parents=True, exist_ok=True)
                items = []
                for f in sorted(RUNS.glob("*.jsonl"), reverse=True)[:20]:
                    if f.name.endswith((".input.jsonl", ".trace.jsonl")):
                        continue
                    items.append({"run": f.name, "units": len(rows(f))})
                return self._json({"runs": items})
            if path == "/api/compare":
                base = (qs.get("baseline") or [""])[0]
                cand = (qs.get("candidate") or [""])[0]
                if not base or not cand:
                    return self._json({"error": "baseline_and_candidate_required"})
                return self._json(compare_runs(base, cand))
            if path == "/api/job/status":
                return self._json(job_status(qs.get("job_id", [None])[0]))
            if path == "/api/jobs":
                JOBS_DIR.mkdir(parents=True, exist_ok=True)
                jobs = []
                for d in sorted(JOBS_DIR.iterdir(), reverse=True)[:20]:
                    if (d / "state.json").exists():
                        from audit.jobs import Job
                        j = Job.open(d)
                        jobs.append(j.counts())
                return self._json({"jobs": jobs})
            if path == "/api/export":
                state = load_state()
                run = latest_run(state)
                if not run or not run.exists():
                    return self._json({"error": "no_run"}, 404)
                return self._send(200, run.read_bytes(), "application/jsonl; charset=utf-8")
            if path.startswith("/assets/"):
                rel = path[len("/assets/"):]
                target = (DEFAULT_DATA / rel).resolve()
                if not str(target).startswith(str(DEFAULT_DATA.resolve())) or not target.exists():
                    return self._json({"error": "not_found"}, 404)
                suffix = target.suffix.lower()
                ctype = "image/png" if suffix == ".png" else "image/jpeg"
                return self._send(200, target.read_bytes(), ctype)
            return self._json({"error": "not_found"}, 404)
        except Exception as exc:  # noqa: BLE001
            return self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            body = self._body()
            if not LOCK.acquire(blocking=False):
                return self._json({"error": "busy"}, 409)
            try:
                if path == "/api/rules/import":
                    explicit = body.get("path")
                    if explicit:
                        target = Path(explicit)
                        result = import_rules(target)
                    else:
                        target = _resolved_rules_path()
                        if target.exists():
                            result = import_rules(target)
                        else:
                            _, adir = active_version()
                            items = _rules_from_artifacts(adir)
                            result = {"total": len(items), "unique": len(items),
                                      "errors": [], "items": items,
                                      "source": "artifacts"}
                    state = load_state()
                    state["imported_rules"] = result["unique"]
                    if explicit and result["unique"] > 0 and Path(explicit).exists():
                        state["rules_path"] = str(Path(explicit).resolve())
                    save_state(state)
                    return self._json(result)
                if path == "/api/build":
                    return self._json(build_one(body.get("rule_id"), body.get("version")))
                if path == "/api/build/all":
                    vid, _ = new_version("build")
                    set_active(vid)
                    return self._json({"ok": True, "built": "all", "version": vid})
                if path == "/api/infer":
                    result = run_infer(body.get("perceiver", "null"), int(body.get("limit") or 0),
                                       body.get("data_root"))
                    if "error" in result:
                        return self._json(result, 400)
                    state = load_state()
                    state["last_infer"] = result["run"]
                    state["runs"].append(result["run"])
                    save_state(state)
                    return self._json(result)
                if path == "/api/activate":
                    vid = body.get("version")
                    if not vid:
                        state = load_state()
                        vid = (state.get("baseline_version")
                               if body.get("kind") == "baseline" else latest_non_baseline())
                    if not vid:
                        return self._json({"error": "no_version"}, 400)
                    return self._json(activate(vid))
                if path == "/api/rollback":
                    return self._json(rollback())
                if path == "/api/plugins":
                    state = load_state()
                    state["plugins"].update(body.get("plugins") or {})
                    save_state(state)
                    return self._json({"plugins": state["plugins"]})
                if path == "/api/evaluate":
                    report = evaluate_plugin(body.get("plugin", "conclusion"))
                    state = load_state()
                    state["last_evaluate"][body.get("plugin", "conclusion")] = report.get("metrics")
                    save_state(state)
                    return self._json(report)
                if path == "/api/iterate":
                    from audit.commands.iterate import iterate
                    _, adir = active_version()
                    base = Path(body.get("base") or adir)
                    out_id = time.strftime("%Y%m%d-%H%M%S") + "-candidate"
                    out = VERSIONS / out_id
                    report = iterate(base, Path(body["feedback"]), Path(body["input"]), out)
                    return self._json({**report, "version": out_id})
                if path == "/api/job/start":
                    return self._json(start_job(body.get("perceiver", "null"),
                                                int(body.get("limit") or 0),
                                                body.get("data_root")))
                if path == "/api/job/stop":
                    return self._json(stop_job())
                if path == "/api/job/resume":
                    return self._json(resume_job(body["job_id"]))
            finally:
                LOCK.release()
            return self._json({"error": "not_found"}, 404)
        except Exception as exc:  # noqa: BLE001
            return self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--kit", default=None, help="资料包根目录（自动推导 rules/config/data-root/references）")
    ap.add_argument("--rules", default=None, help="rules.jsonl 路径（不指定且不存在时自动读取已编译产物）")
    ap.add_argument("--config", default=None, help="config.json 路径")
    ap.add_argument("--data-root", default=None, help="包含 audit_inputs.jsonl 与图片的数据目录")
    ap.add_argument("--references", default=None, help="audit_gold.jsonl 路径（供评测/对比）")
    args = ap.parse_args()
    configure_paths(args.kit, args.rules, args.config, args.data_root, args.references)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"O2 audit UI -> http://127.0.0.1:{args.port}")
    if not DEFAULT_DATA.exists():
        print(f"[note] data_root not found ({DEFAULT_DATA}); pass --kit or --data-root to run infer/evaluate.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
