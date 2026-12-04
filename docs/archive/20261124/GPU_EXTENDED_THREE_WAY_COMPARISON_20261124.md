# RK3588 三种 GPU 路线的扩展实测

比较 GPU 共享 1170、System Realm 整设备分时直通及硬件 virtio-gpu。以已有双 Client 结果为起点，按同一工作量比较混跑、并发、完成延迟和内存。共享使用冻结的 1170 Client、Proxy 和 RMM。对照的 System Realm 使用匹配的 WC Guest 和运行期交接栈。virtio-gpu 在 nVHE 下使用 virgl 图形与 Venus 推理。 [双 Client 基线](GPU_SYSTEM_REALM_TIMESLICE_20261124.md) · [1170 载荷](../../performance/00_ARCHITECTURE_AND_BASELINE.md)

## 测试清单

| 类别 | 测试 | 对照条件和结果字段 |
| --- | --- | --- |
| 混合负载 | ResNet50 与 MobileNetV2 错峰 | 双 Client 保持同一到达轨迹，交换 A/B 角色。记录轻任务首结果与 P95、重任务相对独跑的增量和全机内存峰值 |
| 混合负载 | 图形与 MobileNetV2 并行到达 | 图形固定工作量，轻模型周期性到达。记录 P95 帧时间、超预算帧比例和推理 P95 |
| 并发 | 请求到达率 | 同序列、同请求工作量，低频、突发和持续高频。记录吞吐、P50/P95/P99、积压和超时 |
| 图形 | 固定帧数 | terrain、refract 和一个轻场景，固定场景参数和帧数。记录双端完成、首帧及帧时间分布 |
| 并发 | 1–4 Client | 使用同镜像、同 GEMM128 负载，记录绑核、每端样本、总通过输出吞吐、最慢端、端间差距和内存增量 |
| 完成 | 短任务和长任务 | 采用同一个显式 fence 探针和不同工作量。记录提交到 fence 返回的延迟、CPU 时间、唤醒次数及 1170 可验证的提示和 FINISH 计数 |
| 资源 | 单位工作量资源开销 | 用通过校验的帧数或推理数作分母，区分 Client 和实际后端。记录 CPU 时间、GPU 实际频率和温度 |
| 内存 | 空闲常驻与启动增量 | 记录空闲、后端及各 Client 就绪、应用就绪的采样。比较主机余量和各角色 PSS |
| 内存 | 模型和图形峰值 | 两种模型及完整 720p 的加载、预热、执行、输出阶段。记录主机最低可用内存、Guest 内部状态和可观测 GPU 缓冲区 |
| 内存 | 最低稳定内存预算 | 固定负载与 Client 数，逐档改变单端配置。列最低通过的已测档位、P95、回收停顿与失败阶段 |
| 内存 | 在途缓冲区压力 | 分别改变单个输出缓冲区和在途数。记录分配耗时、峰值、最大通过深度和吞吐 |
| 内存 | 拆批、交接和回收 | System Realm 四种策略对齐任务数，三路线重复批次。采集任务结束、应用退出、Client 退出后的余量和回落时间 |

## 计量口径

每种后端保存绝对单调时间、命令、退出码、版本哈希和运行编号。整机内存用 Host 的 `MemAvailable`。Guest 内部用量、Host 进程 PSS、可观测 GPU 缓冲区作为独立归因数据，分别列示。CPU 耗时以已核验进程身份的计数差计算。短于采样周期的峰值需要阶段内采样或内核峰值计数。各列标明数据窗口，整个进程生命周期和应用运行窗口按各自口径报告。

System Realm 图形及规模批次使用现有完整 720p 和 GEMM128 探针，增加 1–4 Client 以及 Host 分阶段采样。共享与 virtio 对照复用相同 GPU 负载和历史运行入口，分别回收运行树载荷及临时 nVHE 模式。 [System Realm 入口](../../../scripts/run/run-gpu-system-realm.py) · [共享和 virtio 入口](../../../scripts/run/run-gpu-extended-cohort.py)

## System Realm 完整 720p 和并发扩展

完整 720p 回归由两个 Client 顺序持有 GPU，各完成 33 个场景，得分 1065、1064，平均 1064.5。与前一轮调度协议的 1064 均值相差 +0.5 分、+0.047%。两轮负载及名义频率相同，本轮增加 Host PSS/内存采样，原始分差只描述两次运行。整批 735.511 s，运行窗口 732 个采样点。Host 的 `MemAvailable` 启动前为 3123 MiB，批次窗口最低约 2033 MiB。 [图形结果](../../../build/lab-runs/gpu-wide-extended-system-scale-20261124-r1-720p/backend-result.json) · [阶段内存采样](../../../build/lab-runs/gpu-wide-extended-system-scale-20261124-r1-720p/backend-memory.jsonl)

GEMM128 每端 476 MiB、1 vCPU、5 次预热和 30 个正式输出，System Realm 192 MiB 固定 CPU1。Client 按 CPU2、CPU3、CPU2、CPU3 绑定。每个规模均在同一组常驻 VM 内测三轮整批独占。整批计至最后一端输出，吞吐取三轮 `通过输出数 / 完成墙钟` 的中位数。端间差为每轮首末端完成时间差的中位数。

| Client | 首轮完成（s） | 第 2／3 轮完成（s） | 中位吞吐（输出/s） | 中位端间差（s） | Host 运行窗最低可用（MiB） |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 14.201 | 0.781 / 0.703 | 38.399 | 0.000 | 2678 |
| 2 | 29.354 | 1.646 / 1.502 | 36.443 | 0.863 | 2376 |
| 3 | 47.290 | 4.027 / 3.510 | 22.349 | 2.817 | 2094 |
| 4 | 66.599 | 6.367 / 5.630 | 18.847 | 4.699 | 1803 |

各阶段后端退出 0，所有 Client 及 System Realm 身份保持一致，四种规模始终在上一笔 `GpuRelease` 成功后才开始下一笔 `GpuAcquire`。进程 PSS 包含 VMM 自身和可见的映射开销，其读数不能覆盖整个 Realm 的物理页占用。 [1 Client](../../../build/lab-runs/gpu-wide-extended-system-scale-20261124-r1-scale-u1/backend-result.json) · [2 Client](../../../build/lab-runs/gpu-wide-extended-system-scale-20261124-r1-scale-u2/backend-result.json) · [3 Client](../../../build/lab-runs/gpu-wide-extended-system-scale-20261124-r1-scale-u3/backend-result.json) · [4 Client](../../../build/lab-runs/gpu-wide-extended-system-scale-20261124-r1-scale-u4/backend-result.json)

### 1–4 Client 三路线对照

