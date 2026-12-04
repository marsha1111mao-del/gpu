# System Realm 持久交接拆解与 K/R 消融（2026-12-03）

状态：**PARTIAL / 新消融 BLOCKED**。按要求先核查既有原始时间戳，本次离线重算
C01/C03 **各1个已有 Q50/K1/R1 区组**，未新增硬件试次、不重跑五区组矩阵。
当前板端 Host/RMM 与持久交接栈不匹配，且本轮禁止部署/刷写；因此新的 B/E/D 对照
和 D 短资格 NOT_RUN。表内历史复用、功能资格与未测项明确区分。

## 单次交接拆解

来源分别为 `system-native-Q-C01-b1-r1-C01-Q50-formal`、
`system-native-Q-C03-b1-r1-C03-Q50-formal` 的 `native-result.json`。
原始状态均为 `PASS_NATIVE_RETAINED_TRIAL`，C01 5/200、C03 5/20，
FP32、2 Client、Q50/K1/R1、594 MHz；热批分别 35.502955/112.640964 s。
200/514 个 timer 到期窗口用于停止阶段分布，201/515 个相邻窗口用于跨端恢复分布；
最后由 DONE 触发的两次停止不混入 timer 样本。P95 使用最近秩，P50 为中位数。

| 阶段/观测 | C01 中位数 / P95 ms | C03 中位数 / P95 ms | 计时边界 |
| --- | ---: | ---: | --- |
| (a) System timer→Host收到→下发暂停的独立延迟 | **不可单独识别** | **不可单独识别** | System Guest CLOCK_MONOTONIC 与 Host 无共同校准；STOP 下发也没有独立发送时间戳 |
| System 自身 timer 超过请求 Q 的尾差 | 1.186 / 1.311 | 1.210 / 18.757 | System 自己的单调时钟，相对时长可用，不冒充 (a) |
| Host观察EXPIRE→收到Guest SUSPENDED | 28.168 / 45.529 | 67.161 / 132.587 | Host CLOCK_MONOTONIC，包含控制转发/Guest暂停/返回通知 |
| (b) Guest suspend_request→stopped | 12.043 / 13.647 | 45.190 / 115.645 | 同一RMM物理计数时间域 |
| 其中 gate 等待 | 11.531 / 13.143 | 44.417 / 111.653 | Guest保存流程内的子项，不与父区间重复相加 |
| 其中 queue 保存 | 0.275 / 0.323 | 3.414 / 6.871 | 等待队列保存边界 |
| 其中 FW 停止 | 0.106 / 0.114 | 0.113 / 0.133 | Guest FW 边界 |
| 其中 MMU 停止 | 0.094 / 0.095 | 0.095 / 0.096 | Guest MMU 边界 |
| (c) Host PARK API完整调用 | 1.389 / 1.469 | 1.692 / 1.812 | Host start_ns→end_ns，包含VMM/KVM/RMM，不能进一步任意分摊 |
| Host收到SAVED→PARK完成 | 1.401 / 1.482 | 1.709 / 1.830 | 包含紧邻控制器开销，不与上一行相加 |
| (d) Host RESUME API完整调用 | 18.021 / 20.962 | 17.661 / 21.510 | Host单调时钟，不是纯RMM耗时 |
| Guest granted→ready | 0.341 / 0.733 | 0.651 / 0.800 | 原生Guest恢复，RMM时间域 |
| 旧端PARK完成→新端RUNNING被Host观察 | 90.210 / 93.688 | 89.730 / 130.908 | 包含System/Host转发、RESUME和Guest ready通知，不是GPU busy |
| RMM旧端stopped→下一端ready | 68.466 / 70.260 | 64.389 / 83.262 | 同一RMM时钟，设备可用空窗 |
| RMM旧端stopped→下一端首CSG ACK | 73.063 / 82.683 | 65.937 / 87.324 | FW ACK不是第一条shader指令 |
| (e) 实际持有超过Q | 61.875 / 62.890 | 103.678 / 186.813 | ready→stopped减50ms |

可进一步观察到 ready→suspend_request 的中位数/P95：C01 **99.776/100.264 ms**，
C03 **100.761/140.832 ms**。这包含System计时起点相对Guest ready的延后与转发路径；
逐窗口可以核对“ready→request + request→stopped = ready→stopped”，
但不能把各行中位数或 P95 相加当作该恒等式。C03 的主要拖尾观测位于提交门控/等待
与队列保存，不是MMU/FW停止的百微秒子项；目前不能证明是某个shader不可抢占，
也不能把全部延后归为System主动暂停策略。原始 `physical_gpu_busy_ns` 为 null，保持原样。

