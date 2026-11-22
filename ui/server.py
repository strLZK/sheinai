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
DEFAULT_RULES = ROOT / "O2_AI商品审核官_资料包" / "04_最小对接样例" / "rules.jsonl"
DEFAULT_CONFIG = ROOT / "O2_AI商品审核官_资料包" / "04_最小对接样例" / "config.json"
DEFAULT_DATA = ROOT / "O2_AI商品审核官_资料包" / "03_公开开发集" / "inputs"
DEFAULT_GOLD = ROOT / "O2_AI商品审核官_资料包" / "03_公开开发集" / "references" / "audit_gold.jsonl"
BUILD = ROOT / "build"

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
    from audit.version.artifacts import read_jsonl, write_json, content_version

    manifest_path = BUILD / "artifact_manifest.json"
    if not manifest_path.exists():
        compile_rules.build(DEFAULT_RULES, DEFAULT_CONFIG, BUILD, force=True)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    rules = read_jsonl(DEFAULT_RULES)
    target = [r for r in rules if r["rule_id"] == rule_id and (version is None or r["version"] == version)]
    if not target:
        return {"ok": False, "error": "rule_not_found"}
    runtime = json.loads((BUILD / "engine" / "runtime.json").read_text(encoding="utf-8"))
    runtime_sha = content_version(runtime)
    for row in target:
        compiled = compile_rules.compile_rule(row)
        compiled["runtime_sha256"] = runtime_sha
        rel = f"engine/rules/{compiled['rule_id']}@{compiled['version']}.json"
        write_json(BUILD / rel, compiled)
        from audit.version.artifacts import manifest_entry
        entry = manifest_entry(compiled["rule_id"], compiled["version"],
                               compiled["artifact_version"], rel, BUILD)
        manifest["entries"] = [e for e in manifest["entries"]
                               if not (e["rule_id"] == compiled["rule_id"]
                                       and e["rule_version"] == compiled["version"])] + [entry]
    write_json(manifest_path, manifest)
    return {"ok": True, "built": len(target), "rules": [f"{r['rule_id']}@{r['version']}" for r in target]}


def run_infer(perceiver: str, limit: int) -> dict:
    from audit.commands.infer import infer
    from audit.config import load_env

    load_env(ROOT / ".env")
    RUNS.mkdir(parents=True, exist_ok=True)
    name = time.strftime("%Y%m%d-%H%M%S") + f"-{perceiver}"
    out = RUNS / f"{name}.jsonl"
    tasks = rows(DEFAULT_DATA / "audit_inputs.jsonl")[:limit] if limit else rows(DEFAULT_DATA / "audit_inputs.jsonl")
    tmp_input = RUNS / f"{name}.input.jsonl"
    tmp_input.write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in tasks), encoding="utf-8")
    perceiver_obj = None
    if perceiver == "vlm":
        from audit.perceive.vlm import from_env

        perceiver_obj = from_env(DEFAULT_DATA, cache_dir=ROOT / "out" / "cache")
    infer(tmp_input, BUILD, out, perceiver=perceiver_obj, data_root=DEFAULT_DATA)
    return {"run": out.name, "units": len(tasks), "path": str(out.relative_to(ROOT))}


def unit_detail(unit_id: str) -> dict:
    state = load_state()
    run = latest_run(state)
    if not run or not run.exists():
        return {"error": "no_run"}
    preds = {r["audit_unit_id"]: r for r in rows(run)}
    if unit_id not in preds:
        return {"error": "unit_not_found"}
    task = next((t for t in rows(DEFAULT_DATA / "audit_inputs.jsonl") if t["audit_unit_id"] == unit_id), None)
    artifacts = {}
    for p in (BUILD / "engine" / "rules").glob("*.json"):
        a = json.loads(p.read_text(encoding="utf-8"))
        artifacts[f"{a['rule_id']}@{a['version']}"] = a
    key = f"{task['rule_id']}@{task['rule_version']}"
    artifact = artifacts.get(key, {})
    citations_path = BUILD / "engine" / "citations.json"
    citations = json.loads(citations_path.read_text(encoding="utf-8")) if citations_path.exists() else {}
    cite_entry = citations.get(f"{key}#1", {})
    return {
        "unit": preds[unit_id],
        "task": task,
        "rule": {"rule_id": task["rule_id"], "version": task["rule_version"],
                 "text": artifact.get("rule_text", ""), "citation": cite_entry},
        "materials": task["materials"],
    }