固定每端 30 个计时输出，三轮各自从计划到达到末端完成计算吞吐。表内三值按 1170 共享、System Realm、virtio-gpu 排列。Host 最低余量覆盖有 VM 的采样点。GPU 实测为 594 MHz。 [1170 运行记录](../../../build/lab-runs/gpu-wide-extended-scale-shared-20261124-r1/parameter-cohort.json) · [virtio 运行记录](../../../build/lab-runs/gpu-wide-extended-scale-virtio-20261124-r1/parameter-cohort.json) · [汇总脚本](../../../scripts/analysis/summarize-gpu-extended-scale.py)

| Client 数 | 吞吐中位数（输出/s） | 最慢端完成 P50（s） | 首末端时间差 P50（s） | Host 最低可用（MiB） |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 37.079 / 38.399 / 34.923 | 0.809 / 0.781 / 0.859 | 0 / 0 / 0 | 2613 / 2678 / 2760 |
| 2 | 64.865 / 36.443 / 55.627 | 0.925 / 1.646 / 1.079 | 0.020 / 0.863 / 0.012 | 2324 / 2376 / 2439 |
| 3 | 35.724 / 22.349 / 57.900 | 2.519 / 4.027 / 1.554 | 1.547 / 2.817 / 0.176 | 2045 / 2094 / 2112 |
| 4 | 58.653 / 18.847 / 51.948 | 2.046 / 6.367 / 2.310 | 0.174 / 4.699 / 0.412 | 1767 / 1803 / 1784 |

Client 在 CPU2、CPU3 上交替绑核，内存预算均为每端 476 MiB。按每档自己的 Host 空闲基线减去运行窗口最低余量，三路线从 1 到 4 Client 分别增加约 822、859、964 MiB。该差包含启动、应用缓冲区及可回收缓存。各角色 PSS 和时间戳保留在子运行日志。

| Client 数 | 每输出 Host 进程 CPU 中位数（ms，三路线） | 各路线最高采样温度（°C） |
| ---: | ---: | ---: |
| 1 | 138.333 / 136.000 / 47.667 | 48.076 / 53.615 / 47.153 |
| 2 | 107.833 / 152.501 / 38.500 | 49.923 / 53.615 / 48.076 |
| 3 | 140.556 / 169.668 / 46.444 | 49.923 / 52.692 / 49.923 |
| 4 | 81.916 / 178.668 / 52.333 | 51.769 / 52.692 / 49.923 |

CPU 数字按与测量窗口相邻的前后采样差累计可辨认的 VMM、Proxy 或 System Realm 进程，再除以计时输出数。采样周期为 1 s，暖态批次接近或短于一秒时仅作粗粒度比较。温度取测量窗口内各 thermal zone 的最高值。

### 空闲与应用放行前

表内四值依次为 1–4 Client。Host 空闲取实验进程首次出现前的中位可用内存。放行前取首个 GEMM 应用放行前的最后一个 1 Hz 样本，反映已启动的 VM 和后端组合。各角色首次出现的数据可从同一汇总脚本的 `startup.role_first_seen` 字段追溯。 [启动采样入口](../../../scripts/analysis/summarize-gpu-extended-scale.py)

| 路线 | Host 空闲可用（MiB） | 放行前可用（MiB） | 四端放行前 PSS（MiB） |
| --- | ---: | ---: | --- |
| GPU 共享 1170 | 3086 / 3082 / 3059 / 3062 | 2731 / 2559 / 2403 / 2239 | Proxy 20.4，Client 各约 20.5 |
| System Realm | 3118 / 3115 / 3105 / 3102 | 2791 / 2629 / 2455 / 2273 | System Realm 20.6，Client 各约 20.7 |
| virtio-gpu | 3142 / 3108 / 3138 / 3130 | 2914 / 2665 / 2543 / 2363 | 四个 QEMU 分别约 181.8、181.8、181.8、83.8 |

共享并行启动，各角色首次出现在同一个采样点，无法从该点拆出后端单独就绪用量。System Realm 四端一档中，首次看到后端时可用约 2998 MiB，陆续看到各 Client 时为 2899、2758、2600、2410 MiB。virtio 图形后端在 QEMU 进程内，应用放行前的 PSS 样本包括不同的页触达进度。模型就绪时的 Guest 数据另取本报告的模型加载完成及预热结束阶段。

## 双 Client GEMM128 采样验收

每端 1 vCPU、476 MiB、5 次预热和 30 次计时。三列各用首轮，同一只读探针镜像。每输出耗时为 Guest 的执行与结果读回时间，对两个 Client 取均值。Host 最低余量统计可辨识到实验 VM 的采样点，每秒采一次。以 VM 初始化前后的阶段数据和重复轮次进一步检验内存差异。

| 指标 | 1170 GPU 共享 | System Realm 整批独占 | 硬件 virgl |
| --- | ---: | ---: | ---: |
| 两端正式输出数 | 60 | 60 | 60 |
| 每输出执行加读回均值（ms） | 2.744 | 2.814 | 20.058 |
| 采样期 Host 最低 `MemAvailable`（MiB） | 2342 | 2376 | 2446 |

共享及 System Realm 使用 protected hVHE，virtio-gpu 使用临时 nVHE。virgl 两端报告实际 Mali-G610。共享核对冻结 Client、Proxy 的哈希，并在退出后恢复默认载荷。首轮共享和 virgl 有各自的放行屏障，System Realm 逐端获取设备，后续到达率对照需要对齐整批的起止观测。 [共享运行和日志](../../../build/lab-runs/gpu-wide-extended-shared-probe-20261124-r1-scale-u2/controller.log) · [System Realm 三轮原始结果](../../../build/lab-runs/gpu-wide-extended-system-scale-20261124-r1-scale-u2/backend-result.json) · [virgl 结果](../../../build/lab-runs/gpu-wide-extended-virtio-probe-20261124-r1-scale-u2/backend-result.json)

三批均由独占运行器退出 0。System Realm 和 virtio 在实测后读回原启动配置，核对原 Host、固件、CPU 集合和 pmthor。 [System Realm 恢复](../../../build/lab-runs/gpu-wide-extended-system-scale-20261124-r1-restore/stack.json) · [共享恢复](../../../build/lab-runs/gpu-wide-extended-shared-probe-20261124-r1-runtime-restore/runtime-restore.json) · [virtio 恢复](../../../build/lab-runs/gpu-wide-extended-virtio-probe-20261124-r1-restore/stack.json)

## ResNet50 与 MobileNetV2 错峰

ResNet50 每端 20 次，MobileNetV2 每端 200 次，均为真实训练权重、一个工作线程和五次预热。重模型请求在起点到达，轻模型请求晚 30 s，到达时钟以 RK Host 的单调时钟为准。双端交换角色。表中轻任务响应计至整个应用返回。只有两条轻任务样本的批次直接报告各点值。