## K/R 对照：已测和缺失

| 配置 | 本轮新测 | 可复用的实体证据 | 能支持的结论 |
| --- | --- | --- | --- |
| B，K1/R1 | NOT_RUN | 上述C01/C03各1个历史全次数Q50区组 | 可做单次交接阶段分布，不代表本轮复测 |
| E，K1/R8 | NOT_RUN | `system-native-final-r8-20261127`，MobileNetV2 5/2功能资格，另20次空闲交接 | 证明周期reset机制命中与状态保存；不能冒充C01/C03全次数性能 |
| D，K8/R1 | NOT_RUN，短资格也未运行 | 仅既有逻辑/参数路径验证 | 无实体全次数数据，不能计算关闭完整检查带来的因果收益 |

已有同栈R1/R8资格（各20次空闲交接）的权威计数：

| 资格 | handoffs / minimum_checks / full_checks / resets | check_ns累计 / 每交接us | reset_ns累计 / 每次reset us |
| --- | --- | ---: | ---: |
| R1 | 20 / 40 / 20 / 20 | 310627 / 15.531 | 83417 / 4.171 |
| R8 | 20 / 22 / 20 / 2 | 245875 / 12.294 | 8750 / 4.375 |

`check_ns` 是现有RMM计数口径，不能未经D组隔离就称为“纯完整检查成本”。
同样，`reset_ns` 只覆盖被计时的RMM reset段，不包括Guest保存、VMM/API、MMIO/IRQ
重绑定、固件/地址空间恢复和控制台转发。以上功能资格没有同次数性能热批对照，
不据此给出R8端到端提速百分比。

在所复用的C01区组，202次reset累计 **0.871788 ms**，约热批 **0.002456%**；
C03 516次累计 **2.231541 ms**，约热批 **0.001981%**。每次RMM计数段均值
约4.316/4.325 us；各交接check计数均值约16.048/16.074 us。
这支持“该RMM计数段本身不能解释73–87ms空窗”，**不等于GPU完整复位/恢复只有4us**。
完整检查与硬复位在端到端空窗的因果占比，以及E/D对全次数热批的影响仍未识别。

## 命令、退出码与原始来源

- 本轮离线命令：`python3 build/gpu-supplement-20261202/analyze-system-history.py`，**rc=0**。
- 新分析JSON与逐项样本数：`build/gpu-supplement-20261202/stage3-historical-breakdown.json`；日志 `stage3-historical-analysis.log`。
- 历史原始结果：`build/lab-runs/system-native-Q-C01-b1-r1-C01-Q50-formal/native-result.json`、`build/lab-runs/system-native-Q-C03-b1-r1-C03-Q50-formal/native-result.json`；包含Host API start/end、每个epoch的handoff、Guest保存/恢复与原始计数。
- 历史资格：`build/lab-runs/system-native-final-r1-20261127/`、`system-native-final-r8-20261127/`，原外层rc=0、保存恢复/不同输入/全输出验证通过。完整源码/载荷匹配边界见 [实现报告](GPU_SYSTEM_REALM_PERSISTENT_HANDOFF_IMPLEMENTATION_20261127.md)。
- 五区组Q解释仅引用：`build/gpu-dual-expanded-20261127/system-Q-final-interpretation-v1/analysis.md`。本次只选各模型b1做新离线分布，没有重跑5轮，也不把b1数值冒充5轮中位数。
- 阶段资源预检：`lab-resources.py --check --output build/gpu-supplement-20261202/stage3-preflight.json`，rc=0；无在途负载、余量≥4GiB。
- 只读栈预检：`resolve-test-artifacts.py --stack system-realm --workload C03 --check-board`，**rc=1**，证据 `stage3-system-artifact-preflight.json`；所需Host511192d5…与实际f79105ad…及固件/节点不匹配。

本阶段没有硬件trial run-id，避免以不兼容栈获取虚假失败或修改启动区。
结束检查写 `stage3-postflight.json`；本阶段未启动VM、没有创建挂载，保持冻结1170默认状态。
报告已落盘后才推进下一独立阶段。未完成的E/D资格/全次数消融与(a)独立转发时延保留为缺项。
