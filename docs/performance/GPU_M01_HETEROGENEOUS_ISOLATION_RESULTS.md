# M01 异构混跑与隔离（2026-12-03）

状态：**FAIL / PARTIAL PILOT，正式0/2区组**。已按最新要求准备8 pilot + 16正式的
2-block副本，但只有共享重任务在C0的一组pilot完整通过；角色互换后的首个heavy_only
场景在预热中数值失败，已立即停止、不重试。其他方案被本轮禁止修改Host/启动区/固件的
约束阻塞。**没有满足8个pilot全通过的门控条件，未冻结正式工作量、未执行任何正式区组。**

## 四方案状态

| 方案 | 本轮pilot cohort | 本轮正式匹配区组 | 核心状态 |
| --- | --- | --- | --- |
| Host Native | 0/2，NOT_RUN | 0/2，NOT_RUN | 当前protected；既有入口要求nVHE并改写SD启动配置，禁止执行 |
| 1170共享 | **1 PASS + 1 FAIL** | **0/2，NOT_RUN** | h0三场景全通过；h1 heavy_only预热全输出比较失败，light_only/mixed未运行 |
| System Q50/K1/R1 | 0/2，NOT_RUN | 0/2，NOT_RUN | 所需Host511192d5…/专属RMM与当前冻结栈不匹配，不能部署 |
| Venus | 0/2，NOT_RUN | 0/2，NOT_RUN | 需要独立nVHE/udmabuf Host，当前无相应栈 |

此表是四方案执行状态汇总，**不是四方案正式性能对照**。原先8组短资格仍保留其
当时PASS，但不能保证新全次数试跑在不同角色下数值始终正确。

## 独立2-block入口与冻结契约

原 `build/gpu-dual-expanded-20261127/run-m01-fullcount-study-v3.py` 未改。
新文件为同目录 `run-m01-fullcount-study-v3-2blocks.py`（只读）：

- 正式区组范围由 `range(1,6)` 改为 `range(1,3)`；独立输出目录 `m01-fullcount-study-v3-2blocks/`，保留同一queue/entries/run-id/轮换格式。
- 同步修正派生数量及状态文本：24 cohort = 8 pilot + 16正式；每cohort三个场景，合计72个物理场景点；没有改变场景、角色、到达计划、计数、覆盖门控或无自动重试规则。
- 离线验证证明新queue精确等于原48项queue的前24项；`asset_sha256`完整字典与`common_candidate`均相同。原副本保持20次ResNet50/40次MobileNet、5次预热、首个轻到达500ms、周期250ms、FP32/单线程、768MiB/端、CPU2/3、GPU600→594MHz。
- 契约保存在 `build/gpu-supplement-20261202/stage4-two-block-contract.json`，原/副本源码SHA与资产身份均保留。目录结构支持将来显式续接第3–5区组；不允许隐式复用、重试、把pilot升级为formal。

首次离线计划因旧来源收据
`build/gpu-wc-handoff-20261119/adapters/trained/manifest.json` 缺失退出1。
从已校验的权威训练镜像及原始manifest补回**仅rootfs身份**的兼容收据（b90d1623…），
没有复造Guest/Proxy包、没有改变任何既有SHA期望。修复后的离线计划退出0；
两个日志均保留。当前状态文件为 `STOPPED_FAILURE_NO_RETRY`，active=null，
PASS1/FAIL1/未运行pilot6/未运行formal16，`formal_counts_frozen=false`。

## h0共享pilot：完整三个场景，仅一轮

重任务C0、轻任务C1，两模型在所有场景中常驻，非活动端为resident-idle；
每场景使用新的模型/上下文实例，不能把单独场景解释成另一个模型未加载。
RAW对齐、全输出、594MHz、外层恢复审计均通过。

| 场景 | 共同放行→全部校验完成 s（下界/估计/上界） | 通过输出 | 结论 |
| --- | --- | ---: | --- |
| mixed | 31.043916 / 31.046346 / 31.048777 | 重20、轻40 | 40个轻请求均保证落在重应用批次内 |
| heavy_only | 31.094380 / 31.096829 / 31.099278 | 重20、轻0 | 轻模型驻留但不发正式请求 |
| light_only | 10.292938 / 10.295380 / 10.297821 | 重0、轻40 | 重模型驻留但不发正式请求 |

三场景最短实际窗口均≥10秒。覆盖仅指应用批次包络，**不是硬件GPU busy重叠**，
也不证明两个shader kernel同时执行。

| 角色/指标 | 单独运行 | mixed | 变化（只描述h0这1个pilot） |
| --- | ---: | ---: | --- |
| 重任务自身批次 s | 31.096837 | 31.046369 | -0.16%，不足以声称提速 |
| 重任务call P95 ms | 1567.955 | 1592.028 | **1.015×** |
| 轻任务自身批次 s | 10.295396 | 10.475381 | +1.75%，固定周期到达使批次时间不等于饱和吞吐 |
| 轻任务call P95 ms | 47.118 | 598.336 | **12.699×** |
| 轻请求到达→响应P95 ms（RAW有界估计） | 47.383，界44.941–49.824 | 605.245，界602.798–607.691 | 点估计 **12.774×**，保守比值界 **12.099–13.522×** |