| System Realm 整批独占试次 | ResNet50 响应（s） | MobileNetV2 响应（s） | Host 批次最低可用（MiB） |
| --- | ---: | ---: | ---: |
| ResNet50 独跑 1 | 112.824 | — | 2128 |
| ResNet50 独跑 2 | 104.061 | — | 2093 |
| Client 0 重、Client 1 轻 | 112.951 | 98.385 | 1812 |
| Client 1 重、Client 0 轻 | 113.050 | 98.413 | 1320 |

双端混跑均先完成重模型，再把 GPU 交给轻模型。轻任务相对预定到达的放行误差小于 1.3 ms。重任务混跑均值较独跑高约 4.56 s。独跑只有一台 Client，加上样本数较小，差值同时包含 VM 常驻及轮次差异。 [独跑原始结果](../../../build/lab-runs/gpu-wide-extended-mixed-system-20261124-r2-resnet50-solo/backend-result.json) · [错峰原始结果](../../../build/lab-runs/gpu-wide-extended-mixed-system-20261124-r2-model-mixed/backend-result.json)

System Realm 错峰的首轮在部署前因旧载荷源码哈希不匹配退出 1，重建后 `gpu-wide-extended-mixed-system-20261124-r2` 退出 0，两阶段证据校验及原启动栈恢复通过。 [首轮退出记录](../../../build/lab-runs/gpu-wide-extended-mixed-system-20261124-r1/result.json) · [正式运行](../../../build/lab-runs/gpu-wide-extended-mixed-system-20261124-r2/result.json) · [启动恢复](../../../build/lab-runs/gpu-wide-extended-mixed-system-20261124-r2-restore/stack.json)

| 路线 | 重任务独跑 1／2（s） | 混跑重任务 1／2（s） | 混跑轻任务 1／2（s） | 轻任务 P95（s） | 重任务混跑均值增量（s） | 混跑 Host 最低可用 1／2（MiB） |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| GPU 共享 1170 | 109.699 / 105.925 | 109.737 / 113.192 | 15.292 / 15.502 | 15.502 | +3.653 | 1768 / 1274 |
| System Realm 整批独占 | 112.824 / 104.061 | 112.951 / 113.050 | 98.385 / 98.413 | 98.413 | +4.558 | 1812 / 1320 |
| virtio-gpu Venus | 90.884 / 89.657 | 96.292 / 101.184 | 16.106 / 15.961 | 16.106 | +8.468 | 1697 / 1375 |

1170 和 Venus 两轮中，轻任务都在重任务完成前返回。System Realm 的轻任务在等待重模型结束并归还设备后才执行。P95 按最近秩法计算，两条轻任务样本使 P95 落在较慢的一轮，需更多样本才能估计长期尾部。 [1170 错峰记录](../../../build/lab-runs/gpu-wide-extended-mixed-shared-20261124-r1-staggered/controller.log) · [Venus 错峰记录](../../../build/lab-runs/gpu-wide-extended-mixed-virtio-20261124-r1-staggered/backend-result.json)

## 定时 GEMM128 到达

两台 Client 各有六笔请求，每笔请求完成 30 个正式输出。各后端先跑独立预热批。低频每 3 s 到达一笔，突发在同一时刻到达，持续高频每 250 ms 到达一笔。响应时间从预定到达算起。

| 到达模式 | 路线 | 完成／到达 | 完成数/s | P50（ms） | P95（ms） | P99（ms） | 峰值未放行 | 峰值在途 | 超时 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 低频 | 1170 共享 | 12 / 12 | 0.357 | 672.535 | 814.917 | 814.917 | 1 | 1 | 0 |
| 低频 | System Realm | 12 / 12 | 0.356 | 704.982 | 785.257 | 785.257 | 1 | 1 | 0 |
| 低频 | virtio-gpu virgl | 12 / 12 | 0.354 | 911.045 | 981.520 | 981.520 | 1 | 1 | 0 |
| 齐发 | 1170 共享 | 12 / 12 | 2.481 | 2444.429 | 4836.141 | 4836.141 | 12 | 2 | 0 |
| 齐发 | System Realm | 12 / 12 | 1.271 | 4639.678 | 9443.868 | 9443.868 | 12 | 2 | 0 |
| 齐发 | virtio-gpu virgl | 12 / 12 | 1.852 | 3259.580 | 6479.738 | 6479.738 | 12 | 2 | 0 |
| 持续高频 | 1170 共享 | 12 / 12 | 2.414 | 1364.472 | 2243.101 | 2243.101 | 4 | 2 | 0 |
| 持续高频 | System Realm | 12 / 12 | 0.846 | 6819.309 | 11427.400 | 11427.400 | 11 | 2 | 0 |
| 持续高频 | virtio-gpu virgl | 12 / 12 | 1.872 | 2172.216 | 3758.496 | 3758.496 | 6 | 2 | 0 |

三条路线共 108 笔正式请求均完成数值校验。P95 和 P99 采用最近秩法，在每格 12 样本时都落在最大值。吞吐为从首笔计划到达到最后一笔完成的整段平均值，包含低频组的到达间隔。 [System Realm 逐请求数据](../../../build/lab-runs/gpu-wide-extended-arrival-system-20261124-r1-arrival/backend-result.json) · [1170 逐请求数据](../../../build/lab-runs/gpu-wide-extended-arrival-shared-20261124-r1-arrival/controller.log) · [virgl 逐请求数据](../../../build/lab-runs/gpu-wide-extended-arrival-virtio-20261124-r1-arrival/backend-result.json)

## 固定帧数及图形混跑

独立 ARM64 glmark2 载荷固定 1280×720，使用 `--frame-end finish`。逐帧计时覆盖绘制至帧同步返回，首帧另从场景初始化开始计时。场景结束后才输出逐帧数据。固定帧数组中每 Client 三个场景各 120 帧。混跑组中 Client 0 渲染 900 帧 terrain，Client 1 在 1、7、13、19 s 各收到一个 MobileNetV2 请求，每次 20 个正式推理。以下为 System Realm 整批独占实测。

| 场景 | Client 0／1 帧数 | 首帧 0／1（ms） | 帧时间 P95 0／1（ms） | 超 16.667 ms 帧数 0／1 |
| --- | ---: | ---: | ---: | ---: |
| terrain | 120 / 120 | 2919.677 / 2928.141 | 23.811 / 24.813 | 120 / 120 |
| refract | 120 / 120 | 1458.722 / 1474.233 | 7.863 / 7.700 | 0 / 0 |
| build，VBO 开 | 120 / 120 | 158.586 / 113.539 | 0.698 / 0.719 | 0 / 0 |

