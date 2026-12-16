# Lean 在电路生成和验证里能做什么？

**四套综合通过率最高为 67.34%。** 统一候选顶层模块名后，ChipMATE-V-9B 的首个 Verilog 答案通过率为 64.65%。加入 Goedel-Prover-V3 生成的 Lean 参考模型、候选筛选与修复后，净增 2.69 个百分点。这个实验用 Lean 计算预期输出，没有执行定理证明。

四套共 297 题，每题等权。只在确定提交后用 benchmark 评分，缺交、超时都算失败。下表报告功能仿真通过率。

## 1. 先让 Goedel 直接写 Lean 电路

Goedel-Prover-V3 BF16 读题面和端口，生成 Lean 电路，编译器再导出 Verilog。每题独立采样五次。**pass@1** 只看第一次，**pass@5** 看五次里是否至少有一次通过。

| 编译器与提示设置 | pass@1 | pass@5 |
|---|---:|---:|
| [CKTLean](experiments/lean_rtl/results/bf16_all/samples.csv)，4,096 token | 20.20% | 32.32% |
| [Sparkle](experiments/lean_rtl/results/sparkle/README.md)，4,096 token | 17.17% | 28.28% |
| [Sparkle 加四个教程示例](experiments/lean_rtl/results/sparkle_tutorial_8192/README.md)，8,192 token | 22.22% | 35.02% |

切换到 Sparkle 后分数先降，加入教程并提高上限后回升。后两个改动一起做，无法拆分各自贡献。

## 2. 加入反馈，让 Agent 自己选一份提交

各版都用 Goedel 和 Sparkle。每题只交一份设计，修复时看不到 benchmark 判定。表内次数是每题模型调用上限。

| 版本 | 做了什么 | 综合通过率 |
|---|---|---:|
| [编译反馈](experiments/lean_rtl/results/agent_a/README.md) · 5 次 | 修类型、位宽和接口，首次成功导出即停 | 28.28% |
| [规格自检](experiments/lean_rtl/results/agent_review/README.md) · 10 次 | 对照题面推演时序，有具体反例才修改 | 30.30% |
| [数学规格](experiments/lean_rtl/results/property_all/README.md) · 10 次 | 把题面改写为状态和输出关系，独立生成断言，用反例修复 | 32.66% |
| [扩展修复](experiments/lean_rtl/results/property_budget/README.md) · 20 次 | 给构建失败和断言失败的题更多重试机会 | 35.69% |
| [架构规划与联合复核](experiments/lean_rtl/AGENT_STUDY.md) · 20 次 | 先规划寄存器和状态转移，再一起检查 Lean 与导出的 RTL，修复未获确认就回退 | **37.71%** |

最新版比仅用编译反馈高 **9.43 个百分点**。各版同时改变了流程和调用预算。单看 VerilogEval，联合复核前为 53.21%，复核后为 52.56%，说明复核也会改坏正确设计。

## 3. 改让 Lean 做参考端

两组共用首轮 Verilog 和随机输入。每轮三对候选，每对比较 1,000 组输入。完全一致就停，否则把差异反馈给双方。最多三轮，优先选一致率最高的设计。

**本次使用 ChipMATE 的提示模板和选择规则。** 第 3 至 7 节实验时还没有获得微调权重，Verilog 和 Python 都由 Qwen3.5-9B 生成，Lean 由 Goedel-Prover-V3 BF16 生成。这里的 Lean 程序逐拍计算预期输出，不再转成 Verilog。

| 最终提交 | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP | 综合 |
|---|---:|---:|---:|---:|---:|
| Goedel 写 Lean 电路，Sparkle 导出 | 52.56% | 27.27% | 13.33% | 21.79% | 37.71% |
| 首个 Verilog 候选 | 57.69% | 33.33% | 23.33% | 10.26% | 39.06% |
| Verilog + Python 参考端 | 65.38% | **45.45%** | **33.33%** | 26.92% | 49.83% |
| Verilog + Lean 参考端 | **67.95%** | 42.42% | 30.00% | **30.77%** | **51.52%** |

Lean 组比首个候选高 **12.46 个百分点**。相对 Python，新增通过 15 题、失去 10 题，净增 5 题（**1.68 个百分点**，按未舍入数据计算）。两套上升、两套下降。参考端语言和模型同时换了，每题只跑一条轨迹，尚无足够证据说明 Lean 稳定占优（配对检验 p = 0.42）。

## 4. 最值得优化的地方

- **先提高测试覆盖。** Lean 和 Verilog 在 1,000 组输入上完全一致的 165 题中，仍有 27 题没通过 benchmark。优先补复位切换、位宽边界和跨周期延迟检查，保留修复前的版本。
- **按任务处理输出问题。** Sparkle 教程版 1,485 次生成中有 736 次表达式或编译失败，仅 8 次触及上限，适合先约束类型和位宽。直接写 Verilog 时，首个候选缺交的 88 题里有 85 题触及 4,096 token 上限，值得测试缩短解释或提高上限。
- **下一轮固定参考模型。** 让同一个模型分别写 Python 和 Lean，固定候选和预算，用多组随机种子复测。

[逐题结果](experiments/lean_rtl/results/agent_study/tasks.csv) · [失败统计](experiments/lean_rtl/results/agent_study/diagnostics.json) · [评分与复现](experiments/lean_rtl/AGENT_STUDY.md)

## 5. 加入定理证明和反例反馈的小实验

