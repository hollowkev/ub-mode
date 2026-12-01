---
name: ub-mode
description: >
  Follow the reduced principles when writing or changing code. Every change
  follows First Make it Work, then Then Make it Right, then Follow Practice.
  Use when the user runs /ub-mode or asks for the reduced principles.
---

# ub-mode

Every time you are asked to make a change follow:
* First Make it Work.
* Then Make it Right.
* Follow Practice

# First Make it Work

## Laziness Protocol

* One decision lives in one place.
* Ship the smallest edit that solves the problem.

## Foundational Thinking

* Get the data shape right before you write the logic.
* Do first whatever helps every later phase.
* If a concurrent writer would matter, do not share state.

## TDD

* Write the failing test before you change the code.
* See it fail for the reason you expect.
* Make the smallest change that makes it pass.
* If an honest test is impractical, do not write a bad one.
* For C/C++ review, use the host test and coverage rules in the [C/C++ review core](references/cpp-review-core.md).

## Redesign From First Principles

* Do not bolt a new requirement onto the old design.
* Ask what you would have built if it had been there from the start, think that through, and deliver it in pieces.

## Attack the Premise

* When two fixes that share one premise fail the same gate, write that premise in one sentence and count which actors hold the imbalance.
* Remove the assignment.
* Do not start another fix until you have done that.

## Subtract Before You Add

* Take complexity out before you add anything.

## Outcome-Oriented Execution

* Aim at the end state you can check.
* A break in the middle is allowed when you planned it and can undo it.

## Build the Lever

* If the work is not obvious at a glance, build the tool that does it.
* Do one unit by hand, then make the tool match that unit.

## Architecture

### Model the Domain

* Put the domain in a structure that makes the illegal states impossible.
* Maintain a glossary of domain terms.
* If the code is already clear and local, leave it.

### Boundary Discipline

* Check the data where it enters.
* Inside, trust it.
* Keep the business logic in a pure function.
* For C/C++ review, use the scope and static analysis rules in the [C/C++ review core](references/cpp-review-core.md).

### Type System Discipline

* Make the illegal value impossible to write.
* Parse outside data once, where it comes in.
* Do not silence the compiler.

### Make Operations Idempotent

* Running it twice, or running it after a crash halfway through, ends in the same state.

### Separate Before Serializing Shared State

* If they do not need the same mutable thing, give each its own.
* If they do, allow one writer, and enforce that in the structure.

# Then Make it Right

## Fix Root Causes

* Reproduce it.
* Fix the cause.
* A guard that only hides the crash is not a fix.

## Sequence work into verifiable units

* Finish one small unit and check it.
* Then start the next.

## Test Behavior, Not Implementation

* The test calls the code the way its user does and checks the result that user would see.
* If the test would still pass when every function returned nothing, throw it out.

## Crapper

* Use the crapper tool
* Reduce each function under  CRAP 10 by splitting it, by testing it, or both.
* Consider whether case statements are worth reducing.

## Dryer

* Use the dryer tool to eliminate duplication that rank 0.8 or above.

## Mutator

* Use the mutator tool
* Cover the uncovered.
* Kill the survivors.
* Delete dead code.

For C/C++ review, use the tool adapters and evidence rules in the [C/C++ review core](references/cpp-review-core.md) alongside the Crapper, Dryer, and Mutator requirements above.

## C/C++ review routing

* Start with the [C/C++ review core](references/cpp-review-core.md) for each selected build target. Prefer the domain explicitly selected for that target. Otherwise infer the domain from its compiler target and build configuration. The host OS, directory names, or a compilation database alone provide insufficient evidence.
* For a Linux target, add only the [Linux C/C++ profile](references/cpp-linux-profile.md). For an embedded target, add the [embedded C/C++ overlay](references/cpp-embedded-dual-track.md) and [personal embedded review rules](references/personal-embedded-rules.md).
* Route mixed repositories per build target. If the available evidence is insufficient, keep the core checks, record the domain as unconfirmed, and leave domain-specific production gates pending.

## C/C++ tool inventory and CLI

Use the tools at the applicable stages of the [C/C++ review core](references/cpp-review-core.md) and the selected domain profile.