双端固定帧数从同时放行至最后输出为 44.713 s。混跑整批用时 39.662 s，图形 P95 为 22.716 ms，900 帧均超过 16.667 ms。四笔 MobileNetV2 从计划到达到完成分别为 25.310、23.742、22.226、20.662 s。按最近秩定义，四笔样本的 P95 等于 25.310 s，仍需在更长的重复轨迹下测尾延迟。 [System Realm 固定帧数和混跑数据](../../../build/lab-runs/gpu-wide-extended-render-system-20261124-r3-render/backend-result.json)

首轮解析器因 `Surface Size` 行末的 `windowed` 后缀退出 1。重试在安装前被 RK 空间预检拒绝。已核查并回收本轮可重建的板端原副本，稀疏化后镜像在控制机实际占用为 542 MiB。第三轮后端退出 0。 [首轮原始串口](../../../build/lab-runs/gpu-wide-extended-render-system-20261124-r1-render/backend-vm-1.log) · [次轮预检](../../../build/lab-runs/gpu-wide-extended-render-system-20261124-r2/result.json) · [磁盘回收](../../../build/lab-maintenance/extended-render-rootfs-reclaim-20261124/result.json) · [通过轮路径和哈希](../../../build/lab-runs/gpu-wide-extended-render-system-20261124-r3-render/rootfs-stage.json)

第三轮及原栈恢复均退出 0。共享和 virtio-gpu 已按同一帧数与计划到达轨迹通过板端验证。每格双值按 Client 0／1 的统一编号排列。 [System Realm 主运行](../../../build/lab-runs/gpu-wide-extended-render-system-20261124-r3/result.json) · [共享实测](../../../build/lab-runs/gpu-wide-extended-render-shared-20261124-r1-fixed-and-mixed/controller.log) · [virtio-gpu 实测](../../../build/lab-runs/gpu-wide-extended-render-virtio-20261124-r1-fixed-and-mixed/backend-result.json)

| 指标 | GPU 共享 1170 | System Realm | virtio-gpu |
| --- | ---: | ---: | ---: |
| 双端固定帧数完成（s） | 27.626 | 44.713 | 14.806 |
| terrain 首帧（ms） | 3463.493 / 3670.164 | 2919.677 / 2928.141 | 1559.378 / 1557.247 |
| refract 首帧（ms） | 1706.292 / 1975.307 | 1458.722 / 1474.233 | 1187.611 / 1201.631 |
| build 首帧（ms） | 209.634 / 119.925 | 158.586 / 113.539 | 143.038 / 114.805 |
| terrain 帧时间 P95（ms） | 68.638 / 102.603 | 23.811 / 24.813 | 109.901 / 94.374 |
| refract 帧时间 P95（ms） | 13.769 / 14.763 | 7.863 / 7.700 | 69.247 / 68.973 |
| build 帧时间 P95（ms） | 3.508 / 0.652 | 0.698 / 0.719 | 62.806 / 62.609 |
| 图形推理混跑全批完成（s） | 30.933 | 39.662 | 33.070 |
| 混跑 terrain 帧时间 P95（ms） | 64.657 | 22.716 | 75.733 |
| 混跑超 16.667 ms 的帧数（共 900） | 900 | 900 | 900 |
| 混跑 MobileNetV2 响应 P95（s） | 5.273 | 25.310 | 9.899 |

全批同时反映场景初始化、不同 Client 的重叠执行和末端等待。逐帧 P95 单独计算各 Client 的 120 或 900 个帧样本。每条路线的混跑推理 P95 基于四笔请求，按最近秩取最大值。virtio-gpu 的混跑渲染确认使用 Mali-G610 上的 virgl，推理使用同一硬件上的 Venus。 [后三条路线的混跑采样窗口](../../../build/lab-runs/gpu-wide-extended-render-virtio-20261124-r1-fixed-and-mixed/memory.jsonl)

## Fence 完成与在途缓冲区

双端各用 476 MiB，同一 ARM64 GLES3 探针，每轮先预热 5 批，再计时 30 批。探针提交每批中所有输出，逐一插入 fence，flush 后等待全部 fence，再读回并核验数值。表中的 P95 是每批从第一笔提交到全部 fence 返回的墙钟，合并两端 60 批样本。三值按 1170 共享、System Realm、virtio-gpu 排列。

| 探针 | 每端在途数 | 每端输出缓冲区（MiB） | 提交至 fence P95（ms） | Guest 最低可用（MiB） | 完成吞吐（输出/s） |
| --- | ---: | ---: | ---: | ---: | ---: |
| GEMM64 | 1 | 0.0625 | 0.649 / 1.018 / 13.831 | 329.7 / 331.1 / 379.7 | 4.299 / 2.144 / 54.733 |
| GEMM128 | 1 | 0.25 | 1.183 / 0.989 / 61.920 | 329.3 / 331.8 / 379.5 | 61.385 / 34.998 / 54.126 |
| GEMM512 | 1 | 4.0 | 21.892 / 15.978 / 77.541 | 307.0 / 311.1 / 364.9 | 10.752 / 5.770 / 8.460 |
| Copy 256×256 | 1 | 1 | 1.401 / 0.715 / 59.365 | 327.4 / 328.2 / 371.6 | 38.093 / 28.920 / 37.715 |
| Copy 256×256 | 4 | 4 | 3.042 / 2.179 / 68.119 | 323.6 / 319.7 / 375.1 | 108.055 / 57.527 / 55.465 |
| Copy 256×256 | 16 | 16 | 16.142 / 5.963 / 78.939 | 310.8 / 308.0 / 374.9 | 144.421 / 76.897 / 61.102 |
| Copy 1920×1080 | 1 | 31.64 | 3.565 / 2.917 / 93.936 | 178.2 / 183.2 / 273.6 | 4.157 / 2.206 / 2.475 |
| Copy 256×256，回到首档 | 1 | 1 | 1.466 / 0.663 / 58.975 | 327.2 / 327.5 / 381.9 | 54.330 / 29.389 / 37.736 |

各后端在已测 16 在途档均通过。31.64 MiB 档只扫了单在途。输出缓冲区大小是探针请求的像素字节，完整 GPU 物理占用还包含对齐、输入、驱动对象和设备侧账目。吞吐按实际放行至应用结果计入装载，GEMM64 是每个后端的首档，含各自的冷启动。每个任务保留分配加上传时间、submit 与 wait 分量、五个 Guest 内存采样点及对应 Host 窗口。 [1170](../../../build/lab-runs/gpu-wide-extended-fence-shared-20261124-r1-fence-pressure/controller.log) · [System Realm](../../../build/lab-runs/gpu-wide-extended-fence-system-20261124-r1-fence/backend-result.json) · [virtio-gpu](../../../build/lab-runs/gpu-wide-extended-fence-virtio-20261124-r1-fence-pressure/backend-result.json) · [计算入口](../../../scripts/analysis/summarize-gpu-fence-pressure.py)