call延迟从实际开始执行至NCNN结果/读回，不含额外CPU oracle验证；到达→响应还含
排队/延后，使用共同offset界限计算，不能把两端分位数平均。h0中重批次时间基本不变，
轻端尾延迟明显恶化；这只是已通过pilot的观察，不推广为两区组正式结论。
原分析JSON为 `build/lab-runs/gpu-wide-dual-M01-p-h0-s-r1/m01-fullcount-analysis.json`，
独立提取表为 `build/gpu-supplement-20261202/stage4-shared-partial-effects.json`。

## h1失败与止损

`gpu-wide-dual-M01-p-h1-s-r1-heavy` 只启动了第一个heavy_only场景：C1重模型
seed=1在预热期间报 `DUAL_MODEL_RESULT=FAIL reason=all-output numerical comparison failed: out0`。
C0轻模型为idle，已到READY但随后报 `scheduled START/clock handshake failed`，
属于重端失败后的协议不再完成，不能把握手失败当成数值错误已经消失。

此前已核验训练rootfs精确b90d1623…、Host/Guest/Proxy匹配；没有以换rootfs、放宽容差、
修改输入、跳过校验或重跑来“修成PASS”。失败场景无有效正式样本，不能计算另一角色的
mixed/单独比值；light_only/mixed未启动，**角色对称性与公平性结论尚不可得**。
两VM和Proxy清理退出均0，父/子外层退出1。故障收集中的Guest C0 kernel-log结束标记
缺失也保留，不宣称该失败端内核健康日志完整。默认运行树已由原恢复脚本精确校验恢复。

## 命令、退出码与日志

每个新硬件cohort前均执行：
`python3 scripts/check/resolve-test-artifacts.py --stack 1170 --workload M01 --check-board`，
h0/h1均rc=0，分别留在 `stage4-shared-h0-preflight.json` / `stage4-shared-h1-preflight.json`。
然后使用一个 `lab-run.py` 外层独占锁，不嵌套锁，不加 `--allow-rk-reboot`。

| run-id/动作 | 命令 | rc / 本地日志 |
| --- | --- | --- |
| 离线2block计划，首次 | `python3 build/gpu-dual-expanded-20261127/run-m01-fullcount-study-v3-2blocks.py --check-only` | 1；`build/gpu-supplement-20261202/stage4-2blocks-plan.log` |
| 来源收据修复后离线计划 | 同命令，不执行GPU、不修改原版或资产 | 0；`stage4-2blocks-plan-after-provenance-repair.log` |
| `gpu-wide-dual-M01-p-h0-s-r1` | `python3 scripts/maintenance/lab-run.py --run-id <id> -- python3 build/gpu-dual-expanded-20261127/run-m01-full-role-group-v1.py --backend shared --heavy-client 0 --phase pilot --rotation 0` | **0**；`build/lab-runs/<id>/result.json`、`m01-role-group.json`；子`-mix/-heavy/-light`均0，原始shared日志/样本分别保留 |
| h0独立审计 | `python3 build/gpu-dual-expanded-20261127/analyze-m01-full-role-owner-v1.py --owner gpu-wide-dual-M01-p-h0-s-r1 --backend shared --heavy-client 0 --phase pilot` | **0**；`stage4-shared-h0-analysis.log`及owner下`m01-fullcount-analysis.json` |
| `gpu-wide-dual-M01-p-h1-s-r1` | 同受管cohort入口，`--heavy-client 1 --phase pilot --rotation 1` | **1**；`build/lab-runs/<id>/result.json`、`m01-role-group.json`，唯一子`-heavy`退出1，原始`shared-realm-1/2.log`保留数值失败/握手错误 |
| pilot表提取及停止状态落盘 | `python3 build/gpu-supplement-20261202/summarize-m01-partial.py` | 0；`stage4-partial-analysis.log`，不是新的硬件PASS |

资源预检/收尾：`lab-resources.py --check --output .../stage4-preflight.json`、
`stage4-postflight.json`，均须为空闲且≥4GiB；全Goal最终证据为
`build/gpu-supplement-20261202/final-lab-resources.json` 与 `final-frozen-stack-check.json`。
冻结1170 Host/固件/启动配置始终未写入；本阶段没有恢复刷写操作，只有既有运行树恢复。

最终没有获得四方案2轮正式M01匹配对照。缺项与失败明确保留，不能把h0单轮pilot或
旧8组短资格补成16组正式数据。后续只有在数值失败被独立解决、必要栈得到授权部署、
所有8个全次数pilot重新按明确续接计划完成门控后，才允许开始正式匹配区组。
