"""验证提交包解压后（不含 O2_AI商品审核官_资料包）Web UI 仍可正常启动与操作。"""
from __future__ import annotations

import io
import json
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ui import server as ui_server  # noqa: E402

BUILD = ROOT / "build"


class StandaloneWebUI(unittest.TestCase):
    def setUp(self):
        if not (BUILD / "artifact_manifest.json").exists():
            self.skipTest("build/ 不存在")
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        missing_kit = self.root / "nonexistent_kit"

        self.patches = [
            patch.object(ui_server, "STATE", self.root / "ui" / "state.json"),
            patch.object(ui_server, "RUNS", self.root / "ui" / "runs"),
            patch.object(ui_server, "JOBS_DIR", self.root / "ui" / "jobs"),
            patch.object(ui_server, "VERSIONS", self.root / "ui" / "versions"),
            patch.object(ui_server, "KIT_DIR", missing_kit),
            patch.object(ui_server, "DEFAULT_RULES", missing_kit / "rules.jsonl"),
            patch.object(ui_server, "DEFAULT_CONFIG", missing_kit / "config.json"),
            patch.object(ui_server, "DEFAULT_DATA", missing_kit / "inputs"),
            patch.object(ui_server, "DEFAULT_GOLD", missing_kit / "gold.jsonl"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def _call(self, method: str, path: str, body: dict | None = None) -> tuple[int, bytes]:
        raw_in = json.dumps(body).encode("utf-8") if body is not None else b""
        handler = object.__new__(ui_server.Handler)
        handler.path = path
        handler.headers = {"Content-Length": str(len(raw_in))}
        handler.rfile = io.BytesIO(raw_in)
        captured: dict = {}

        def _capture_send(code: int, payload: bytes, ctype: str = "application/json; charset=utf-8"):
            captured["code"] = code
            captured["body"] = payload
            captured["ctype"] = ctype

        handler._send = _capture_send
        if method == "GET":
            handler.do_GET()
        else:
            handler.do_POST()
        return captured["code"], captured["body"]

    def test_web_serves_without_data_kit(self):
        code, html = self._call("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(b"<html", html.lower())

        code, raw = self._call("GET", "/api/rules")
        self.assertEqual(code, 200)
        rules = json.loads(raw.decode("utf-8"))
        self.assertEqual(rules["count"], 62)
        self.assertEqual(rules["built"], 62)

        code, raw = self._call("POST", "/api/rules/import", {})
        self.assertEqual(code, 200)
        imp = json.loads(raw.decode("utf-8"))
        self.assertEqual(imp["unique"], 62)
        self.assertEqual(imp["errors"], [])

        code, raw = self._call("GET", "/api/versions")
        self.assertEqual(code, 200)
        vers = json.loads(raw.decode("utf-8"))
        self.assertEqual(vers["baseline"], "baseline")

        code, raw = self._call("POST", "/api/build", {"rule_id": "R013", "version": "3.0"})
        self.assertEqual(code, 200)
        built = json.loads(raw.decode("utf-8"))
        self.assertTrue(built["ok"])

        code, raw = self._call("POST", "/api/infer", {"perceiver": "null", "limit": 2})
        self.assertEqual(code, 400)
        err = json.loads(raw.decode("utf-8"))
        self.assertEqual(err["error"], "input_not_found")

    def test_audit_entry_is_on_evidence_page_only(self):
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        build = html.split('<section id="build">', 1)[1].split('<section id="evidence">', 1)[0]
        evidence = html.split('<section id="evidence">', 1)[1].split('<section id="versions">', 1)[0]
        self.assertNotIn('onclick="startJob()"', build)
        self.assertNotIn('id="jobLimit"', build)
        self.assertEqual(evidence.count('onclick="startJob()"'), 1)
        self.assertIn('onclick="stopJob()"', evidence)
        self.assertIn('id="jobList"', evidence)
        self.assertIn('href="/api/export"', evidence)

    def test_feedback_and_version_switch_explain_historical_results(self):
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        self.assertIn('onclick="closeFeedbackReport()"', html)
        self.assertIn('onclick="resetFeedbackForm()"', html)
        self.assertIn('候选不会自动激活', html)
        self.assertIn('历史结果不变；请重跑同一批题并比较', html)
        self.assertIn('正式发布仍须组织方保护集核验', html)

    def test_configure_paths_overrides_defaults(self):
        custom = self.root / "my_kit"
        ui_server.configure_paths(kit=str(custom))
        self.assertEqual(ui_server.DEFAULT_RULES, custom.resolve() / "04_最小对接样例" / "rules.jsonl")
        self.assertEqual(ui_server.DEFAULT_DATA, custom.resolve() / "03_公开开发集" / "inputs")
        self.assertEqual(ui_server.DEFAULT_GOLD,
                         custom.resolve() / "03_公开开发集" / "references" / "audit_gold.jsonl")

    def test_run_info_tracks_actual_input_and_mode(self):
        ui_server.RUNS.mkdir(parents=True)
        run = ui_server.RUNS / "probe.jsonl"
        run.write_text('{"audit_unit_id":"u1"}\n', encoding="utf-8")
        run.with_suffix(".input.jsonl").write_text(
            '{"audit_unit_id":"u1","metadata":{"market":"Q"}}\n', encoding="utf-8")
        state = ui_server.load_state()
        state["run_versions"] = {run.name: "baseline"}
        state["run_perceivers"] = {run.name: "vlm"}
        ui_server.save_state(state)
        info = ui_server.run_info(run)
        self.assertEqual((info["version"], info["perceiver"]), ("baseline", "vlm"))
        self.assertTrue(info["input_recorded"])
        self.assertIn("u1", info["input_signatures"])
        code, raw = self._call("GET", "/api/runs")
        self.assertEqual(code, 200)
        listed = json.loads(raw)["runs"]
        self.assertEqual(listed[0]["run"], run.name)
        self.assertEqual((listed[0]["version"], listed[0]["perceiver"]),
                         ("baseline", "vlm"))

    def test_plugin_evaluates_selected_run_with_its_saved_input(self):
        ui_server.ensure_baseline()
        ui_server.RUNS.mkdir(parents=True, exist_ok=True)
        ui_server.DEFAULT_GOLD.parent.mkdir(parents=True, exist_ok=True)
        ui_server.DEFAULT_GOLD.write_text("{}\n", encoding="utf-8")
        for name in ("old.jsonl", "new.jsonl"):
            run = ui_server.RUNS / name
            run.write_text('{"audit_unit_id":"u1"}\n', encoding="utf-8")
            run.with_suffix(".input.jsonl").write_text(
                '{"audit_unit_id":"u1"}\n', encoding="utf-8")
        state = ui_server.load_state()
        state["last_infer"] = "new.jsonl"
        state["run_versions"] = {"old.jsonl": "baseline", "new.jsonl": "baseline"}
        state["run_perceivers"] = {"old.jsonl": "vlm", "new.jsonl": "null"}
        ui_server.save_state(state)
        with patch("audit.commands.evaluate.evaluate", return_value={
            "plugin_id": "conclusion", "plugin_version": "1", "metrics": {}, "errors": []
        }) as evaluate:
            code, raw = self._call("POST", "/api/evaluate", {
                "plugin": "conclusion", "run": "old.jsonl"})
        self.assertEqual(code, 200)
        result = json.loads(raw)
        self.assertEqual((result["evaluated_run"], result["run_version"], result["perceiver"]),
                         ("old.jsonl", "baseline", "vlm"))
        self.assertEqual(evaluate.call_args.args[1:3],
                         (ui_server.RUNS / "old.input.jsonl", ui_server.RUNS / "old.jsonl"))

    def test_plugin_rejects_run_without_input_snapshot(self):
        ui_server.RUNS.mkdir(parents=True, exist_ok=True)
        (ui_server.RUNS / "orphan.jsonl").write_text("{}\n", encoding="utf-8")
        code, raw = self._call("POST", "/api/evaluate", {
            "plugin": "conclusion", "run": "orphan.jsonl"})
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["error"], "run_input_not_found")

    def test_completed_job_is_published_before_status_becomes_done(self):
        events = []

        class FakeJob:
            root = self.root / "job"
            out_path = root / "results.jsonl"
            state = {"data_root": str(self.root), "artifacts": str(BUILD)}

            def set_status(self, status):
                events.append(status)

        with patch("audit.commands.infer.infer", side_effect=lambda *a, **kw: events.append("infer")), \
             patch("ui.server._publish", side_effect=lambda job: events.append("publish")):
            ui_server._run_job(FakeJob(), threading.Event(), "null")
        self.assertEqual(events, ["running", "infer", "publish", "done"])

    def test_interrupted_job_can_resume_after_process_restart(self):
        from audit.jobs import Job

        job = Job(ui_server.JOBS_DIR / "interrupted-infer-vlm", "infer", ["u1"])
        job.state["perceiver"] = "vlm"
        job.set_status("running")
        old = dict(ui_server.CURRENT)
        ui_server.CURRENT.update(job_id=None, stop=None)
        try:
            with patch("ui.server.threading.Thread") as thread:
                result = ui_server.resume_job(job.root.name)
            self.assertEqual(result["job_id"], job.root.name)
            self.assertEqual(thread.call_args.kwargs["args"][2], "vlm")
            self.assertEqual(ui_server.resume_job(job.root.name)["error"], "job_already_running")
        finally:
            ui_server.CURRENT.clear()
            ui_server.CURRENT.update(old)

    def test_version_page_links_versions_to_saved_runs(self):
        html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="activeVersionSummary"', html)
        self.assertIn('onclick="showVersionRuns(', html)
        self.assertIn('onclick="goToAuditRun(', html)
        self.assertIn('SELECTED_RUN = run;', html)
        self.assertIn('规则内容与基线相同；独立保存的版本记录', html)

    def test_candidate_feedback_report_survives_reload(self):
        ui_server.ensure_baseline()
        candidate = ui_server.VERSIONS / "candidate-report"
        shutil.copytree(ui_server.VERSIONS / "baseline", candidate)
        report = {"feedback_id": "teacher-1", "action": "no_change",
                  "decisions": [{"packet_id": "p1", "decision": "reject",
                                 "reason": "与规则原文不符", "rule_citations": ["B001@3.0#2"]}]}
        (candidate / "iteration_report.json").write_text(
            json.dumps(report, ensure_ascii=False), encoding="utf-8")
        code, raw = self._call("GET", "/api/versions")
        listed = json.loads(raw)["versions"]
        self.assertEqual(code, 200)
        self.assertTrue(next(v for v in listed if v["id"] == candidate.name)["has_feedback_report"])
        code, raw = self._call("GET", "/api/iteration/report?version=candidate-report")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["report"], report)
        code, raw = self._call("GET", "/api/iteration/report?version=..")
        self.assertEqual(code, 404)
        self.assertEqual(json.loads(raw)["error"], "version_not_found")

    def test_feedback_route_shows_decisions_without_activation(self):
        ui_server.ensure_baseline()
        from audit.version.artifacts import path_digest
        packet = {"schema_version": "1.3.1", "feedback_id": "f1",
                  "base_artifact_sha256": path_digest(ui_server.VERSIONS / "baseline"),
                  "items": []}
        candidate = ui_server.VERSIONS / "active-candidate"
        shutil.copytree(ui_server.VERSIONS / "baseline", candidate)
        ui_server.set_active(candidate.name)
        code, raw = self._call("POST", "/api/feedback/preview",
                               {"feedback_data": json.dumps(packet)})
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(raw)["matches"])
        with patch("audit.commands.iterate.iterate", return_value={
            "action": "no_change", "decisions": [{"packet_id": "p1", "decision": "defer",
                                                    "reason": "需核对原文", "rule_citations": []}]}) as run_iterate:
            code, raw = self._call("POST", "/api/iterate",
                                   {"feedback_data": json.dumps(packet), "input_data": ""})
        result = json.loads(raw)
        self.assertEqual(code, 200)
        self.assertEqual(run_iterate.call_args.args[0], ui_server.VERSIONS / "baseline")
        self.assertEqual(result["decisions"][0]["decision"], "defer")
        self.assertEqual(ui_server.load_state()["active_version"], candidate.name)
        packet["base_artifact_sha256"] = "0" * 64
        code, raw = self._call("POST", "/api/iterate",
                               {"feedback_data": json.dumps(packet), "input_data": ""})
        self.assertEqual(code, 400)
        self.assertEqual(json.loads(raw)["error"], "feedback_baseline_hash_mismatch")

    def test_import_errors_duplicates_activation_and_persistence(self):
        source = self.root / "rules.jsonl"
        row = {"rule_id": "R013", "version": "3.0", "rule_text": "材料编号规则"}
        source.write_text("\n".join([json.dumps(row, ensure_ascii=False),
                                     json.dumps(row, ensure_ascii=False), "{bad json"]),
                          encoding="utf-8")
        for _ in range(2):
            code, raw = self._call("POST", "/api/rules/import", {"path": str(source)})
            self.assertEqual(code, 200)
            result = json.loads(raw)
            self.assertEqual(result["unique"], 1)
            self.assertEqual([e["line"] for e in result["errors"]], [2, 3])

        ui_server.ensure_baseline()
        candidate = ui_server.VERSIONS / "candidate-test"
        shutil.copytree(ui_server.VERSIONS / "baseline", candidate)
        code, raw = self._call("POST", "/api/activate", {"version": "candidate-test"})
        self.assertEqual(json.loads(raw)["active"], "candidate-test")
        code, raw = self._call("POST", "/api/plugins", {"plugins": {"evidence": False}})
        self.assertFalse(json.loads(raw)["plugins"]["evidence"])
        self.assertEqual(ui_server.load_state()["active_version"], "candidate-test")
        self.assertFalse(ui_server.load_state()["plugins"]["evidence"])
        code, raw = self._call("POST", "/api/rollback", {})
        self.assertEqual(json.loads(raw)["active"], "baseline")

    def test_old_run_is_marked_historical_after_version_switch(self):
        ui_server.ensure_baseline()
        ui_server.RUNS.mkdir(parents=True)
        run = ui_server.RUNS / "old.jsonl"
        run.write_text(json.dumps({"audit_unit_id": "u1", "rule_id": "R013",
                                   "rule_version": "3.0", "label": "pass"}) + "\n",
                       encoding="utf-8")
        state = ui_server.load_state()
        state["last_infer"] = run.name
        state["run_versions"] = {run.name: "baseline"}
        ui_server.save_state(state)
        candidate = ui_server.VERSIONS / "candidate-test"
        shutil.copytree(ui_server.VERSIONS / "baseline", candidate)
        ui_server.set_active("candidate-test")
        code, raw = self._call("GET", "/api/units")
        result = json.loads(raw)
        self.assertEqual(code, 200)
        self.assertTrue(result["historical"])
        self.assertEqual(result["run_version"], "baseline")
        self.assertEqual(result["active_version"], "candidate-test")
        self.assertEqual(len(result["units"]), 1)

    def test_select_historical_run_uses_its_own_prediction_and_version(self):
        ui_server.ensure_baseline()
        ui_server.RUNS.mkdir(parents=True)
        old = ui_server.RUNS / "old.jsonl"
        new = ui_server.RUNS / "new.jsonl"
        for path, label in ((old, "reject"), (new, "pass")):
            path.write_text(json.dumps({"audit_unit_id": "u1", "rule_id": "R013",
                                        "rule_version": "3.0", "label": label,
                                        "evidence": []}) + "\n", encoding="utf-8")
        state = ui_server.load_state()
        state["last_infer"] = new.name
        state["run_versions"] = {old.name: "baseline", new.name: "baseline"}
        ui_server.save_state(state)
        code, raw = self._call("GET", "/api/units?run=old.jsonl")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["units"][0]["label"], "reject")
        code, raw = self._call("GET", "/api/unit?id=u1&run=old.jsonl")
        self.assertEqual(code, 200)
        detail = json.loads(raw)
        self.assertEqual((detail["run"], detail["unit"]["label"], detail["version"]),
                         ("old.jsonl", "reject", "baseline"))
        code, raw = self._call("GET", "/api/units?run=../state.json")
        self.assertEqual(code, 404)
        self.assertEqual(json.loads(raw)["error"], "run_not_found")


    def test_changed_rule_source_requires_rebuild_and_version_diff_is_visible(self):
        code, raw = self._call("GET", "/api/rules")
        self.assertEqual(code, 200)
        first = json.loads(raw.decode("utf-8"))["rules"][0]
        artifact = json.loads((BUILD / "engine" / "rules" /
                               f"{first['rule_id']}@{first['version']}.json").read_text(encoding="utf-8"))
        from audit.build.compile_rules import RULE_FIELDS
        changed = {k: artifact[k] for k in RULE_FIELDS if k in artifact}
        source = self.root / "changed-rules.jsonl"
        source.write_text(json.dumps(changed, ensure_ascii=False) + "\n", encoding="utf-8")
        code, _ = self._call("POST", "/api/rules/import", {"path": str(source)})
        self.assertEqual(code, 200)
        code, raw = self._call("GET", "/api/rules")
        self.assertFalse(json.loads(raw.decode("utf-8"))["rules"][0]["stale"])
        with patch("audit.build.compile_rules.compile_rule",
                   return_value={"artifact_version": "new-policy-version"}):
            code, raw = self._call("GET", "/api/rules")
        policy_row = json.loads(raw.decode("utf-8"))["rules"][0]
        self.assertTrue(policy_row["stale"])
        self.assertEqual(policy_row["stale_reason"], "policy_code_changed")
        changed["rule_text"] += " 测试新增条款。"
        source.write_text(json.dumps(changed, ensure_ascii=False) + "\n", encoding="utf-8")
        code, raw = self._call("GET", "/api/rules")
        listed = json.loads(raw.decode("utf-8"))["rules"]
        self.assertEqual(len(listed), 1)
        self.assertTrue(listed[0]["built"])
        self.assertTrue(listed[0]["stale"])

        baseline = ui_server.VERSIONS / "baseline"
        candidate = ui_server.VERSIONS / "candidate-test"
        shutil.copytree(baseline, candidate)
        manifest_path = candidate / "artifact_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["entries"][0]["sha256"] = "changed-for-test"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        versions = ui_server.list_versions()["versions"]
        diff = next(v for v in versions if v["id"] == "candidate-test")
        self.assertEqual(len(diff["changed_from_baseline"]), 1)


if __name__ == "__main__":
    unittest.main()