1170 的 `PRIVATE_PHASE phase=2` 与 `PRIVATE_OBSERVER` 计数从两个 Client 的内核日志提取。每端八条 FINISH 计数与八个应用内存时间窗一一匹配，包含预热和应用自己的初始化提交。记录的 FINISH 次数包括再次观察和归还续作，`again` 是驱动返回 EAGAIN 的次数。 [Client 0 串口](../../../build/lab-runs/gpu-wide-extended-fence-shared-20261124-r1-fence-pressure/verified-realm-1.log) · [Client 1 串口](../../../build/lab-runs/gpu-wide-extended-fence-shared-20261124-r1-fence-pressure/verified-realm-2.log)

| 档位 | FINISH 次数 0／1 | EAGAIN 0／1 | Proxy 观察等待 0／1 |
| --- | ---: | ---: | ---: |
| GEMM64 | 36 / 36 | 0 / 0 | 36 / 36 |
| GEMM128 | 36 / 36 | 0 / 0 | 36 / 36 |
| GEMM512 | 421 / 421 | 385 / 385 | 36 / 36 |
| Copy 256×256，1 在途 | 36 / 36 | 0 / 0 | 36 / 36 |
| Copy 256×256，4 在途 | 141 / 141 | 0 / 0 | 141 / 141 |
| Copy 256×256，16 在途 | 563 / 561 | 2 / 0 | 561 / 561 |
| Copy 1920×1080，1 在途 | 311 / 302 | 275 / 266 | 36 / 36 |
| Copy 256×256，回到首档 | 36 / 36 | 0 / 0 | 36 / 36 |

## 完整 720p 图形内存

每端 476 MiB，双端完成全部 33 个场景。Host 最低可用内存按应用下发至最后一端返回的窗口统计。准备与正式渲染分列时，以各并发后端已有的渲染放行标记划分。System Realm 逐端传递设备，将准备与渲染合计列出。Guest 栏取渲染阶段的进程采样。共享与 System Realm 采样间隔为 5 s，virtio-gpu 补采间隔约 1 s。

| 路线 | Client 0／1 分数 | 准备期 Host 最低可用（MiB） | 渲染期 Host 最低可用（MiB） | 整个窗口 Host 最低可用（MiB） | Guest 0／1 最低可用（MiB） |
| --- | ---: | ---: | ---: | ---: | ---: |
| GPU 共享 1170 | 710 / 643 | 2053.1 | 2006.4 | 2006.4 | 168.0 / 167.3 |
| System Realm | 1065 / 1064 | — | — | 2033.5 | 176.1 / 177.2 |
| virtio-gpu | 73 / 73 | 2123.1 | 2040.4 | 2040.4 | 未采 |
| virtio-gpu，Guest 补采 | 71 / 72 | 2083.3 | 2040.4 | 2040.4 | 290.4 / 291.2 |

共享及 System Realm 的每端均为 26 项验证成功、一项已知例外、六项无判据。virgl 每端为 27 项验证成功、六项无判据。Guest 可用量反映 Guest 视角，完整 GPU 物理缓冲区用量在本轮缺少跨后端一致的证据。 [共享](../../../build/lab-runs/gpu-wide-extended-model-peaks-shared-20261124-r1-720p-memory/controller.log) · [System Realm](../../../build/lab-runs/gpu-wide-extended-system-scale-20261124-r1-720p/backend-result.json) · [virtio-gpu](../../../build/lab-runs/gpu-wide-extended-model-peaks-virtio-20261124-r1-720p-memory/backend-result.json) · [统计入口](../../../scripts/analysis/summarize-gpu-graphics-memory.py)

Guest 补采首轮的新增命令回显进入了图形结果检查，运行器退出 1。修复后仅过滤与已下发命令逐字相同的回显，重跑退出 0。两端分别采到 337 点，过程 RSS 峰值约 142.3 MiB。补采与原轮得分均值 73→71.5，差 −1.5 分、−2.05%，两轮温度、启动缓存和新增 Guest 采样带来的差异未拆分。 [首轮失败](../../../build/lab-runs/gpu-wide-extended-guest-720p-virtio-20261124-r1-720p/backend-result.json) · [通过轮](../../../build/lab-runs/gpu-wide-extended-guest-720p-virtio-20261124-r2-720p/backend-result.json)

## 模型内存和回收

双端 MobileNetV2 各计时 200 次，每端 576 MiB。ResNet50 各计时 20 次，每端 768 MiB。模型权重、校验和驱动保持一致，应用增加约 100 ms 间隔的 Guest 内存采样。表内阶段值取列出的应用中最低的 Guest `MemAvailable`。Host 每秒采样一次，由下发统计到该批最后结果。ResNet50 的 System Realm 整批数据取首轮已经完整验收的批次，原运行后续解析失败保留记录。

| 模型与路线 | 完成时间（s） | Host 最低可用（MiB） | Guest 加载／预热／执行／输出／释放最低可用（MiB） |
| --- | ---: | ---: | ---: |
| MobileNetV2 · 1170 共享，两轮 | 22.526 / 20.715 | 2283.6 | 390.6 / 374.0 / 374.0 / 374.0 / 389.1 |
| MobileNetV2 · System Realm，两轮 | 30.559 / 26.795 | 2334.6 | 390.0 / 369.8 / 369.8 / 369.8 / 382.3 |
| MobileNetV2 · virtio-gpu，两轮 | 26.401 / 22.668 | 2349.7 | 397.1 / 397.1 / 396.7 / 397.2 / 398.0 |
| ResNet50 · 1170 共享，两轮 | 144.613 / 152.299 | 1227.4 | 157.4 / 59.0 / 55.4 / 154.9 / 458.5 |
| ResNet50 · System Realm，整批 | 227.034 | 1325.0 | 156.4 / 59.5 / 55.7 / 190.2 / 502.7 |
| ResNet50 · virtio-gpu，两轮 | 167.199 / 163.931 | 907.2 | 351.5 / 554.7 / 565.1 / 565.7 / 565.4 |

Venus 的 ResNet50 Guest 视角余量高于另外两条路线，同一轮 Host 余量低于另外两条路线。观察这两个指标需要同时计入 Host 渲染后端。GPU 物理缓冲区缺少统一的逐对象采集，表内 Guest 和 Host 值分别报告。 [共享模型批次](../../../build/lab-runs/gpu-wide-extended-model-peaks-shared-20261124-r1/parameter-cohort.json) · [virtio 模型批次](../../../build/lab-runs/gpu-wide-extended-model-peaks-virtio-20261124-r1/parameter-cohort.json) · [System Realm ResNet50 文件](../../../build/lab-runs/gpu-wide-extended-model-peaks-system-20261124-r1-resnet50-memory/backend-result.json) · [计算入口](../../../scripts/analysis/summarize-gpu-model-peaks.py)

