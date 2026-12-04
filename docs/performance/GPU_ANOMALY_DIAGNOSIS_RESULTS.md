# GPU 异常分数诊断（2026-12-03）

状态：**PARTIAL / BLOCKED**。已完成一轮冻结 1170 双 Client C03 诊断、Worker3
单端门槛及一轮共享 terrain 固定帧数执行；Native/Venus/virgl 新测因其入口必须改写
启动配置/切换 nVHE，与本轮“禁止 Host/启动区/固件改动”冲突而 NOT_RUN。
未把旧数据冒充新样本，未声称已经精确分摊全部约 41 秒差值。

## C03 对照与可识别范围

| 方案/证据 | 双端热批 s | 轮次与条件 | 结论 |
| --- | ---: | --- | --- |
| 冻结 1170，历史 | 54.406959 | 历史 5 区组中位数，FP32/单线程、5/20、768 MiB/端、594 MHz | 原现象 |
| 冻结 1170，本轮 RPC 诊断 | **54.167067** | **1 轮**同工作量，开启已有 RPC 统计；C0/C1 均值 2707.725/2702.621 ms，P95 2756.077/2738.473 ms | 复现慢点，40 输出全元素/top1 校验 PASS，VM `[0,0,0]`，内核健康 PASS |
| Host Native，历史 | 19.210031 | 历史 5 区组中位数，nVHE | 本轮新测 NOT_RUN，禁止改启动区 |
| Venus，历史 | 32.920 | 历史 5 区组中位数，独立 nVHE/udmabuf Host | 本轮新测 NOT_RUN，栈不匹配 |
| 普通 VM KVM，同零填充语义，已留档 | 13.434740 | 2026-12-02 正式 1 轮，清零=1、统计关闭，5/20、768 MiB/端 | 仅作系统对照；本轮不部署该候选 Host |

历史输入为 `build/gpu-dual-expanded-20261127/C03-five-matched-blocks/summary.json`，
普通 VM 来源见 [安全机制消融结果](GPU_1170_SECURITY_ABLATION_RESULTS.md)。约 40.972 秒
差值同时包含原生 Panthor、页表/对象复用、内存属性和清零实现差异，不能归为一种安全检查。

| 根因候选 | 可用量化证据 | 时间窗口与限制 |
| --- | --- | --- |
| BO 页追加/属性转换/释放 | 旧独立细粒度 C03：两端 `BO_APPEND` 累计 31.948348 s，`BO_UNCACHED` 10.030477 s，`BO_RELEASE` 13.119236 s | **加载、预热、热批与清理的全 armed 窗口**，双端累计可重叠，禁止相加或从 54s 中扣除 |
| MAP_STEP | 同一旧窗口两端各 32672 次，累计 6.915570 s | 同样不是正式热批独占成本，不能给出精确热批占比 |
| Client 清零与准备 | 冻结源码 `realm_gpu_bo_alloc_cached` 明确对 NC Stage-2 内核别名逐页 `clear_highpage`/`cond_resched`；普通 VM 改为持久 WC 整块清零 | 本轮没有可隔离的清零/读写时间戳，**未测得该项的独立秒数** |
| Proxy/RPC 串行路径 | 本轮整个模型会话两端 RPC 总耗时 2.345618/2.024463 s；RMM_TASK 0.055441/0.134708 s；VM_SYNC 1.044591/0.638950 s | 包含加载/清理，嵌套项已在总和内；没有证据将约 41s 全归为 RPC 排队 |
| live 提交与回退 | 本轮每端 accepted=128、misses=132；READY 每端 calls=833、`EAGAIN`=706；FINISH 重试 2254/2183 | 计数覆盖整个会话；不能按次数乘平均延迟推导正式关键路径 |
| 已有 RMM 热批有界证据 | TASK_STAGE_BATCH 20.817–26.296 ms；READY 43.455–198.946 ms；FINISH 34.316–279.992 ms；DISPATCH_LIVE 10.938–14.305 ms | 旧 compact-v4 C03、双端保守界限，非本轮新增插桩、非可移除安全时间；嵌套项不能重复计数 |
| GPU 硬件 busy/空转 | **不可识别**；本轮确认 GPU 选频 600 MHz、实际 594 MHz，热批三个 VMM CPU 各约 54.1 s | VMM/vCPU CPU 时间、CSG ACK、完成等待、GPU 频率均不等于硬件 busy；未伪造 busy 百分比 |

旧细粒度来源：`build/gpu-dual-expanded-20261127/security-timing/compact-v4/execution-20261201/`
的 `C03-scoped.json`、`phase-hot.csv`、`report.md`；其原 run-id 为
`gpu-sec-compact-v4-remaining-20261201-r1-C03-trace-formal`。本轮计数提取保存在
`build/gpu-supplement-20261202/stage1-c03diag-counters.json`。现有
`scripts/run/gpu_request_trace.py` 提供请求到达/派发/完成，不提供 BO 清零或硬件 busy 的独立观测；
继续要求冻结栈不变时，不能据此补造细分阶段。

当前证据将内存页生命周期/NC 清零列为优先排查项，并排除“仅凭提交 RPC 累计即可解释
全部差距”的推断；**精确的约 41 秒分解仍未达成**。

## terrain 等工作量诊断

Worker3 单 Client 720p 门槛：**1205 分**，完整 33 场景、Mali-G610/Panfrost，
运行与恢复 rc=0，576 MiB Client，冻结 Client/Proxy Image 未修改。

