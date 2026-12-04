# GPU 共享 720p 优化：本地完成提示与批量 RMM 查询

## 选择依据

冻结版本完整 720p glmark2 验收为 1170 分。完整 33 场景的历史对照在 1164–1172 分之间。超过 1200 分需要相对 1170 提高约 2.6%，并排除频率、测试口径、场景校验和常规波动的影响。[冻结输入](00_ARCHITECTURE_AND_BASELINE.md) · [历史 1200 优化及撤回记录](../archive/20261122/GPU_1200_PROFILING_OPTIMIZATION_20261117.md)

| 已测区间 | 历史完整 720p 观测 | 对本轮的意义 |
| --- | ---: | --- |
| Client 等待 Proxy 提示 | 458,122 次，均值 276.523 µs | 原逻辑只要有适用本地提示页，就先走 Proxy。GPU 在发请求前已写回的比例需要新测 |
| Proxy 查询退出分布 | 20.28% 看见进展，72.24% 用尽额度，7.48% 到时间上限 | 历史简单延长等待窗口使总分 1170 降到 1121。提示仍未到达的任务沿用原等待策略 |
| RMM `FINISH` 内部 | 7420 个样本中，ACK 等待及错误检查 23.263 µs，队列证据 4.647 µs | 这两项是不同阶段的可信设备核验。候选仍调用同一个 FINISH 入口 |
| 本地清理 | 7497 个样本中 `run_finish` 6.894 µs，含原 fence 通知和回收 | 暂无依据把对象池作为此次首选 |
| 首次 FINISH 前的主动暂停 | 458,122 个任务中 45,723 次首次暂停，平均 42.26 µs／暂停 | 历史汇总没有区分在首次检查前可直接看到完成提示的任务数。候选新增这一计数 |

Proxy 和 RMM 的数据来自不同诊断轮次。Proxy 时间包含排队和可能与 GPU 并行的等待。上述行有重叠，不能相加或据此折算分数。[原始分段汇总](../archive/20261122/GPU_1200_PROFILING_OPTIMIZATION_20261117.md)

## 运行机制

