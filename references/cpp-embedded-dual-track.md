# C/C++ 双轨审查

本参考是嵌入式 C/C++ 领域叠加层。先应用 [C/C++ 审查核心](cpp-review-core.md) 的范围、诊断归属、静态证据、主机测试和生产门禁，再加载 [个人嵌入式规则](personal-embedded-rules.md)。按实际板型和构建目标增加工具链配置、板端防线与验收证据。

## 目标工具链与静态分析

- ESP-IDF 使用与当前 IDF 匹配的 Espressif Clang 和 `idf.py clang-check`，并启用 Clang Static Analyzer。沿用目标板配置，在已授权的独立分析副本与构建目录中准备生成头文件和编译数据库。以核心规范核对逐编译单元证据。
- 其他目标使用匹配实际交叉编译目标的 Clang-Tidy/CSA 和真实编译数据库。Cppcheck 可作补充，优先使用已有数据库。无数据库时，记录从工程配置取得的宏与头路径，再按本页裸源模板分析。

## 板端防线与实板验收

- 对板端 Heap Poisoning、Stack Canary、TWDT、IWDT 和 Core Dump 只读核查实际配置与现有台架日志。分别记录编译启用、运行观察和未验证项。按本轮用户授权确定实板验收边界。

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