随后仅执行 terrain，双 Client 1080p，各 **544 帧**，1 轮；没有运行 refract、VBO、
Rodinia、OCR、Native 或 System 图形长链。

| 证据 | C0 | C1 | 范围 |
| --- | ---: | ---: | --- |
| 本轮共享实际帧数 | 544 | 544 | 冻结 Worker3 的场景计数与逐帧完成计数一致 |
| 共享场景实际 FPS | 20.286687 | 16.353647 | `N / 原始场景经过时间`，不使用舍入后的 score/FPS |
| 完整帧间隔均值 / P50 / P95 ms | 49.186 / 43.914 / 84.790 | 61.103 / 47.590 / 116.035 | 后续 543 个完成时间差，包含帧间准备/暂停 |
| 共享本地 release→首帧 ms | 2661.566 | 2375.199 | 单列 scene setup/首帧，不混入后续帧间隔 |
| 本轮 virgl 同帧数 | NOT_RUN | NOT_RUN | 当前 protected Host；既有入口需写 SD extlinux 切至 nVHE，被全局约束禁止 |
| 历史按时长 G01 terrain | 共享双端平均 16.318 FPS | virgl 双端平均 16.581 FPS | 原 Worker2 五区组；**不能同 Worker3 新结果混算为匹配对照** |

原固定帧数运行外层 **rc=1**，但 GPU 工作完成、两端 workload marker 与命令退出均为 0、
VM `[0,0,0]`。冻结解析器对 CRLF 原始串口的 `^GLMARK_FRAME_TIMES_US ...$` 匹配失败，
导致收集阶段 `AssertionError`。离线提取原冻结解析函数，重放原字节可复现同一错误；
仅在解析副本移除 `\r` 后，两端通过原来的帧数、选项、验证、完成顺序与计时约束。
原始日志/runner 哈希和外层失败从未改写，没有 GPU 自动重试。
恢复记录为 `stage1-terrain-raw-recovery.json`，状态明确为离线恢复、原外层失败保留。

由于 virgl 固定帧数对照缺失，**尚不能判定历史 1.6% 差异是真实渲染成本还是周期对齐假象**。

## 执行与恢复证据

以下命令均以 `python3 scripts/maintenance/lab-run.py --run-id <run-id> -- <body>` 执行，
未加 `--allow-rk-reboot`；每个 run 的完整命令/退出码在 `build/lab-runs/<run-id>/result.json`。

| run-id | body（仓库根目录） | 退出码 / 本地原始日志 |
| --- | --- | --- |
| `supp-s1-w3gate-20261202-r1` | `python3 build/gpu-dual-expanded-20261127/run-shared-completion-graphics-v3.py --profile ncnn-dual-W3-GATE720 --clients 1` | 1；`build/gpu-supplement-20261202/stage1-worker3-gate.log`；rootfs SHA 失配，GPU NOT_RUN |
| `supp-s1-c03diag-20261203-r1` | `python3 build/gpu-dual-expanded-20261127/run-shared-c03-diagnostic-20261203.py --case C03 --phase formal --memory 768` | 0；`build/lab-runs/<run-id>/shared-{summary.json,realm-*.log,runtime-samples.jsonl}`，仅新增独立 wrapper 启用已有 RPC 统计 |
| `supp-s1-rootfs-restore-20261203-r1` | `python3 build/gpu-supplement-20261202/repair-graphics-runtime.py` | 0；`build/lab-runs/<run-id>/graphics-rootfs-repair.json`；板端漂移 rootfs 先备份至控制机，再恢复精确 `5d0c2ec8…` 测试载荷，Host/启动参数/RME 前后相同 |
| `supp-s1-w3gate-20261203-r2` | 同第一行原入口，新的唯一 run-id | 0；`build/lab-runs/<run-id>/shared-summary.json`、原始 realm 日志、`runtime-restore.json` |
| `supp-s1-terrain-20261203-r1` | `python3 build/gpu-dual-expanded-20261127/completion-terrain-only-body-20261203.py --backend shared` | 1；父目录 `completion-qualification.json`，子目录 `build/lab-runs/supp-s1-terrain-20261203-r1-G02/` 保留全部原始失败日志 |

terrain 独立 wrapper 由 v4 缩为 G02-only，并选原先已登记的 formal 544 帧配置；
原版 v4 和所有冻结资产未改。原脚本循环中的其他场景没有执行。

阶段开始/结束资源检查：`python3 scripts/maintenance/lab-resources.py --check --output <path>`，
分别为 `build/gpu-supplement-20261202/stage1-preflight.json`、`stage1-postflight.json`，均 rc=0，
无残留 VM/进程/loop/实验挂载，板端余量 ≥4 GiB。
新增只读产物预检 `stage1-terrain-artifact-preflight.json` rc=0，直接只读 SD2
确认 Host Image 为 `f79105ad…`、固件为冻结 1170、protected/pmthor/CPU0-3/RME=1。
默认 Client/Proxy/initrd/runner 均由既有受管恢复脚本校验恢复；无 Host/固件/启动区写入。

## 尚缺验收与后续阶段边界

缺失项为 Native/Venus 同轮诊断、独立 GPU busy、NC 清零/准备的热批内细分、virgl 同帧数。
这些缺口明确保留，阶段不标为完整 PASS。现场已干净，下一独立阶段可以进行
只读适配/历史分析；任何必须部署另一 Host/RMM 或写启动配置的路径继续禁止。