从 VerilogEval V2 抽取 24 道组合逻辑题。在 ChipMATE 测试台上，上一版 Verilog + Lean 通过率为 **91.67%**。换成定宽 `BitVec` 参考函数后为 **79.17%**，再加 Lean 证明和反例反馈仍为 **79.17%**。两组通过的题目完全相同，加入证明后模型调用量增加了 28.75%。这组结果单列，不并入四套综合成绩。

Lean 可以证明两份函数在所有输入上等价，但生成的数学规格本身也会错。提交后对照参考电路，17 个反例输入中有 8 个的规格预测错误。另有一题确实找出了随机测试漏掉的电路错误，修复失败后却回退到了原设计。建议先保留上一版，优先改进规格交叉检查和回退时的候选选择。[实验细节与逐题记录](experiments/lean_rtl/results/proof_pilot/README.md)

## 6. 在另外三套 benchmark 上测试证明和反例反馈

共 141 题，每题按最终提交计分。定宽参考函数的两组使用相同的初始候选、随机输入和复位设置。109 道时序题只证明预热后两拍的 Lean 输出是否一致，Verilog 仍靠仿真检查。

| 评测集 | 旧版 Lean Agent | 定宽参考函数 + 随机测试 | 再加证明与反例反馈 |
|---|---:|---:|---:|
| RTLLM V2 | 42.42% | 42.42% | **45.45%** |
| ChipBench-SC | **30.00%** | 26.67% | 26.67% |
| CVDP | **30.77%** | 21.79% | 23.08% |
| 三套综合 | **33.33%** | 27.66% | 29.08% |

加入证明后，模型调用量增加 11.53%，净多通过 2 题。新增通过的 3 题里，1 题收到具体反例，1 题收到等价证明成功的反馈，另 1 题只收到两拍检查范围说明和仿真报错。仅凭这一轮还不能确认收益稳定。建议保留旧版，优先解决 RTL 编译失败和缺交，再测试能否给旧版增加独立检查。[流程与逐题记录](experiments/lean_rtl/results/proof_more/README.md)

## 7. 直接给旧版 Lean Agent 加定理证明

**四套综合通过率仍为 51.52%。** 保留旧版 Verilog、Lean 行为模型和随机检查。Goedel 另读题面写数学规格，Lean 比较两份函数。只有仿真复现分歧、Qwen 独立确认预期输出后，才尝试换掉原设计。

| 评测集 | 旧版 Lean Agent | 旧版加证明和反例反馈 |
|---|---:|---:|
| VerilogEval V2 | 67.95% | 67.95% |
| RTLLM V2 | 42.42% | 42.42% |
| ChipBench-SC | 30.00% | 30.00% |
| CVDP | 30.77% | 30.77% |
| 四套综合 | 51.52% | 51.52% |

新增 577 次模型调用（+15.90%），换了 3 份提交。双沿触发器从失败变为通过，计时器从通过变为失败，JK 触发器仍通过。三次改动都来自两份 Lean 函数一致、Verilog 却给出不同输出的情况。两份 Lean 函数之间的 74 个反例没有带来新通过。

计时器在第一次加载前输出未知值，两份 Lean 函数却都默认初值为零。修复时强制清零反而丢分。建议先检查规格是否规定初值，缺少规定时等复位或加载后再判错。证明只覆盖指定输入范围，时序题只检查预热后两拍。[流程与逐题结果](experiments/lean_rtl/results/legacy_proof/README.md)

## 8. 换成 ChipMATE-V-9B 写 Verilog

Goedel-Prover-V3 继续写 Lean 行为模型。每轮 3 对候选，用 1,000 组输入交叉检查，最多 3 轮。先锁定提交，再用四套 benchmark 评分。

| 评测集 | Qwen + Lean | V-9B 首个答案 | V-9B + Lean |
|---|---:|---:|---:|
| VerilogEval V2 | 67.95% | 87.18% | 85.90% |
| RTLLM V2 | 42.42% | 66.67% | 66.67% |
| ChipBench-SC | 30.00% | 46.67% | 53.33% |
| CVDP | 30.77% | 25.64% | 35.90% |
| 四套综合 | 51.52% | 64.65% | 67.34% |

**模块名会影响结果。** 原检查器连候选自己声明的 `RefModule` 也会拒绝，导致 186 道题缺交，综合仅 16.84%。上表对 V-9B 的首个答案和最终答案都统一了顶层模块名。首轮回答完全相同，后续按新的反馈修复。旧版 Qwen 的候选不受这一改动影响。旧版关闭了思考模式，V-9B 使用其默认模板。

**交叉检查的净收益为 +2.69 个百分点。** 相对 V-9B 首个答案，新增通过 18 道、失去 10 道。其中 CVDP 净增 8 题，ChipBench-SC 净增 2 题，VerilogEval 净减 2 题，RTLLM 持平。这里还包含多候选筛选和修复，无法单独归因于 Lean。

**逐信号一致不能证明功能正确。** 189 道内部完全一致的题中，17 道没通过 benchmark，其中 13 道是输出不符，另 4 道是编译或测试台问题。固定已生成的候选和历史反馈，改为同一拍所有输出都一致才计分，11 道题换了答案。复测后这 11 道题两种选法都没通过。建议下一步直接对候选 RTL 的状态转移验证关键规格，区分初值未知和真实错误。

[实验细节](experiments/lean_rtl/results/chipmate_v_compat/README.md) · [逐题记录](experiments/lean_rtl/results/chipmate_v_compat/tasks.csv) · [原检查器结果](experiments/lean_rtl/results/chipmate_v_lean/README.md)
