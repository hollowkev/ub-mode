#!/usr/bin/env python3
"""Run C/C++ checks and write raw reports plus a four-state summary."""
import argparse
import csv
import json
import os
import shlex
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path


CHECKS = ("lizard", "cppcheck", "host", "clang")
SEVERITIES = ("error", "warning", "performance", "portability", "information")


def command_args(value):
    """Accept a native command line or a JSON array of arguments."""
    if value.lstrip().startswith("["):
        args = json.loads(value)
        if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
            raise ValueError("expected a JSON array of strings")
        return args
    if os.name != "nt":
        return shlex.split(value)

    import ctypes
    from ctypes import wintypes

    count = ctypes.c_int()
    parse = ctypes.windll.shell32.CommandLineToArgvW
    parse.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int))
    parse.restype = ctypes.POINTER(wintypes.LPWSTR)
    argv = parse("review " + value, ctypes.byref(count))
    if not argv:
        raise ValueError("could not parse Windows command line")
    release = ctypes.windll.kernel32.LocalFree
    release.argtypes = (wintypes.HLOCAL,)
    release.restype = wintypes.HLOCAL
    try:
        return [argv[i] for i in range(1, count.value)]
    finally:
        release(ctypes.cast(argv, wintypes.HLOCAL))


def find_tool(name, explicit, repo):
    if explicit:
        candidate = Path(explicit).expanduser()
        if candidate.is_absolute() or candidate.parent != Path(".") or (repo / candidate).is_file():
            explicit = str((repo / candidate).resolve())
        return shutil.which(explicit), f"explicit executable not found: {explicit}"

    found = shutil.which(name)
    if found:
        return found, ""

    if name == "lizard":
        base = os.environ.get("LOCALAPPDATA")
        relative = Path("ub-mode-tools", "venv", "Scripts", "lizard.exe")
    else:
        base = os.environ.get("ProgramFiles")
        relative = Path("Cppcheck", "cppcheck.exe")
    if base and (found := shutil.which(str(Path(base) / relative))):
        return found, ""
    return None, "executable not found on PATH or in the environment-based default location"


def result(status, reason, **metrics):
    return {"status": status, "reason": reason, **metrics}


def run_command(command, repo, out, name, deadline, env=None, stdout_name=None, stderr_name=None):
    stdout = out / (stdout_name or f"{name}.stdout.log")
    stderr = out / (stderr_name or f"{name}.stderr.log")
    start = time.monotonic()
    info = {"command": command, "stdout": stdout.name, "stderr": stderr.name, "exit_code": None}
    with stdout.open("wb") as output, stderr.open("wb") as errors:
        try:
            remaining = deadline - start
            if remaining <= 0:
                raise subprocess.TimeoutExpired(command, 0)
            completed = subprocess.run(command, cwd=repo, env=env, stdout=output,
                                       stderr=errors, timeout=remaining, check=False)
            info["exit_code"] = completed.returncode
        except (OSError, subprocess.TimeoutExpired) as exc:
            info["execution_error"] = str(exc)
    info["elapsed_s"] = round(time.monotonic() - start, 3)
    return info


def tool_error(info):
    if "execution_error" in info:
        return info["execution_error"]
    if info["exit_code"]:
        return f"tool exited with code {info['exit_code']}"
    return None


def read_lizard(path, repo, sources, limit):
    files = {source.relative_to(repo).as_posix(): {"functions": 0, "at_or_above": []}
             for source in sources}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream, strict=True)
        if not {"file", "function", "start", "CCN"} <= set(rows.fieldnames or ()):
            raise ValueError("Lizard CSV is missing expected columns")
        for row in rows:
            file = (repo / row["file"]).resolve().relative_to(repo).as_posix()
            metrics = files[file]
            metrics["functions"] += 1
            ccn = int(row["CCN"])
            if ccn >= limit:
                metrics["at_or_above"].append({"function": row["function"], "line": int(row["start"]), "ccn": ccn})
    return files


