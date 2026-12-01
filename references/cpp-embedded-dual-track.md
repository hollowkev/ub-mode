# C/C++ 双轨审查

仅在 C/C++ 审查中加载本参考。沿用 SKILL.md 的 TDD、边界检查及 Crapper → Dryer → Mutator 顺序。在相应环节调用项目提供的原工具，再按需接入下述工具。记录每个工具的统计口径和证据来源。嵌入式目标同时读取 [个人嵌入式规则](personal-embedded-rules.md)。

## 结果协议

每项记录模式、工具与版本、命令、项目修订、目标/配置、范围、状态及原始证据。区分本轮测量和历史基线。

| 状态 | 判定 |
| --- | --- |
| PASS | 检查已完成，约定范围与判据均满足。 |
| FAIL | 检查已完成，已发现行为断言、工程规则或指标门槛未满足。 |
| SKIPPED | 工具、运行时、输入或授权缺失，或该检查不适用。写明原因和未验证范围。 |
| EXEC_ERROR | 已尝试执行，但构建、解析、测试基础设施或报告采集异常，或执行超时。保留原始错误。 |

完整审查的必跑项为目标静态分析、主机行为测试和覆盖率。必跑项有 FAIL 时报告失败，有 EXEC_ERROR 时说明执行错误。有必跑项 SKIPPED 时要明确审查未完成。只有各必跑项均满足判据时才能给出完整模式 PASS。独立报告各检查状态，尤其是可选项和未定性的告警。

## 静态轨

1. 明确自有编译单元清单与实际构建目标。共享头文件随引用它的编译单元分析。保留 SDK 与依赖头文件供解析，将第三方诊断与自有代码诊断分开记录。只审查部分配置时记录未涵盖的目标和编译分支。
2. ESP-IDF 项目使用与当前 IDF 匹配的 Espressif Clang 和 `idf.py clang-check`，并启用 Clang Static Analyzer 检查项。用独立分析副本和构建目录，沿用目标板配置，核对编译数据库与生成配置。其他 C/C++ 项目使用 Clang-Tidy/CSA 和该项目的真实编译数据库。
3. 分析前准备生成头文件等必要输入。若项目有对应构建目标，先配置隔离副本及分析构建目录，再执行该目标。确认所需文件已生成，随后按自有编译单元清单运行分析。源码目录内的生成产物仅写入隔离副本。
4. 对每个计划编译单元核对报告。统计 `planned`、`invoked`、`parse_failed`、`skipped`、`warnings`，并列出解析错误和未调用文件。成功门槛为 `invoked == planned`、`parse_failed == 0`、`skipped == 0`，且报告可完整归属到各编译单元。缺少执行证据的文件计入 skipped，报告采集不完整按 EXEC_ERROR 处理。工具退出码为 0 时仍须执行这一步。
5. 保留每条告警的文件、行号、检查项和摘要。对照可比基线，标注原有、新增或基线未知。告警复核与解析成功是两个独立结论。

Cppcheck 是可选的第二静态分析器，使用可用的编译数据库。Cppcheck、Lizard、PMD CPD 仅通过标准 PATH 或本轮明确提供的可执行文件参数定位。未找到时标为 SKIPPED。工具存在但命令失败按 EXEC_ERROR 处理。

## 动态轨

- 行为测试使用仓库提供的主机测试入口。记录套件数、工具实际输出的用例统计和耗时。区分失败断言与编译、链接、超时等执行故障。
- 覆盖率使用项目已授权的独立主机构建入口。GCC 使用匹配版本的 gcov 或 gcovr，Clang 使用 llvm-profdata 和 llvm-cov。记录覆盖范围、行/分支口径和未覆盖模块。缺少覆盖插桩入口、运行数据或报告时标为 SKIPPED，并说明缺口。
- ASan、UBSan 分别验证主机编译器能否编译、链接并运行探针，然后各自执行已有主机套件。缺运行时按项标 SKIPPED。Mull 单独使用兼容的主机 Clang 构建与可执行测试入口，记录检出、存活、未覆盖和超时。缺依赖按项标 SKIPPED。
- 对板端 Heap Poisoning、Stack Canary、TWDT、IWDT 和 Core Dump 只读核查实际配置与现有台架日志。分别记录编译启用、运行观察和未验证项。按本轮用户授权确定实板验收边界。