### System Realm 拆批与轮转

每策略共验证 40 个计时样本。拆批每端四个应用，每个应用重建模型和 GPU 上下文。最后一列取最后一个应用返回至下一批下发前或 VM 退出前的最后一个有 VM 样本。每策略单轮，结果包含执行顺序与缓存状态差异。

| ResNet50 策略 | GPU 租约 | 完成（s） | Host 最低可用（MiB） | Guest 执行期最低可用（MiB） | 应用退出后 Host 最后可用（MiB） |
| --- | ---: | ---: | ---: | ---: | ---: |
| 整批独占 | 2 | 227.034 | 1325.0 | 55.7 | 1324.1 |
| 拆批独占 | 2 | 571.229 | 1280.3 | 61.1 | 1281.7 |
| 每两块轮转 | 4 | 590.210 | 1288.5 | 62.2 | 1290.7 |
| 50 ms 软时间片 | 8 | 564.266 | 1284.6 | 60.6 | 1282.7 |

拆批降低了 Guest 执行阶段的内存压力，在本轮 Host 总口径下未观察到同方向改善。第一次试次在两块轮转途中，因为一条内核随机数初始化消息插入应用计时行而退出 1。试次前两组的完整 40 样本保留在表中。修复串口解析后，两种轮转重新验收并退出 0。重跑所有 Realm 退出后最后一个 Host 可用样本为 3106.0 MiB，约在最后一个仍有 VM 的采样点后 5.55 s，单点用于确定恢复后的读数。 [首次错误位置](../../../build/lab-runs/gpu-wide-extended-model-peaks-system-20261124-r1-resnet50-memory/backend.log) · [轮转重跑](../../../build/lab-runs/gpu-wide-extended-model-rotation-system-20261124-r1-resnet50-memory/backend-result.json) · [栈恢复](../../../build/lab-runs/gpu-wide-extended-model-rotation-system-20261124-r1-restore/stack.json)

MobileNetV2 重复批次的 Host 低点变化为共享 +1.5 MiB、System Realm −7.8 MiB、virtio-gpu +20.0 MiB。两轮 ResNet50 共享及 Venus 分别变化约 −0.5 和 −12.9 MiB。VM 全部退出后，五组可观察到的末次样本约为 3063–3130 MiB。只有 Venus 两组有至少三条足够接近空闲基线的连续样本，首条分别出现在最后存活样本后约 1.09 和 1.10 s。其余退出窗口只有一、两条，保留末次读数。该两轮对照支持报告短时回收行为，长期积累另需长窗口。

## ResNet50 内存预算扫描

每端内存按 768、704、640、576、476 MiB 降档。每档两端各计时 20 次，从两端的 40 个推理样本取单次 P95。已通过的档记录两轮。首次观察到明确的工作负载失败后停止该路线降档。未执行档保持未测。

| 每端预算（MiB） | GPU 共享 1170 | System Realm | virtio-gpu Venus |
| ---: | --- | --- | --- |
| 768 | 通过两轮 | 整批基线通过，原调度实验也通过同预算 | 通过两轮 |
| 704 | 通过两轮 | 首轮通过，第二轮一端在预热发生 `CS_BUS_FAULT`，应用退出 7 | 通过两轮 |
| 640 | 模型加载后在预热时两端发生 Guest OOM，退出 137 | 未测 | 通过两轮 |
| 576 | 未测 | 未测 | 通过两轮 |
| 476 | 未测 | 未测 | 通过两轮 |

| 路线与预算 | 双端完成 1／2（s） | 推理 P95 1／2（ms） | Guest 执行期最低可用（MiB） |
| --- | ---: | ---: | ---: |
| 1170 · 768 MiB | 144.613 / 152.299 | 3127.964 / 3429.175 | 55.4 |
| 1170 · 704 MiB | 149.870 / 159.337 | 3470.651 / 3878.056 | 8.4 |
| System Realm · 768 MiB，采样版基线 | 227.034 | 1827.256 | 55.7 |
| System Realm · 704 MiB，仅通过首轮 | 229.955 | 1930.828 | 18.8 |
| virtio-gpu · 768 MiB | 167.199 / 163.931 | 1919.798 / 1830.314 | 565.1 |
| virtio-gpu · 704 MiB | 167.629 / 164.834 | 1769.232 / 1864.953 | 500.8 |
| virtio-gpu · 640 MiB | 166.533 / 164.791 | 1930.258 / 1842.246 | 439.2 |
| virtio-gpu · 576 MiB | 166.805 / 165.049 | 2041.273 / 1872.170 | 376.4 |
| virtio-gpu · 476 MiB | 166.528 / 164.985 | 1838.118 / 1778.993 | 345.7 |

按本轮通过标准，1170 共享最低为 704 MiB，System Realm 保留 768 MiB，virtio-gpu 通过最低已测的 476 MiB。704 MiB 的 System Realm 总线故障是在内存降档试次观察到的，具体原因未确定。Venus 的 476 MiB 是每端 Guest 容量，Host 侧还有图形渲染服务。该轮保留 Host 回收计数和 Guest 各阶段余量，单独的 Guest 回收停顿未直接计时。 [1170 降档](../../../build/lab-runs/gpu-wide-extended-budget-shared-20261124-r1/parameter-cohort.json) · [1170 的 OOM 原始记录](../../../build/lab-runs/gpu-wide-extended-budget-shared-20261124-r1-resnet50-m640/verified-realm-1.log) · [System Realm 失败串口](../../../build/lab-runs/gpu-wide-extended-budget-system-20261124-r1-resnet50-m704/backend-vm-1.log) · [virtio 降档](../../../build/lab-runs/gpu-wide-extended-budget-virtio-20261124-r1/parameter-cohort.json)

## 证据范围