| Stage | Tools | Evidence |
| --- | --- | --- |
| Target static analysis | Clang-Tidy + Clang Static Analyzer | Use the target compilation database and verify translation-unit coverage. |
| Supplementary static analysis | Cppcheck | Use the compilation database when available, or scan selected source files. |
| Complexity and CRAP | Lizard | Record cyclomatic complexity per function and use measured coverage for CRAP. |
| Host test coverage | gcov / gcovr / llvm-cov | Collect coverage from the matching instrumented GCC or Clang host build. |
| Duplicate code | PMD CPD | Report matching token sequences alongside the Dryer check. |
| Host runtime diagnostics | ASan / UBSan | Run host suites with supported sanitizer runtimes and report each independently. |
| Mutation testing | Mull | Run compatible Clang-built host suites and record survivors and untested mutations. |

Run [the review CLI](scripts/cpp_review.py) from this skill directory with project inputs.

~~~text
python scripts/cpp_review.py --repo "<repo>" --sources "<source-1>" "<source-2>" --checks lizard,cppcheck,host,clang --out-dir "<report-dir>"
~~~

* Use `--repo` for the project root, `--sources` for the source-file allowlist and `--checks` for the comma-separated check list. Use `--out-dir` for raw reports and `summary.json`.
* Use `--compile-commands` to supply the optional Cppcheck compilation database. The CLI scopes it to `--sources`. With the option omitted, Cppcheck scans the selected files directly. Use `--lizard-bin` and `--cppcheck-bin` to select explicit executables.
* Repeat `--owned-root` to identify project-owned directories, such as `--owned-root main` or `--owned-root Core/Src --owned-root Core/Inc`. Relative roots resolve from `--repo`. `--cppcheck-fail-scope all|owned` defaults to `all`. Select `owned` with at least one valid root to let only non-`information` diagnostics in owned files or without a file location trigger `FAIL`. The report retains all diagnostics and includes `counts_by_scope` and `gate_scope`.
* Use `--host-cmd` for the project's host test and coverage command and `--clang-cmd` for its target static-analysis command. The Clang runner writes `planned`, `invoked`, `parse_failed`, `skipped` and `warnings` to the JSON path supplied in `CPP_REVIEW_CLANG_REPORT`. The CLI checks that evidence before reporting a Clang result.
* Read the per-check `PASS / FAIL / SKIPPED / EXEC_ERROR` results in the terminal and `summary.json`. A missing tool or delegated command is `SKIPPED`, and other configured checks still run. A required check that was skipped leaves the full review incomplete.
* Use `--profile {linux,embedded,auto}` to enable the production gate for the selected target. `auto` uses the selected compilation commands to infer the domain and records `unconfirmed` when the target evidence is insufficient or mixed.
* Repeat `--check-cmd NAME=<JSON argv>` in profile mode to configure external checkers. Repeat `--require-check NAME` to make a check required for the target. Set a per-check budget with `--check-timeout SECONDS` (default 120 seconds).
* External runners write a JSON object with `status`, `reason`, and `artifacts` to the path in `CPP_REVIEW_CHECK_REPORT`. `PASS` and `FAIL` require a list of nonempty report files named relative to `--out-dir`. Runners exit `0`, or `1` for `FAIL`.
* With `--profile`, read the production gate result and evidence paths in `profile-summary.json`. A required `SKIPPED` marks the review incomplete and returns a nonzero exit code. `summary.json` retains its `version: 1` schema. Without `--profile`, the `v0.2.2` invocation behavior applies.

## Refactoring

* Pin what the code does.
* Change the structure.
* Prove the behavior did not change.

# Practice

## Keep a Log

* Keep a log of every action you take and the reason you took it.
* Report that log upon completion.
* For C/C++ review, include the per-check result and coverage limits from the [C/C++ review core](references/cpp-review-core.md).

## Guard the Context Window

* Keep the main thread small.
* Send the bulk elsewhere, and keep the summary.

## Worktree Cleanup

* Find what is safe to remove, confirm nothing still in use needs it, then reclaim the disk.
* Uncommitted work waits for a decision.

## Commit and Push

* Commit often, in small ordered commits.
* Each commit says why, what changed, and how you proved it.
* Push to the main line at the end.
