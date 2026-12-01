import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


CLI = Path(__file__).resolve().parents[1] / "scripts" / "cpp_review.py"
LEGACY_CHECKS = ["lizard", "cppcheck", "host", "clang"]
SUMMARY_KEYS = {"version", "repo", "sources", "overall", "elapsed_s", "checks"}


def python_command(code):
    return json.dumps([sys.executable, "-B", "-c", code])


def reported_check(name, status="PASS", artifact_text="check output\n", exit_code=0):
    code = (
        "import json, os, sys; from pathlib import Path; "
        "report = Path(os.environ['CPP_REVIEW_CHECK_REPORT']); "
        "artifact = report.with_suffix('.txt'); "
        f"artifact.write_text({artifact_text!r}, encoding='utf-8'); "
        f"report.write_text(json.dumps(dict(status={status!r}, reason='fixture result', "
        "artifacts=[artifact.name])), encoding='utf-8'); "
        f"sys.exit({exit_code})"
    )
    return name + "=" + python_command(code)


class CppReviewContractTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ.get("TEMP") or tempfile.gettempdir())
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "repo with spaces"
        self.repo.mkdir()
        self.source = self.repo / "sample.c"
        self.source.write_text("int value(void) { return 1; }\n", encoding="utf-8")

    def cli_args(self, out, *options):
        return [str(CLI), "--repo", str(self.repo), "--sources", self.source.name,
                "--out-dir", str(out), *options]

    def run_cli(self, *options):
        out = Path(tempfile.mkdtemp(prefix="report-", dir=self.root))
        completed = subprocess.run([sys.executable, "-B", *self.cli_args(out, *options)],
                                   capture_output=True, text=True, timeout=15, check=False)
        self.assertTrue((out / "summary.json").is_file(), completed.stdout + completed.stderr)
        with (out / "summary.json").open(encoding="utf-8") as stream:
            summary = json.load(stream)
        self.assertEqual(set(summary), SUMMARY_KEYS)
        self.assertEqual(summary["version"], 1)
        self.assertEqual(summary["sources"], [self.source.name])
        self.assertEqual(Path(summary["repo"]), self.repo)
        return completed, summary, out

    def profile_report(self, out):
        with (out / "profile-summary.json").open(encoding="utf-8") as stream:
            return json.load(stream)

    def embedded_options(self, *extra_checks):
        clang_report = (
            "import json, os; from pathlib import Path; "
            "Path(os.environ['CPP_REVIEW_CLANG_REPORT']).write_text(json.dumps("
            "dict(planned=1, invoked=1, parse_failed=0, skipped=0, warnings=0)), encoding='utf-8')"
        )
        return (
            "--profile", "embedded", "--checks", ",".join(("host", "clang", "coverage", *extra_checks)),
            "--host-cmd", python_command("print('host suite completed')"),
            "--clang-cmd", python_command(clang_report),
            "--check-cmd", reported_check("coverage"),
        )

    def test_legacy_default_order_skip_and_v1_schema(self):
        run, summary, out = self.run_cli(
            "--lizard-bin", str(self.root / "missing-lizard"),
            "--cppcheck-bin", str(self.root / "missing-cppcheck"),
        )
        self.assertEqual(list(summary["checks"]), LEGACY_CHECKS)
        self.assertTrue(all(row["status"] == "SKIPPED" for row in summary["checks"].values()))
        self.assertEqual((run.returncode, summary["overall"]), (0, "SKIPPED"))
        self.assertFalse((out / "profile-summary.json").exists())

    def test_legacy_default_budget_shared_by_all_checks(self):
        spec = importlib.util.spec_from_file_location("cpp_review_under_test", CLI)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        args = self.cli_args(self.root / "legacy-budget")
        with (patch.object(sys, "argv", args),
              patch.object(module.time, "monotonic", side_effect=[10, 25]),
              patch.object(module, "run_builtin", return_value=module.result("PASS", "fixture")) as runner,
              contextlib.redirect_stdout(io.StringIO())):
            self.assertEqual(module.main(), 0)
        self.assertEqual([(call.args[0], call.args[2]) for call in runner.call_args_list],
                         [(name, 130) for name in LEGACY_CHECKS])

    def test_legacy_failure_and_exec_error_exit_codes(self):
        with self.subTest("test failure"):
            run, summary, _ = self.run_cli("--checks", "host", "--host-cmd",
                                           python_command("raise SystemExit(1)"))
            self.assertEqual((run.returncode, summary["overall"]), (1, "FAIL"))
            self.assertEqual(summary["checks"]["host"]["exit_code"], 1)
        with self.subTest("missing clang evidence halts later host"):
            run, summary, out = self.run_cli("--checks", "clang,host",
                                             "--clang-cmd", python_command("pass"),
                                             "--host-cmd", python_command("print('must not run')"))
            self.assertEqual((run.returncode, summary["overall"]), (2, "EXEC_ERROR"))
            self.assertEqual(summary["checks"]["host"], {
                "status": "SKIPPED", "reason": "stopped following an execution error",
            })
            self.assertFalse((out / "host.stdout.log").exists())

    def test_explicit_linux_enforces_baseline_and_preserves_v1_checks(self):
        run, summary, out = self.run_cli("--profile", "linux", "--checks", "host",
                                         "--host-cmd", python_command("print('host suite completed')"))
        report = self.profile_report(out)
        self.assertEqual(report["profile"], "linux")
        self.assertEqual(report["required_checks"], [*LEGACY_CHECKS, "coverage", "asan", "ubsan"])
        self.assertEqual(set(report["required_skipped"]), {"lizard", "cppcheck", "clang", "coverage", "asan", "ubsan"})
        self.assertEqual((run.returncode, report["overall"], report["complete"]), (1, "SKIPPED", False))
        self.assertEqual((list(summary["checks"]), summary["overall"]), (["host"], "PASS"))

    def test_embedded_profile_optional_skips_allow_pass(self):
        run, summary, out = self.run_cli(*self.embedded_options("valgrind", "fuzz"),
                                         "--check-cmd", "fuzz=" + json.dumps([str(self.root / "missing-fuzz")]))
        report = self.profile_report(out)
        self.assertEqual((report["profile"], report["required_checks"]), ("embedded", ["clang", "host", "coverage"]))
        checks = report["checks"]
        self.assertEqual((run.returncode, report["overall"], report["complete"]), (0, "PASS", True))
        self.assertEqual(checks["valgrind"]["status"], "SKIPPED")
        self.assertEqual(checks["fuzz"]["status"], "SKIPPED")
        self.assertEqual(checks["coverage"]["status"], "PASS")
        for name in (checks["coverage"]["stdout"], checks["coverage"]["stderr"],
                     checks["coverage"]["evidence"], *checks["coverage"]["artifacts"]):
            self.assertTrue((out / name).is_file(), name)
        self.assertEqual(list(summary["checks"]), ["host", "clang"])

    def test_missing_risk_specific_required_check_blocks_pass(self):
        run, _, out = self.run_cli(*self.embedded_options("tsan"), "--require-check", "tsan")
        report = self.profile_report(out)
        self.assertEqual(report["required_skipped"], ["tsan"])
        self.assertEqual((run.returncode, report["overall"], report["complete"]), (1, "SKIPPED", False))
        self.assertIn("incomplete", run.stdout)

    def test_auto_is_unconfirmed_without_target_evidence(self):
        run, _, out = self.run_cli("--profile", "auto", *self.embedded_options()[2:])
        report = self.profile_report(out)
        self.assertEqual((report["requested_profile"], report["profile"]), ("auto", "unconfirmed"))
        self.assertEqual(report["required_skipped"], [])
        self.assertEqual((run.returncode, report["overall"], report["complete"]), (1, "SKIPPED", False))

    def test_auto_infers_only_consistent_selected_compiler_targets(self):
        database = self.repo / "compile_commands.json"
        for targets, expected in (
            (["aarch64-linux-gnu"], "linux"),
            (["arm-none-eabi"], "embedded"),
            (["aarch64-linux-gnu", "arm-none-eabi"], "unconfirmed"),
            ([], "unconfirmed"),
        ):
            with self.subTest(targets=targets):
                arguments = [["clang", f"--target={target}"] for target in targets] or [["cc"]]
                entries = [{"directory": str(self.repo), "file": self.source.name,
                            "arguments": [*argv, "-c", self.source.name]} for argv in arguments]
                entries.append({"directory": str(self.repo), "file": "unselected.c",
                                "arguments": ["clang", "--target=riscv32-none-elf", "-c", "unselected.c"]})
                database.write_text(json.dumps(entries), encoding="utf-8")
                _, _, out = self.run_cli("--profile", "auto", "--checks", "host",
                                          "--compile-commands", database.name)
                self.assertEqual(self.profile_report(out)["profile"], expected)

    def test_external_runner_timeout_is_execution_error(self):
        run, _, out = self.run_cli("--profile", "linux", "--checks", "fuzz",
                                    "--check-timeout", "0.3",
                                    "--check-cmd", "fuzz=" + python_command("import time; time.sleep(5)"))
        report = self.profile_report(out)
        check = report["checks"]["fuzz"]
        self.assertEqual((run.returncode, report["overall"], check["status"]), (2, "EXEC_ERROR", "EXEC_ERROR"))
        self.assertIn("timed out", check["reason"])
        self.assertTrue((out / check["stdout"]).is_file())

    def test_external_missing_or_empty_evidence_is_execution_error(self):
        for spec in (
            "coverage=" + python_command("pass"),
            "coverage=" + python_command(
                "import os; from pathlib import Path; "
                "Path(os.environ['CPP_REVIEW_CHECK_REPORT']).write_text('{}', encoding='utf-8')"
            ),
            reported_check("coverage", artifact_text=""),
        ):
            with self.subTest(spec=spec):
                run, _, out = self.run_cli("--profile", "embedded", "--checks", "coverage",
                                            "--check-cmd", spec)
                report = self.profile_report(out)
                self.assertEqual((run.returncode, report["checks"]["coverage"]["status"]), (2, "EXEC_ERROR"))

    def test_external_findings_with_valid_evidence_fail_gate(self):
        run, _, out = self.run_cli(*self.embedded_options("tsan"),
                                     "--check-cmd", reported_check("tsan", status="FAIL", exit_code=1))
        report = self.profile_report(out)
        self.assertEqual((run.returncode, report["overall"], report["complete"]), (1, "FAIL", True))
        self.assertEqual(report["checks"]["tsan"]["status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