| 附件项目 | 已归档 | 观测范围 |
| --- | --- | --- |
| 轻重模型错峰 | 三路线各两组角色交换及两轮重模型独跑 | P95 基于两笔轻任务 |
| 图形与推理混跑 | 三路线各 900 帧和四笔轻任务 | P95 基于四笔轻任务 |
| 请求到达率 | 三路线三档共 108 笔正式请求 | 记录与原始数据已齐 |
| 固定帧数 | 三路线双端三个场景各 120 帧 | 数据已齐 |
| Client 数扩展 | 三路线各 1–4 Client，三轮 | 数据和恢复记录已齐 |
| 短长任务完成开销 | 三路线同探针完成短、中、长任务，1170 已对齐 FINISH 及提示等待计数 | 数据已齐 |
| 单位工作量资源开销 | 三路线 GEMM128 每输出 CPU、GPU 频率和温度 | 记录已齐 |
| 空闲和启动内存 | 三路线 1–4 Client 的放行前采样、角色 PSS 和首次出现窗口 | 1170 并发启动的分角色瞬时值受 1 Hz 粒度限制 |
| 模型与图形峰值 | 三路线完整模型和 720p 的 Host 峰值，模型五阶段和渲染期 Guest 采样 | GPU 逐对象物理分配缺少统一观测 |
| 最低稳定内存预算 | 三路线固定负载降档并保留失败证据 | 结果限定已测档位、轮次和本次启动条件 |
| 在途缓冲区压力 | 三路线按缓冲区大小与 1、4、16 在途档执行 | 数据已齐 |
| 拆批、交接与回收 | System Realm 四策略及三路线重复模型组均采到内存 | 部分窗口不足以估计连续回落时间 |

## 收尾与发布

三路线的补测、失败档记录、启动栈恢复与暂存镜像回收均已归档。最后一轮的原启动栈恢复退出 0，实验前后的挂载集合一致，未检测到活动实验进程和 loop 设备。板端只回收了哈希核验通过的三份可重建实验镜像，控制机保留对应配方和冻结输入。 [最终恢复](../../../build/lab-runs/gpu-wide-extended-guest-720p-virtio-20261124-r2-restore/stack.json) · [图形混跑镜像回收](../../../build/lab-runs/gpu-wide-extended-reclaim-render-20261124-r1/rootfs-reclaim.json) · [fence 镜像回收](../../../build/lab-runs/gpu-wide-extended-reclaim-fence-20261124-r1/rootfs-reclaim.json) · [模型镜像回收](../../../build/lab-runs/gpu-wide-extended-reclaim-model-20261124-r1/rootfs-reclaim.json)