## 原质量检查的工具适配

- Crapper 仍采用每函数 `CRAP < 10`。Lizard 单列圈复杂度，可与同一函数的实测覆盖率关联。圈复杂度达到 10 时直接判定该函数不满足门槛。缺失覆盖率的其余函数保留未测状态。记录工具版本与覆盖口径。
- Dryer 保留相似度 0.8 的原有门槛。PMD CPD 的最小令牌数和重复位置单列，由项目配置选择是否用于补充审查。
- Mutator 保留对未覆盖和存活变异的检查。将 Mull 的存活项关联到行为用例，并记录需要补测的语义。

## 跨平台薄 CLI 调用模板

从技能根目录调用，替换尖括号占位。`--sources` 选择本次分析的编译单元，`--owned-root` 标记自有源码和头文件目录，可重复传入。相对源码、根目录和编译数据库路径以 `--repo` 为基准。每次使用独立的 `--out-dir` 保存原始报告与 `summary.json`。

### ESP-IDF（编译数据库）

使用与目标板配置匹配的编译数据库和现有生成头文件。显式传入主机测试与覆盖率命令，以及目标 Clang 分析入口。Clang 入口按 `CPP_REVIEW_CLANG_REPORT` 提供编译单元与诊断计数。

```text
python scripts/cpp_review.py --repo "<project-root>" --sources "<source-1>" "<source-2>" --checks lizard,cppcheck,host,clang --compile-commands "<compile-db>" --owned-root main --cppcheck-fail-scope owned --host-cmd "<host-test-with-coverage-command>" --clang-cmd "<clang-analysis-runner>" --out-dir "<report-dir>"
```

### STM32 CMake / CubeIDE（已有编译数据库）

选用当前目标和配置导出的编译数据库。确认所选源文件都在数据库中，按实际工程布局填写自有目录。以下为有数据库时的通用模板。

```text
python scripts/cpp_review.py --repo "<project-root>" --sources "<source-1>" "<source-2>" --checks lizard,cppcheck --compile-commands "<compile-db>" --owned-root Core/Src --owned-root Core/Inc --cppcheck-fail-scope owned --out-dir "<report-dir>"
```

### STM32 Keil MDK（无编译数据库）

从启用的 Keil 目标读取头文件搜索路径和宏，按需重复 `--cppcheck-args`。以下以 ARM Compiler 5 为例，补 `-D__CC_ARM` 让 CMSIS 选中对应编译器分支。ARM Compiler 6 与 ARM-GCC 用实际工具链的预定义宏，分别核对 `__ARMCC_VERSION` 与 `__GNUC__` 及其值。按目标补齐其他头路径或宏。若路径含空格，可把每个完整的 `-I` 参数作为 JSON 参数数组中的一个元素传入 `--cppcheck-args`。

```text
python scripts/cpp_review.py --repo "<project-root>" --sources "<source-1>" "<source-2>" --checks lizard,cppcheck,host,clang --owned-root Core/Src --owned-root Core/Inc --cppcheck-fail-scope owned --cppcheck-args=-ICore/Inc "--cppcheck-args=-I<hal-include-dir>" "--cppcheck-args=-I<cmsis-core-include-dir>" "--cppcheck-args=-I<cmsis-device-include-dir>" --cppcheck-args=-DUSE_HAL_DRIVER "--cppcheck-args=-D<device-macro>" --cppcheck-args=-D__CC_ARM --out-dir "<report-dir>"
```

核对原始 XML、扫描文件和 `counts_by_scope`。即使诊断位于外部 CMSIS 头且 `gate_scope` 为 `owned`，Cppcheck 报告的预处理错误仍全局判为 `EXEC_ERROR`。前序工具无执行错误时，未配置命令的 `host` 和 `clang` 分别以缺少对应参数标记 `SKIPPED`。裸源扫描的覆盖范围以传入的宏、路径和源文件为准。