def versions() -> dict:
    state = load_state()
    run = latest_run(state)
    if not run or not run.exists():
        return {"error": "no_run"}
    preds = rows(run)
    gold = {g["audit_unit_id"]: g for g in rows(DEFAULT_GOLD)}
    counts = {"fixed": 0, "new_error": 0, "unchanged": 0, "unknown": 0}
    detail = []
    for p in preds:
        g = gold.get(p["audit_unit_id"])
        if not g:
            counts["unknown"] += 1
            continue
        ok = p.get("label") == g["label"] and p.get("applicability") == g["applicability"]
        if ok:
            counts["unchanged"] += 1
        else:
            counts["new_error"] += 1
            detail.append({"unit": p["audit_unit_id"], "rule": p["rule_id"],
                           "gold": f"{g['label']}/{g['applicability']}",
                           "got": f"{p.get('label')}/{p.get('applicability')}"})
    return {"counts": counts, "detail": detail[:50], "active": state.get("active", "baseline")}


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
    out = ROOT / "ui" / f"report-{plugin_id}.json"
    return evaluate(PLUGINS[plugin_id]["module"], DEFAULT_DATA / "audit_inputs.jsonl",
                    run, DEFAULT_GOLD, out, root=ROOT)


def activate(kind: str) -> dict:
    state = load_state()
    state["active"] = kind
    save_state(state)
    return {"active": kind}


def rollback() -> dict:
    state = load_state()
    state["active"] = "baseline"
    save_state(state)
    return {"active": "baseline"}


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
    if target.name not in state["runs"]:
        state["runs"].append(target.name)
    save_state(state)


def _run_job(job, stop, perceiver_kind: str) -> None:
    from audit.commands.infer import infer
    from audit.config import load_env

    load_env(ROOT / ".env")
    data_root = Path(job.state.get("data_root") or DEFAULT_DATA)
    job.set_status("running")
    try:
        infer(job.root / "input.jsonl", BUILD, job.out_path,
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
    tasks = rows(root / "audit_inputs.jsonl")
    if limit:
        tasks = tasks[:limit]
    job_root = JOBS_DIR / (time.strftime("%Y%m%d-%H%M%S") + f"-infer-{perceiver}")
    job = Job(job_root, "infer", [t["audit_unit_id"] for t in tasks])
    job.state["data_root"] = str(root)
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
                state = load_state()
                import_rules(DEFAULT_RULES)
                manifest = {}
                mp = BUILD / "artifact_manifest.json"
                if mp.exists():
                    manifest = {f"{e['rule_id']}@{e['rule_version']}": e
                                for e in json.loads(mp.read_text(encoding="utf-8"))["entries"]}
                items = [dict(r, built=f"{r['rule_id']}@{r['version']}" in manifest,
                              artifact_version=manifest.get(f"{r['rule_id']}@{r['version']}", {}).get("artifact_version"),
                              sha256=manifest.get(f"{r['rule_id']}@{r['version']}", {}).get("sha256", "")[:12])
                         for r in import_rules(DEFAULT_RULES).get("items", [])]
                return self._json({"rules": items, "count": len(items),
                                   "built": sum(1 for i in items if i["built"])})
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
                return self._json(versions())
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
                    result = import_rules(Path(body.get("path") or DEFAULT_RULES))
                    state = load_state()
                    state["imported_rules"] = result["unique"]
                    save_state(state)
                    return self._json(result)
                if path == "/api/build":
                    return self._json(build_one(body.get("rule_id"), body.get("version")))
                if path == "/api/build/all":
                    from audit.build import compile_rules
                    manifest = compile_rules.build(DEFAULT_RULES, DEFAULT_CONFIG, BUILD, force=True)
                    return self._json({"ok": True, "built": len(manifest["entries"])})
                if path == "/api/infer":
                    result = run_infer(body.get("perceiver", "null"), int(body.get("limit") or 0))
                    state = load_state()
                    state["last_infer"] = result["run"]
                    state["runs"].append(result["run"])
                    save_state(state)
                    return self._json(result)
                if path == "/api/activate":
                    return self._json(activate(body.get("kind", "candidate")))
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
                    base = Path(body["base"])
                    out = Path(body["out"])
                    if out.exists():
                        shutil.rmtree(out)
                    report = iterate(base, Path(body["feedback"]), Path(body["input"]), out)
                    return self._json(report)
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
    args = ap.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"O2 audit UI -> http://127.0.0.1:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