结果已归档到新的 Notion 私有草稿。回读核验了 19 张表的 135 行表头及数据和 63 个不同的证据路径。 [Notion 报告](https://app.notion.com/p/422659a3b8cc81aaa4cbd865ce6498a3?pvs=204)


---

## 附：Burst Context 复用（合并自 GPU_BURST_CONTEXT_REUSE_20261120.md）

# GPU 共享在齐发请求下的冷启动与上下文复用

## 三种方案的原始对比

三个 Client 各 1 vCPU、476 MiB。在 CPU 1.8 GHz、GPU 实测 594 MHz 下运行同一 GEMM128 轨迹。每端四个请求，三端合计 12 个请求、66 个完整校验的输出。齐发从所有请求同时到达开始计时。错峰沿用原轨迹，末笔在 55.796 s 到达。每笔响应包含该 Client 的排队、初始化、GPU 执行、读回和校验。整批时间截至最后一个请求返回，VM 启动及实验环境准备在轨迹前完成。[三方实验方法和证据](GPU_THREE_WAY_PARAMETER_RESULTS_20261119.md#三方案齐发与错峰对照)

| 到达方式 | GPU 共享中位数／整批 | 分时直通中位数／整批 | virtio-gpu virgl 中位数／整批 |
| --- | ---: | ---: | ---: |
| 齐发 | 16.807／19.842 s | 49.747／54.785 s | 2.203／3.292 s |
| 错峰 | 1.080／56.873 s | 1.023／56.823 s | 0.519／56.185 s |

齐发时，共享在探针的绘制至完成等待区间花 1.24 ms／输出，virgl 花 18.81 ms／输出，均为逐请求均值的中位数。共享三个 Client 的首笔图形上下文准备各占 13.179–14.933 s。分时直通把这段准备放在各自独占租约内，第三个 Client 约到 30.230 s 才开始首笔。virgl 首笔上下文建立仅 0.524–0.603 s。错峰在齐发之后使用同一组 VM，已带入底层环境预热的影响。[原始逐请求汇总](../../../build/gpu-burst-threeway-20261120/comparison.json)

## 优化设计

- Clockwork（OSDI 2020）把模型加载和推理作为各自可以度量与调度的工作，以已知的执行时间安排资源。NVIDIA Triton 的 Model Warmup 在实例接单前完成延迟初始化，并计入部署就绪时间。两者都说明应分别报告准备时间与服务响应时间。[Clockwork](https://www.usenix.org/conference/osdi20/presentation/gujarati) · [Triton Model Warmup](https://docs.nvidia.com/deeplearning/triton-inference-server/user-guide/docs/user_guide/model_configuration.html#model-warmup)
- 原测试每笔启动一个进程，重新打开 DRM、建立 GBM/EGL、计算 CPU 参考、编译程序、上传两个固定输入、建立输出纹理，随后提交、等待、读回和校验，最后删除对象并关设备。常驻方式由每个 Realm 自己建立一次上述资源，此后按同一请求顺序更新 `bias`、重绘、等待 fence、读回并逐元素核对完整输出。每个 Client 使用独立进程、DRM 文件及上下文，内核照常处理每次实际 GPU 提交和完成。运行结束显式释放 EGL 和 DRM，另计其耗时。[GEMM128 实现](../../../GPU-SFTP/tests/gpu-burst-worker/gemm128-worker.c)
- 历史 16 MiB 诊断曾把开销定位到 `gbm_create_device()` 的 12.842 s。历史的齐发首轮还出现 `crng init done` 紧邻渲染器输出。Linux 的阻塞 `getrandom()` 在 CRNG 就绪前等待。冻结 OpenCCA 兼容层用计数器模拟硬件随机值，该值不能作为可信熵源。本轮使用原始阻塞随机数路径，并用 Realm 内 `strace` 测量等待。[阶段 profiling](../../performance/GPU_SHARED_TASK_LIFECYCLE_PROFILING_20261119.md) · [Linux 随机数实现](../../../Linux-Guest-GPU/drivers/char/random.c#L1388) · [OpenCCA 兼容层](../../../opencca/tf-rmm/lib/opencca/include/opencca.h#L57)

由于基准输入固定，复用输入纹理会省去上传。实际业务如每笔输入不同，仍需要写入每笔的输入，只能直接沿用上下文、着色器与可写缓冲区的复用。运行期保留这些对象会延长它们的存活时间。

## A/B 方法与边界

对照和常驻模式使用同一个 ARM64 可执行文件、冻结的 Client/Proxy 内核、Host/RMM、只读 rootfs 和 3 Client 齐发轨迹。两个模式均从一组新启动的 Realm 开始，首笔初始化保留在请求的计时里。三方原始表使用早期参数探针，因而只用于系统间参考。提速计算以本轮同二进制的对照为分母。

实验目录的 `prepare.py` 从已冻结的三方实验载荷组装三个包。`diagnostic-r3` 用原探针记录每端第一笔请求的 `getrandom` 耗时，`control-r2` 每笔新开本轮实现的进程，`resident-r2` 每端复用一个进程。三个包用原 initrd 的只读挂载入口安装实验程序。使用 `scripts/maintenance/lab-run.py --run-id <编号> -- bash build/gpu-burst-context-20261120/run-one.sh <包名>` 执行。`run-one.sh` 在每轮末尾收集日志，并比对及恢复四个默认运行文件。正式 A/B 独立于带 syscall tracing 的运行。

实验源码位于 `GPU-SFTP/tests/gpu-burst-worker/`。使用 ARM64 GCC 的 `-std=c11 -O2 -Wall -Wextra -Werror` 构建，链接只读工作负载镜像配套的 `libgbm.so.1`、`libEGL.so.1` 和 `libGLESv2.so.2`。未切换板端 Host 启动配置、固件或 GPU Driver。

## 常驻上下文的板端结果

| 指标 | 逐请求新建 | 每 Client 常驻 | 耗时下降 |
| --- | ---: | ---: | ---: |
| 12 笔请求的响应中位数（含队内等待） | 16.778 s | 15.630 s | 6.84% |
| 整批到最后结果 | 19.794 s | 15.932 s | 19.51% |
| 整批含 GPU 上下文释放和程序返回 | 19.794 s | 16.186 s | 18.23% |
| 三个 Client 的首笔上下文耗时范围 | 13.172–14.938 s | 12.987–14.711 s | 首笔仍约 13–15 s |
| 9 笔后续请求从发送到返回的中位数 | 1,098.992 ms | 92.545 ms | 91.58% |
| 9 笔后续请求的进程内耗时中位数 | 856.032 ms | 32.565 ms | 96.20% |
| 绘制至完成等待（逐请求每输出均值的中位数） | 1.324 ms | 1.179 ms | 单轮观测 |
| 校验输出数（每输出 16,384 像素） | 66 | 66 | 全部通过 |

逐请求新建时，后续请求的上下文建立、着色器编译、输入上传与资源销毁中位数分别为 **660.447、69.576、8.797、76.592 ms**。这些中位数分别计算。常驻时这四项集中在每端的初始化和最后释放。三端最后释放的实测程序内耗时为 94.614、38.205、88.167 ms，控制器从发送退出到收到三个退出状态共 253.840 ms。新旧方案均单轮，固定 GEMM 数据复用贡献包含在改善里。历史 virgl 冷批仍为 3.292 s，余下差距集中在首笔准备。

| 改动目的 | 对照版本与分数 → 本轮分数 | 分差及百分比 | 测试条件差异 | run-id、命令、退出码与日志 | 处理 |
| --- | --- | --- | --- | --- | --- |
| 核对冻结共享图形路径 | 1170 → 1170 | 0 分，0.00% | 单 Client、完整 720p，33 场景、校验 26 成功／1 已知失败／6 未知。图形入口使用冻结载荷 | `gpu-burst-context-glmark-control-20261120`，`run-realm-xshm.py --workload glmark --performance --benchmark-only --suite --profiles glmark-720 --session-quota 8`，退出 0。[启动参数](../../../build/lab-runs/gpu-burst-context-glmark-control-20261120/realm-launch.json) · [日志](../../../build/gpu-burst-threeway-20261120/context-glmark-control.log) | 保留冻结 1170 |
| 减少固定 GEMM 齐发中的重复准备 | glmark 分数见上一行。本项测 GEMM | 整批少 3.862 s，降低 19.51% | 同一实验程序分别运行逐笔与常驻模式，均不预热 | `gpu-burst-context-{control,resident}-r2-retry-20261120`，`run-one.sh {control,resident}-r2`，均退出 0。[逐请求对照](../../../build/lab-runs/gpu-burst-context-control-r2-retry-20261120/summary.json) · [常驻结果](../../../build/lab-runs/gpu-burst-context-resident-r2-retry-20261120/summary.json) · [恢复记录](../../../build/lab-runs/gpu-burst-context-resident-r2-retry-20261120/payload-receipt.json) | 保留为固定 GEMM 的应用层实验 |

## 首笔阻塞定位

在每个 Client 的原始探针进程内，先看到非阻塞 `getrandom(..., GRND_NONBLOCK)` 返回 `EAGAIN`，随后的 8 字节阻塞调用一直等到 Guest 日志记录 `crng init done`，此后同进程的随机数调用回到几十微秒。`strace` 使用原始参数格式，只记录调用和时长。首轮上下文耗时仍包含库加载、GBM/EGL 初始化及 tracing 开销。现有证据定位到系统调用，调用者的用户态栈尚未取样。[诊断包运行记录](../../../build/lab-runs/gpu-burst-context-diagnostic-r3-20261120/result.json)

| Client | 首笔上下文总耗时 | 最长一次阻塞 `getrandom()` | 占这次上下文总耗时 |
| --- | ---: | ---: | ---: |
| 1 | 14.686 s | 11.117 s | 75.7% |
| 2 | 13.044 s | 11.280 s | 86.5% |
| 3 | 14.684 s | 11.119 s | 75.7% |

| 诊断轮次 | 结果 |
| --- | --- |
| 首次注入 | 精简 rootfs 缺少 `base64`，Guest 退出 127，外层退出 1。改用 initrd 中原有的只读挂载。[首轮日志](../../../build/gpu-burst-context-20261120/diagnostic.log) |
| 只读挂载初版 | 首次启动命令的 Pi 凭据参数拼接错误，三项均在锁前终止。修正后旧 `strace` 加载时找不到 `librt.so.1`，Guest 退出 127，健康与恢复检查均通过。[重试日志](../../../build/gpu-burst-context-20261120/diagnostic-r2-retry.log) |
| 兼容 `strace` | `gpu-burst-context-diagnostic-r3-20261120`，`run-one.sh diagnostic-r3`，退出 0。三端首笔输出通过校验，四台 Realm 退出 0，Host 健康，冻结载荷哈希复核通过。[原始记录](../../../build/lab-runs/gpu-burst-context-diagnostic-r3-20261120/payload-receipt.json) · [汇总](../../../build/gpu-burst-context-20261120/comparison.json) |

控制机保存了运行输入、原始采样和按请求汇总。RK3588 恢复 CPU 0–3、`pmthor`，无活动实验进程或 loop 设备。该实验原型用于同一 Realm 内固定尺寸、固定输入的 GEMM 请求，生产驱动仍使用冻结版。三方案的常驻或预热条件、动态输入和真实模型上的收益需要另行测量。[板端最终资源](../../../build/lab-runs/gpu-burst-context-diagnostic-r3-20261120/after.json)