`liburing 2.9` 的 `io_uring_peek_batch_cqe()` 先检查共享完成队列。队列有条目时从本地消费，空队列仍按原条件进入慢路径。Linux v6.12 的 futex 等待在真正入队前重新核对地址值，避免在状态已变化时睡眠。这里借鉴的是先利用已有状态判断是否需要安排等待。[liburing v2.9](https://github.com/axboe/liburing/blob/liburing-2.9/src/queue.c#L158) · [Linux v6.12 futex](https://github.com/torvalds/linux/blob/v6.12/kernel/futex/waitwake.c#L592)

共享路径在同一任务范围内已有由 GPU 写入的本地非缓存提示页。Client 第一次进入完成阶段时，沿用原单任务、提示 BO 存活、观察许可尚未使用的前置条件，再读取一次提示。提示尚未到达即执行原观察 RPC。若已经到达，先执行原 RMM `FINISH`，只有可信终态才能交付 fence。直接核验返回待完成时保留原 OOM 或 CPU 归还流程，下一次进入完成阶段仍可消耗原观察额度。关闭、绝对截止时间、错误处理、任务持有的引用和退休条件沿用原路径。[隔离候选补丁](../../build/gpu1200-20261122/local-hint.patch)

同一 Client Image 用 `panthor_client.local_hint_before_rpc=0` 和 `=1` 配对。计数器在文件关闭时一次性输出，包括读取、命中、直接 FINISH 成功与 `-EAGAIN`。历史 1170 镜像另外跑一轮。Proxy、固件、用户态、原场景、`frame-end finish`、GPU 594 MHz 和原资源条件保持。板端每轮退出后核对默认运行文件、实际 SD2 FIT、驱动及资源状态。模型运行实际候选的完成分支，九种情形均通过。所用 task、时钟和 RPC 为替身。[离线验证输出](../../build/gpu1200-20261122/check-local-first.log) · [实验入口](../../build/gpu1200-20261122/run-case.py)

| 改动目的 | 对照版本与分数 → 实测 | 分差 | 条件 | 证据与处置 |
| --- | --- | ---: | --- | --- |
| 同期冻结镜像检查 | 原验收 1170 → 1172 | +2（+0.17%） | 完整 720p、33 场景、26 项成功／1 项已知失败／6 项未知 | `gpu1200-local-hint-frozen-r2-20261122`，`run-graphics.py --images <冻结包>`，退出 0。[审计](../../build/gpu1200-20261122/frozen-audit.log) |
| 先用本地已就绪提示 | 同镜像关闭 1170 → 开启 1169 | −1（−0.09%） | 只有启动开关变化。两轮均执行完整负载及原有运行检查 | `gpu1200-local-hint-{disabled,enabled}-20261122`，`run-case.py {0,1}`，退出均 0。撤回候选，保留证据。[逐场景与计数](../../build/gpu1200-20261122/comparison.json) · [恢复回执](../../build/lab-runs/gpu1200-local-hint-enabled-20261122/case-receipt.json) |

开启轮检查 456,465 笔，219 笔直接经原 FINISH 确认完成，命中率 **0.0480%**。关、开两轮的原提示往返分别为 277.963 和 278.798 µs／次，均零错误。按关闭轮的均值乘命中率，识别出的可省往返只有约 **0.133 µs／任务**，且该计算未扣除与设备运行的重叠。单轮 −1 分在已有波动内。首次冻结轮因控制机的 Pi 凭据拼接错误停在 SSH，未运行负载，改正后使用上述重试记录。[首次启动记录](../../build/lab-runs/gpu1200-local-hint-frozen-20261122/result.json)

## 每次可信进入合并少量观察

此前的完整图形采样中，Proxy 在 458,092 个提示请求里做了 26,556,099 次实际查询，平均 57.971 次／请求。Proxy 侧的 `realm_gpu_private_call_checked()` 每次都经过 `gpu_lock`、RSI 调用和有界对象回收。RMM 在每次进入时获取策略锁、验证服务端点和对端，再调用原读取函数。FlexSC（OSDI 2010）把请求登记和特权进入解耦，展示了频繁跨边界时，减少每笔请求独立进入的设计。本候选只在同一个已选监视任务内合并少量只读查询，保留原同步调用和回复协议。[历史查询数及阶段](../archive/20261122/GPU_1200_PROFILING_OPTIMIZATION_20261117.md) · [FlexSC](https://www.usenix.org/conference/osdi10/flexsc-flexible-system-call-scheduling-exception-less-system-calls)

Proxy 可请求每次进入最多采四次。RMM 每个样本继续调用原 `gpu_firmware_task_observer_poll()`，按当前任务状态核对并消费一笔原额度。看见进展、额度用完或读取出错时立即结束本批。旧参数零仍执行一次。Proxy 校验每一批回复的队列和额度下降范围，全任务最多 64 次，原 200 µs 检查在每批之间执行。相对逐笔调用，最后一批最多存在三次额外采样的窗口偏差，策略锁也可能多持有同一个小批。需要测整帧和多 Client 尾延迟，才能决定这项交换是否划算。原 `FINISH`、fence 交付和回收条件独立保留。[RMM 构建](../../build/gpu1200-20261122/batch-rmm-build.log) · [区域与 FIT 验证](../../build/gpu1200-20261122/batch-firmware-package/result.json) · [路由模型](../../build/gpu1200-20261122/check-observer-batch.log)

| 720p 板端指标 | 逐笔查询 | 每次最多四笔 |
| --- | ---: | ---: |
| 完整 33 场景 glmark2 | 1171 | **1188（+17，+1.45%）** |
| 每个 Proxy 请求的 RSI 进入次数 | 57.751 | **15.241（−73.61%）** |
| 每个 Proxy 请求的实际采样次数 | 57.751 | 60.806 |
| Proxy 回复前看到就绪的请求 | 21.33% | 7.01% |
| Client 等 Proxy 提示往返的均值 | 279.762 µs／次 | **184.632 µs／次（−34.00%）** |
| Client 主动暂停摊到每个任务 | 57.449 µs | 133.374 µs |

帧时降幅最大的两个 bump 场景分别节省 43 和 45 µs／帧，三种纹理过滤节省 27–28 µs／帧。个别简单 conditionals 场景多 6–8 µs／帧。提示查询批化加快了跨边界请求处理，也使每任务的查询额度更早用完。Client 主动暂停增加，支持部分等待从 Proxy 回到 Client 的解释。两个墙钟区间还受 GPU 运行、调度和样本总体差异影响，分别报告。下一轮应把 Proxy 返回后的本地监视、workqueue 再调度和首次 FINISH 分开取样。[逐场景 FPS 和帧时](../../build/gpu1200-20261122/batch-comparison.json)

| 改动目的 | 对照版本与分数 → 实测 | 分差 | 条件 | 证据与处置 |
| --- | --- | ---: | --- | --- |
| 合并同一任务的只读查询 | 同固件和 Proxy 镜像关闭 1171 → 开启 1188 | +17（+1.45%） | 一组配对。两轮均为单 Client、完整 720p、594 MHz、相同 workload rootfs。两轮保持 26 项校验成功／1 项已知失败／6 项未知，原 IRQ 检查、运行和健康检查通过 | `gpu1200-observer-batch-mode-{0,1}-20261122`，`run-batch-case.py {0,1}`，退出均 0。保留为有实测收益的候选，待复测、多 Client/API 和计算验证。[开启轮审计](../../build/gpu1200-20261122/gpu1200-observer-batch-mode-1-20261122-audit.log) · [构建与补丁哈希](../../build/gpu1200-20261122/batch-proxy-receipt.json) |
| 恢复默认运行组合 | 无新增性能测量 | — | SD2 FIT 实际读回 `239b9cb5d067fbdba84b4c0bed867a6e48ce5f1c10161653fd86fd3b6fc03f47`，核对四个默认运行文件，CPU 0–3、pmthor、Realm 能力 1 | `gpu1200-observer-batch-restore-20261122`，`deploy-rmm-firmware.py --firmware <冻结包>`，退出 0。[恢复运行记录](../../build/lab-runs/gpu1200-observer-batch-restore-20261122/result.json) · [最终资源](../../build/gpu1200-20261122/final-resources.json) |

同批量组合独立复测为 **1188 分**。该轮使用 `run-batch-case.py 1`，完整 720p、实际 594 MHz、33 场景和原校验，原镜像、固件和 rootfs 均通过哈希与运行审计。[复测审计](../../build/gpu1200-20261122/client-watch/gpu1200-observer-batch-repeat-20261122-audit.log) · [复测载荷](../../build/lab-runs/gpu1200-observer-batch-repeat-20261122/case-receipt.json)

## 合并 Client 的本地提示等待

批量版消耗原查询额度后，Client 平均主动暂停 133.374 µs，每任务立即重排的等待累计约 4.7 µs。源代码显示等待期间同一有序 worker 持有对该任务的生命周期责任，纯本地读取可跨越多个原 50 µs 小窗口。候选在单任务且 Proxy 提示调用已返回后，把剩余窗口放在同一次有界观察中。保留原总预算，观察期间释放原锁，检查关闭、截止和调度请求。只在该 worker 可以继续时原地进入完整 FINISH，关闭和需让出 CPU 的分支按原回收及重排路径处理。Linux NAPI 的 poll budget 提供了同次执行中处理多笔和预算耗尽后重新调度的思路。[Linux 6.12 NAPI 文档](https://docs.kernel.org/6.12/networking/napi.html) · [Client 补丁](../../build/gpu1200-20261122/client-watch/coalesce-hint.patch)

对照和候选使用同一个 Client Image，两轮对提示首次可见到 FINISH 的时间取同一口径。该指标取自 Client 实际读取到提示后的时间戳，设备写入至 Client 首次读取之间的时间缺少独立测量。本组同时比较立即重排计数、主动暂停、Proxy 往返和逐场景帧时。[Client 构建回执](../../build/gpu1200-20261122/client-watch/build-receipt.json)

| 720p 板端指标 | 原窗口分开等待 | 合并本地等待 |
| --- | ---: | ---: |
| 完整 glmark2 | 1185 | 1185（0 分，0.00%） |
| 从读取到本地提示到发起 FINISH | 1.373 µs／次 | 0.425 µs／次 |
| Client 立即重排次数 | 3.871／任务 | 1.064／任务 |
| Client 立即重排等待 | 4.729 µs／任务 | 1.852 µs／任务 |
| Client 主动暂停 | 133.633 µs／任务 | 138.352 µs／任务 |
| Proxy 往返 | 184.590 µs／次 | 184.813 µs／次 |

同一 Client Image、同一批量固件与 Proxy 组合，`gpu1200-watch-mode-{0,1}-20261122` 以 `run-watch-case.py {0,1}` 执行，退出均为 0。开启轮有 410,525 次按新路径在原 worker 内继续，局部调度收益与额外主动暂停同时出现。完整套件仍持平。保留实测结果，撤回候选。原批量组合的 1188 分由同镜像独立复测确认。[逐场景和计数](../../build/gpu1200-20261122/client-watch/comparison.json) · [开启轮审计](../../build/gpu1200-20261122/client-watch/gpu1200-watch-mode-1-20261122-audit.log)

## 受物理时间预算约束的 RMM 查询批次

四笔批量模式仍平均每个请求进入 RMM 15.241 次。实验版保留四笔模式，加入按时间主动让出策略锁的八笔上限模式。扩展批次读取 Arm 物理计数器，以 10 µs 为读取间的继续门槛，达到门槛后退出本批。实际锁内时间还包含最后一次读取和入口、出口工作。每任务查询总额度仍为 64，早退和错误按原状态交付，Proxy 仍只提供提示。离线路由测试通过预算用尽、计数器回绕、零预算和样本上限场景。固件布局、引导载荷和 Proxy 构建均已核验。[路由测试](../../build/gpu1200-20261122/observer-slice/check.log) · [FIT 验证](../../build/gpu1200-20261122/observer-slice/firmware-package/result.json) · [构建回执](../../build/gpu1200-20261122/observer-slice/proxy-receipt.json)

| 720p 板端指标 | 原四笔批次 | 八笔上限与物理时间门槛 |
| --- | ---: | ---: |
| 完整 glmark2 | 1188 | 1186（−2 分，−0.17%） |
| RSI 次数／请求 | 15.258 | 7.679 |
| 实际读取次数／请求 | 60.874 | 61.085 |
| Proxy 回复前观察就绪 | 7.05% | 6.91% |
| Client 的 Proxy 提示往返 | 185.372 µs／次 | 170.455 µs／次 |
| Client 主动暂停 | 133.062 µs／任务 | 147.373 µs／任务 |

两轮使用同一固件、Client 和 Proxy 镜像，`gpu1200-observer-slice-mode-{0,1}-20261122` 以 `run-slice-case.py {0,1}` 执行，退出均为 0。约一半 RSI 进入被摊销，但实际读取和就绪率基本持平。Proxy 往返减少 14.918 µs，主动暂停增加 14.311 µs，局部变化与整帧持平一致。保留测量，撤回八笔版。启动脚本初次通过 stdin 交给 Bash，部署后提前退出且未启动负载。修正后以 `run-slice-series.sh --installed` 从已校验的固件继续，两个正式 run-id 不含该失败。[逐场景、计数和输入](../../build/gpu1200-20261122/observer-slice/comparison.json) · [开启轮审计](../../build/gpu1200-20261122/gpu1200-observer-slice-mode-1-20261122-audit.log)

后续以重复验证的 1188 分四笔版为对照。优先拆分该版本真实 FINISH 内部的设备应答、已应答后证据读取及缓存／权限归还阶段，并按成功、待完成和强制让出分别记样本。在旧版本的可信分段中，ACK 等待及错误扫描占 23.263 µs，证据读取占 4.647 µs。这些时间来自旧 RMM 对照，下一轮应验证是否仍为主要负担。当前两个新实测均显示，单独缩短外层通知和重排的开销不足以达到目标。[历史 FINISH 分解](../archive/20261122/GPU_1200_PROFILING_OPTIMIZATION_20261117.md)

工作结束后，`gpu1200-observer-slice-restore-20261122` 退出 0，SD2 核对到冻结 FIT，并逐项回读核对 Client Image、Proxy Image、initrd 和 runner。CPU 0–3、pmthor 和 Realm 能力恢复，资源审计无活动实验进程。[最终回读](../../build/gpu1200-20261122/observer-slice/final-readback.json) · [资源审计](../../build/gpu1200-20261122/observer-slice/final-resources.json)

## 四笔版的可信 FINISH 分段

诊断固件在四笔版上复用 P18 的物理计数器采样，另测 DRAIN 的物理 flush、flush 后的队列快照及最后一次 START 复核。采集器在计分结束后读取两份完整标量表，校验一致和计数不变。`gpu1200-finish-profile-720-20261122` 完整 720p 得 1182 分。计时版用于定位，成绩独立于无插桩的 1188 分。[诊断审计](../../build/gpu1200-20261122/finish-profile/audit.log) · [完整分析](../../build/gpu1200-20261122/finish-profile/analysis.json)

| 区间 | 样本数 | 平均耗时 |
| --- | ---: | ---: |
| FINISH 策略锁内总计 | 7641 | 76.758 µs |
| OBSERVE，含以下三项 | 7641 | 53.559 µs |
| STATUS ACK 轮询及完整错误扫描 | 7641 | 26.429 µs |
| ACK 后队列证据 | 7641 | 4.734 µs |
| ACK 与队列证据之后的 START 复核 | 7641 | 6.930 µs |
| DRAIN 物理 flush 与缓存屏障 | 7239 | 10.908 µs |
| DRAIN flush 后队列证据 | 7239 | 3.821 µs |
| DRAIN 最终 START 与 drained 标记 | 7239 | 6.809 µs |

STATUS 的设备等待和完整错误扫描仍在同一区间。不能用 26.429 µs 作为可消除的 CPU 开销。DRAIN 三段仅覆盖到达这些阶段的样本，不能用表中阶段均值相加重建全体 FINISH 均值。

## RMM 任务槽位图与固件输出失效批处理

任务槽位图让 STAGE 的空闲槽搜索和 FINISH 的竞争者遍历跳过未占用记录。原最高空闲槽、实际归属与配额检查、执行域让出条件和槽代次保持。Linux `sbitmap` 的位图查找是这项索引的参考，RMM 使用现有策略锁串行更新位图与任务记录。独立槽位测试比较了 2177 种状态，实际双 Client 后端模型通过。板端 `gpu1200-task-index-720-20261122` 为 **1191 分**，比四笔版 1188 高 3 分（+0.25%）。只有一轮，暂列独立候选。[Linux 6.12 `sbitmap`](https://github.com/torvalds/linux/blob/v6.12/lib/sbitmap.c) · [位图补丁](../../build/gpu1200-20261122/task-index/task-index.patch) · [位图板测审计](../../build/gpu1200-20261122/task-index/audit.log)

输出批处理根据固件发现阶段已验证的偏移建立两类范围。`START` 的复核和每轮 `STATUS ACK` 先分别失效全局及组应答头，随后在独立阶段失效全部 stream 输出。每阶段保留原范围内所有缓存行的 `DC IVAC`，统一等同强度的 `DSB SY` 完成后读取。全局错误、stream 错误／fault／fatal、保护队列证据、真实根、flush 和 flush 后快照仍分别检查。CPU cache line 不匹配时走原范围维护。ARM64 Linux cache 代码提供了多行维护后统一等待完成的参考，其非对齐普通 DMA 区域与这里的已隔离固件输出各自保留边界语义。[Linux 6.12 ARM64 cache 实现](https://github.com/torvalds/linux/blob/v6.12/arch/arm64/mm/cache.S#L136) · [缓存批处理补丁](../../build/gpu1200-20261122/output-ranges/output-ranges.patch)

批量范围模型对照实际固件布局，检查每个头部及每个 stream 的地址和长度。原后端套件的应答、完成和故障用例均通过。ARM64 ELF 中的批量分支只在整组 IVAC 后执行一次 `DSB SY`。候选叠加到四笔版，板测 `gpu1200-output-ranges-720-20261122` 得 **1205 分**，较四笔版 1188 **+17 分（+1.43%）**。Client、Proxy、initrd、rootfs 与 594 MHz 条件一致，RMM 改为候选 FIT。33 场景校验、IRQ、内核健康和恢复检查通过。代表场景 bump height 1867→1914 FPS，texture linear 1814→1847 FPS，terrain 38→39 FPS。同期复测四笔版的 Client 完成阶段计时累计摊到每个成功任务为 115.573 µs，候选为 110.305 µs。该计时包含软件处理和部分等待。Proxy 往返为 185.173→186.563 µs／次。 [后端模型](../../build/gpu1200-20261122/output-ranges/model/run.log) · [1205 分审计](../../build/gpu1200-20261122/output-ranges/audit.log)

| 最终验收 | 结果与条件 | 证据 |
| --- | --- | --- |
| 单 Client 完整 720p 复测 | 同一固件和运行载荷 **1205／1203 分**，均值 1204，较四笔版 1188 提升 16 分（+1.35%）。两轮均为 33 场景和既有校验 26 成功／1 已知失败／6 未知，实际 594 MHz | `gpu1200-output-confirm-720-20261122` 通过完整审计。所有计分输入哈希逐项相同。[1203 分审计](../../build/gpu1200-20261122/output-ranges/confirm-audit.log) |
| 双 Client 功能与计算 | 同一候选 FIT、Client 和 Proxy。两端 DRM 及提交探针通过，实际 GLES 计算校验和 binary/timeline eventfd 均通过，三个 Realm 退出码均为 0 | `gpu1200-output-confirm-compute-20261122`。[批次摘要](../../build/gpu1200-20261117/runs/gpu1200-output-confirm-compute-20261122/summary.json) |
| 板端恢复 | SD2 实盘 FIT 和四个运行文件逐项核对。CPU 0–3、pmthor、Realm 能力恢复，资源检查无活动实验进程 | `gpu1200-output-confirm-restore-20261122` 退出 0。[恢复回读](../../build/gpu1200-20261122/output-ranges/final-readback.json) · [最终核验](../../build/gpu1200-20261122/output-ranges/qualification.json) |

保留四笔查询与输出失效批处理为已验证的 1200 分候选。位图及组合分别保留为单轮候选和离线候选。分数范围适用于完整单 Client 720p，双 Client 结果用于功能回归。板端默认运行冻结 1170 组合。