def run_lizard(args, repo, out, sources, deadline):
    tool, missing = find_tool("lizard", args.lizard_bin, repo)
    if not tool:
        return result("SKIPPED", missing)
    if not sources:
        return result("SKIPPED", "--sources was not provided")
    info = run_command([tool, "--csv", "--verbose", "--no-gitignore", *map(str, sources)],
                       repo, out, "lizard", deadline, stdout_name="lizard.csv")
    if error := tool_error(info):
        return result("EXEC_ERROR", error, **info)
    try:
        files = read_lizard(out / info["stdout"], repo, sources, args.ccn_limit)
    except (OSError, ValueError, KeyError, TypeError, csv.Error) as exc:
        return result("EXEC_ERROR", f"Lizard CSV: {exc}", **info)
    functions = sum(item["functions"] for item in files.values())
    count = sum(len(item["at_or_above"]) for item in files.values())
    return result("FAIL" if count else "PASS", f"{functions} functions, {count} with CCN >= {args.ccn_limit}",
                  **info, files=files, functions=functions, threshold=args.ccn_limit, at_or_above=count)


def scoped_commands(database, sources, out):
    with database.open(encoding="utf-8-sig") as stream:
        entries = json.load(stream)
    if not isinstance(entries, list):
        raise ValueError("compilation database is not a JSON list")
    wanted = set(sources)
    found = set()
    scoped = []
    for entry in entries:
        directory = (database.parent / entry["directory"]).resolve()
        file = (directory / entry["file"]).resolve()
        if file in wanted:
            found.add(file)
            scoped.append({**entry, "directory": str(directory), "file": str(file)})
    if missing := wanted - found:
        raise ValueError("sources absent from compilation database: " + ", ".join(map(str, sorted(missing))))
    target = out / "cppcheck-compile-commands.json"
    target.write_text(json.dumps(scoped, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def read_cppcheck(path):
    root = ET.parse(path).getroot()
    if root.tag != "results" or root.get("version") != "2" or root.find("errors") is None:
        raise ValueError("expected a Cppcheck XML v2 report")
    counts = dict.fromkeys(SEVERITIES, 0)
    diagnostics = []
    parse_errors = {"syntaxError", "internalError", "preprocessorErrorDirective", "cppcheckError"}
    malformed = False
    for item in root.findall("errors/error"):
        severity = item.get("severity", "")
        counts[severity] = counts.get(severity, 0) + 1
        malformed |= item.get("id") in parse_errors
        diagnostics.append({**item.attrib, "locations": [loc.attrib for loc in item.findall("location")]})
    return counts, diagnostics, malformed


def cppcheck_scope_counts(diagnostics, repo, owned_roots):
    counts = {scope: dict.fromkeys(SEVERITIES, 0) for scope in ("owned", "external", "unscoped")}
    for diagnostic in diagnostics:
        file = next((loc["file"] for loc in diagnostic["locations"] if loc.get("file", "").strip()), None)
        if file is None:
            scope = "unscoped"
        else:
            scope = "external"
            if owned_roots:
                path = (repo / file).resolve()
                if any(path.is_relative_to(root) for root in owned_roots):
                    scope = "owned"
        severity = diagnostic.get("severity", "")
        counts[scope][severity] = counts[scope].get(severity, 0) + 1
    return counts


def run_cppcheck(args, repo, out, sources, deadline):
    tool, missing = find_tool("cppcheck", args.cppcheck_bin, repo)
    if not tool:
        return result("SKIPPED", missing)
    if not sources:
        return result("SKIPPED", "--sources was not provided")
    try:
        extra = [token for value in args.cppcheck_args for token in command_args(value)]
        inputs = ([f"--project={scoped_commands(args.compile_commands, sources, out)}"]
                  if args.compile_commands else list(map(str, sources)))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return result("EXEC_ERROR", f"Cppcheck input: {exc}")
    command = [tool, "--enable=warning,performance,portability", *extra, "--xml", "--xml-version=2", *inputs]
    info = run_command(command, repo, out, "cppcheck", deadline, stderr_name="cppcheck.xml")
    if error := tool_error(info):
        return result("EXEC_ERROR", error, **info)
    try:
        counts, diagnostics, malformed = read_cppcheck(out / info["stderr"])
        counts_by_scope = cppcheck_scope_counts(diagnostics, repo, args.owned_root)
    except (OSError, RuntimeError, ValueError, ET.ParseError) as exc:
        return result("EXEC_ERROR", f"Cppcheck XML: {exc}", **info)
    gate_scope = args.cppcheck_fail_scope
    reason = ", ".join(f"{name}={count}" for name, count in counts.items())
    if gate_scope == "owned":
        gated = sum(count for scope in ("owned", "unscoped")
                    for name, count in counts_by_scope[scope].items() if name != "information")
        reason += f" (gate=owned, gated={gated})"
    else:
        gated = sum(counts[name] for name in SEVERITIES if name != "information")
    if malformed:
        status = "EXEC_ERROR"
    elif gated:
        status = "FAIL"
    else:
        status = "PASS"
    return result(status, reason, **info, mode="project" if args.compile_commands else "sources",
                  counts=counts, diagnostics=diagnostics, counts_by_scope=counts_by_scope, gate_scope=gate_scope)


def run_delegated(name, command_text, repo, out, sources, deadline):
    if not command_text:
        return result("SKIPPED", f"--{name}-cmd was not provided")
    try:
        command = command_args(command_text)
        if not command or not command[0]:
            raise ValueError("empty command")
    except ValueError as exc:
        return result("EXEC_ERROR", f"invalid --{name}-cmd: {exc}")
    env = None
    evidence = None
    if name == "clang":
        evidence = out / "clang-evidence.json"
        if evidence.exists():
            return result("EXEC_ERROR", "clang-evidence.json already exists; use a fresh --out-dir")
        env = {**os.environ, "CPP_REVIEW_CLANG_REPORT": str(evidence)}
    info = run_command(command, repo, out, name, deadline, env=env)
    if "execution_error" in info:
        return result("EXEC_ERROR", info["execution_error"], **info)
    if name == "host":
        code = info["exit_code"]
        return result("PASS" if code == 0 else "FAIL", f"host command exit={code}, {info['elapsed_s']:.3f} s", **info)
    if error := tool_error(info):
        return result("EXEC_ERROR", error, **info)

    # The delegated runner supplies coverage evidence. Its exit code alone cannot pass.
    try:
        with evidence.open(encoding="utf-8-sig") as stream:
            report = json.load(stream)
        keys = ("planned", "invoked", "parse_failed", "skipped", "warnings")
        values = {key: report[key] for key in keys}
        if any(type(value) is not int or value < 0 for value in values.values()):
            raise ValueError("expected nonnegative integer counts")
        if (values["planned"] == 0 or values["planned"] != values["invoked"]
                or values["parse_failed"] or values["skipped"]
                or (sources and values["planned"] != len(sources))):
            raise ValueError(f"incomplete translation-unit evidence: {values}")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return result("EXEC_ERROR", f"clang evidence: {exc}", **info)
    return result("FAIL" if values["warnings"] else "PASS",
                  f"{values['invoked']}/{values['planned']} parsed, {values['warnings']} warnings",
                  **info, **values, evidence=evidence.name)


def parse_args():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Exit: 0 completed without findings or execution errors; 1 findings; 2 execution error. "
               "Read summary.json to distinguish PASS from SKIPPED. "
               "A configured clang runner must write planned/invoked/parse_failed/skipped/warnings "
               "as JSON at the path in CPP_REVIEW_CLANG_REPORT."
    )
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--sources", nargs="+", default=[], type=Path, help="source files relative to repo or absolute")
    parser.add_argument("--checks", default=",".join(CHECKS), help="comma-separated check names")
    parser.add_argument("--compile-commands", type=Path, help="compilation database for Cppcheck, relative to repo")
    parser.add_argument("--cppcheck-args", action="append", default=[], help="extra options as native command line or JSON argv")
    parser.add_argument("--owned-root", action="append", default=[],
                        help="owned source directory relative to repo or absolute (repeatable)")
    parser.add_argument("--cppcheck-fail-scope", choices=("all", "owned"), default="all",
                        help="gate on all diagnostics or only owned and unscoped diagnostics (default: all)")
    parser.add_argument("--host-cmd", help="host test command as native command line or JSON argv")
    parser.add_argument("--clang-cmd", help="clang runner command as native command line or JSON argv")
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--lizard-bin")
    parser.add_argument("--cppcheck-bin")
    parser.add_argument("--ccn-limit", type=int, default=10)
    args = parser.parse_args()
    args.repo = args.repo.resolve()
    args.out_dir = args.out_dir.resolve()
    args.checks = list(dict.fromkeys(name.strip() for name in args.checks.split(",")))
    if not args.repo.is_dir():
        parser.error("--repo must be an existing directory")
    if any(name not in CHECKS for name in args.checks):
        parser.error("--checks must use lizard, cppcheck, host or clang")
    if args.ccn_limit <= 0:
        parser.error("--ccn-limit must be positive")
    args.sources = list(dict.fromkeys((args.repo / source).resolve() for source in args.sources))
    if any(not source.is_relative_to(args.repo) or not source.is_file() for source in args.sources):
        parser.error("--sources must name existing files within --repo")
    owned_roots = []
    for value in args.owned_root:
        try:
            root = (args.repo / value).resolve() if value.strip() else None
            if root is None or not root.is_dir():
                parser.error(f"--owned-root must name an existing directory: {value!r}")
        except (OSError, RuntimeError, ValueError) as exc:
            parser.error(f"invalid --owned-root {value!r}: {exc}")
        owned_roots.append(root)
    if args.cppcheck_fail_scope == "owned" and not owned_roots:
        parser.error("--cppcheck-fail-scope owned requires at least one valid --owned-root")
    args.owned_root = owned_roots
    if args.compile_commands:
        args.compile_commands = (args.repo / args.compile_commands).resolve()
    return args


def main():
    args = parse_args()
    repo, out, sources = args.repo, args.out_dir, args.sources
    out.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    deadline = started + 120
    checks = {}
    halted = False
    for name in args.checks:
        if halted:
            checks[name] = result("SKIPPED", "stopped following an execution error")
        elif name == "lizard":
            checks[name] = run_lizard(args, repo, out, sources, deadline)
        elif name == "cppcheck":
            checks[name] = run_cppcheck(args, repo, out, sources, deadline)
        else:
            checks[name] = run_delegated(name, getattr(args, f"{name}_cmd"), repo, out, sources, deadline)
        halted |= checks[name]["status"] == "EXEC_ERROR"
    statuses = {row["status"] for row in checks.values()}
    overall = next(status for status in ("EXEC_ERROR", "FAIL", "SKIPPED", "PASS") if status in statuses)
    summary = {"version": 1, "repo": str(repo), "sources": [source.relative_to(repo).as_posix() for source in sources],
               "overall": overall, "elapsed_s": round(time.monotonic() - started, 3), "checks": checks}
    output = out / "summary.json"
    output.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Check     Status      Details")
    for name, row in checks.items():
        print(f"{name:<9} {row['status']:<11} {row['reason']}")
    print(f"Overall: {overall}")
    print(f"Summary: {output}")
    return 2 if "EXEC_ERROR" in statuses else int("FAIL" in statuses)


if __name__ == "__main__":
    raise SystemExit(main())
