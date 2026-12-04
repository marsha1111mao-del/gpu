# System Realm 分时直通性能对比

本实验以 GPU 1170 为 GPU 共享主版本。图形比较使用完整 1280×720 glmark2，模型使用真实 FP32 权重、每端一个应用工作线程和五次预热。共享、Host Native 和 virtio-gpu 的对照沿用对应历史实验。 [主版本](../../performance/00_ARCHITECTURE_AND_BASELINE.md) · [历史对照](../../performance/GPU_WC_TIMESLICE_4WAY_COMPARISON_20261119.md#双-client-图形与推理性能总表)

## 租约和交接

两台常驻 Client Realm 各自提出带序号的申请。独立 System Realm 保存 FIFO 队列，记录申请者、当前租约和交接阶段。System Realm 发出申请意图，Host 通过对应 Firecracker 的 `GpuAcquire` 执行实际设备附加。调用成功后，System Realm 向申请者发出租约。Client 装载原生 Panthor 并直接使用 Mali-G610，驱动卸载后由 Client 请求归还。System Realm 收到 `GpuRelease` 成功回执后才允许下一笔申请。 [Realm 租约实现](../../../GPU-SFTP/tests/gpu-system-realm/lease-init.c) · [Host 转发和测量](../../../scripts/run/remote-gpu-system-realm.py)

实验复用现有 Firecracker/KVM/RMM 路径完成 MMIO、IRQ 和设备所有权交接。Realm 之间经 Host 转发串口消息，Firecracker API 成功回执纳入租约状态机。每笔租约覆盖整次图形测试或整批推理，切换时运行 Panthor 卸载和初始化。这个实现衡量协作式独占租约，依赖 Host 正确转发消息和回报交接结果。Portal 图 10 的 SMMU 更新和 RMM 设备管理接口属于论文实现。 [Portal 论文](https://mainarke.github.io/assets/papers/sp25_sang.pdf) · [旧交接路径](../../performance/GPU_WC_TIMESLICE_4WAY_COMPARISON_20261119.md#1-从静态直通到分时直通)

旧分时归档包括原适配器、匹配的 Guest 与固件、源代码差异、旧测试记录及部署恢复材料。补充归档包括实际匹配的 Host Image、Firecracker 可执行文件及共用执行辅助程序。两份归档均通过 gzip 和 SHA-256 校验。 [原实现归档校验](../../../build/gpu-system-realm-timeslice-20261124/original-timeslice.sha256) · [Host 和 VMM 备份校验](../../../build/gpu-system-realm-timeslice-20261124/original-timeslice-host-vmm.sha256)

## 测量条件

| 配置 | GPU 共享 1170 | System Realm 分时直通 | virtio-gpu |
| --- | --- | --- | --- |
| 虚拟化与 GPU 路径 | protected hVHE，Proxy Realm 共享 GPU | protected hVHE，Client Panthor 直接使用 GPU，System Realm 排队 | nVHE，Host 渲染后端，图形用 virgl，推理用 Venus |
| 额外服务资源 | Proxy Realm | System Realm 1 vCPU、192 MiB，vCPU 固定 CPU1 | Host 渲染进程及 VMM |
| Client 预算 | 每端 1 vCPU，固定 CPU2、CPU3，图形 476 MiB，MobileNetV2 576 MiB，ResNet50 768 MiB | 同左 | 按历史对应负载预算 |

Host Native 是历史双进程对照。图形 FPS 先在两端取均值，再对其余 31 个场景等权平均。单次推理只统计正式样本。整批墙钟从两端请求同时就绪计至最后一端应用输出，包括等待、交接、模型准备、预热及数值校验。百分比按测量 FPS 除以 Native FPS，或 Native 耗时除以测量耗时计算。 [历史运行参数与原始数据](../../performance/GPU_WC_TIMESLICE_4WAY_COMPARISON_20261119.md)

## 双 Client 对照

| 场景或指标 | 单位 | Host Native（100%） | GPU 共享 1170 | System Realm 整批独占 | System Realm 每两块轮转 | System Realm 50 ms 软时间片 | virtio-gpu |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| glmark2 720p · terrain | FPS | 31 | 18.5（59.7%） | 45.25（145.97%） | 未测 | 未测 | 22（71.0%） |
| glmark2 720p · refract | FPS | 90 | 65.5（72.8%） | 140（155.56%） | 未测 | 未测 | 60.5（67.2%） |
| glmark2 720p · 其余 31 场景 | 平均 FPS | 860.84 | 717.42（83.34%） | 1122.46（130.39%） | 未测 | 未测 | 76.65（8.90%） |
| glmark2 720p · 完整 33 场景，双端完成耗时 | s | 338.949 | 374.608（90.48%） | 719.800（47.09%） | 未测 | 未测 | 351.980（96.30%） |
| MobileNetV2 单次推理均值 | ms | 80.042 | 79.935（100.13%） | 47.678（167.88%） | 48.499（165.04%） | 48.468（165.14%） | 94.381（84.81%） |
| MobileNetV2 整批，每端 200 次 | s | 19.265 | 22.427（85.90%） | 30.338（63.50%） | 45.158（42.66%） | 46.550（41.39%） | 25.156（76.58%） |
| ResNet50 单次推理均值 | ms | 942.978 | 2832.196（33.29%） | 1776.478（53.08%） | 1786.892（52.77%） | 1788.056（52.74%） | 1595.605（59.10%） |
| ResNet50 整批，每端 20 次 | s | 81.541 | 144.407（56.47%） | 227.254（35.88%） | 561.773（14.51%） | 562.204（14.50%） | 157.703（51.71%） |

System Realm 图形沿用原两轮整批独占结果。三个 System Realm 模型策略各执行一轮，权重和每端正式样本数一致。其他三列沿用历史数据。1170 的两项整批耗时在虚拟化方案中最低。System Realm 整批独占的 MobileNetV2 单次均值最低，Venus 的 ResNet50 单次均值最低。 [真实模型调度测量](#真实模型调度测量) · [旧版整批实测](../../../build/lab-runs/gpu-wide-systemrealm-20261124-r2/result.json)

## 720p glmark2

| 轮次 | Client 0 / 1 得分 | terrain FPS | refract FPS | 其余 31 项平均 FPS | 两端完成（s） | 最后一位等待取得设备（s） |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 1061 / 1061 | 45.5 | 140.0 | 1125.34 | 735.318 | 367.654 |
| 2 | 1054 / 1057 | 45.0 | 140.0 | 1119.58 | 704.282 | 352.097 |
| 原两轮均值 | 1058.25 | 45.25 | 140.0 | 1122.46 | 719.800 | 359.876 |
| 调度协议复验，整批独占 | 1062 / 1066 | 45.5 | 140.5 | 1128.32 | 735.400 | 367.787 |

同一组 Realm 连续执行了 Client 0→1→0→1。四次均完成全部 33 个计分场景，验证结果均为 26 成功、1 个已知例外、6 个无判据。实际 GPU 采样统一为 594 MHz。三个 Realm 正常退出，板端内核和运行时资源检查通过。 [阶段命令和退出码](../../../build/lab-runs/gpu-wide-systemrealm-20261124-r2-720p/execution.json) · [四笔租约和场景明细](../../../build/lab-runs/gpu-wide-systemrealm-20261124-r2-720p/backend-result.json) · [文件哈希](../../../build/lab-runs/gpu-wide-systemrealm-20261124-r2-720p/collection.json)

将租约决策移入 System Realm 后，双 Client 完整 720p 均值从历史 Host 控制分时的 1056 到本轮 1058.25（+2.25，+0.21%）。两者使用相同的独占 WC 路径和名义频率。本轮增加 System Realm、串口转发和连续复跑，分差只描述整套条件。相对 1170 的双 Client 历史 675 分，差值为 +383.25（+56.78%）。1170 的单 Client 版本得分来自独立验收。 [历史双 Client 分数](../../performance/GPU_WC_TIMESLICE_4WAY_COMPARISON_20261119.md#双-client-图形与推理性能总表) · [1170 验收](../../performance/00_ARCHITECTURE_AND_BASELINE.md)

四笔租约的 `GpuAcquire` 和 `GpuRelease` 分别平均 9.865 ms 和 8.481 ms。VMM 确认附加到收到 System Realm grant 平均 9.983 ms，Client 请求归还到收到 System Realm 的释放指令平均 14.252 ms。这两个间隔包含串口转发与 Realm 调度。Client 驱动装载和卸载各平均约 38 ms 和 41 ms。整批完成平均 719.800 s，为共享 374.608 s 的 1.92 倍，主要时间花在第二台等待第一台跑完整次应用。 [时间戳和主机采样](../../../build/lab-runs/gpu-wide-systemrealm-20261124-r2-720p/backend-result.json)

## 验收与恢复

| 阶段 | run-id | 退出码 |
| --- | --- | ---: |
| 独占实验 | `gpu-wide-systemrealm-20261124-r2` | 0 |
| 安装匹配的 Host 与 RMM | `gpu-wide-systemrealm-20261124-r2-install` | 0 |
| 双端完整 720p，连续两轮 | `gpu-wide-systemrealm-20261124-r2-720p` | 0 |
| 双端 MobileNetV2 | `gpu-wide-systemrealm-20261124-r2-mobilenetv2` | 0 |
| 双端 ResNet50 | `gpu-wide-systemrealm-20261124-r2-resnet50` | 0 |
| 恢复原启动栈 | `gpu-wide-systemrealm-20261124-r2-restore` | 0 |

三项负载的 36 份原始证据均核对 SHA-256。原 extlinux、SD2 固件、Host 内核、protected 模式、CPU0–3 和 pmthor 已恢复。复核前后挂载集合一致，测试 VM 和 loop 已释放，三个阶段在 RK 暂存的 Image、Firecracker 和 initrd 已回收。最初 `r1` 因 Pi SSH 认证失败停在预约阶段，板端改动始于后续的 `r2`。 [主运行命令与退出码](../../../build/lab-runs/gpu-wide-systemrealm-20261124-r2/result.json) · [恢复记录](../../../build/lab-runs/gpu-wide-systemrealm-20261124-r2-restore/stack.json) · [恢复后资源](../../../build/lab-runs/gpu-wide-systemrealm-20261124-r2/after.json) · [初次预约](../../../build/lab-runs/gpu-wide-systemrealm-20261124-r1/result.json)

## 复验入口

准备命令将新增的 ARM64 静态程序打入原 WC 图形和模型 initrd，校验其中其余条目的内容。板端运行通过同一把 Pi 租约安装、测试和恢复。阶段报告分别保存部署、720p、两个模型和恢复的命令、退出码、串口、租约状态及文件哈希。 [执行入口](../../../scripts/run/run-gpu-system-realm.py) · [实验室执行规则](../../start/AGENT_ENVIRONMENT_AND_TEST_RUNBOOK.md)

```bash
python3 scripts/run/run-gpu-system-realm.py prepare --bundle "$bundle"
python3 scripts/maintenance/lab-run.py --run-id "$run_id" --allow-rk-reboot -- \
  python3 scripts/run/run-gpu-system-realm.py benchmark --bundle "$bundle"
```

其中 `bundle` 指向新的控制机目录，`run_id` 使用未占用的 `gpu-wide-` 前缀标识。

## 按任务和时间轮转

Client 把可独立完成的 GPU 工作组织成有序子任务。每个子任务完成、应用退出后，Client 把完成序号交给 System Realm。System Realm 在收到设备附加回执时开始计算单调时间，并在每个完成边界按如下规则处理。

- 还有对端等待时，达到 `--task-limit` 后让出。达到 `--quantum-ms` 后也可以让出。两项均可启用，任意一项达到即触发轮转。
- 没有等待者时继续持有设备，省去一次 Panthor 卸载、设备归还、再次附加和驱动初始化。
- 应用完成或返回错误时释放设备。让出后由 System Realm 等待释放成功，再把未完成请求排到队尾。重新获得设备时，Client 接着运行下一子任务。

时间参数是协作式软时间片。计时包含驱动初始化，触发点在下一次任务完成。若一个子任务本身运行很久，等待者仍要等到该任务退出及设备释放。每次跨 Realm 交接都会重新初始化 GPU 驱动和上下文，因此当前子任务必须能独立启动并保留所需的应用级进度。 [System Realm 策略与 Client 恢复](../../../GPU-SFTP/tests/gpu-system-realm/lease-init.c) · [Host 交接与证据](../../../scripts/run/remote-gpu-system-realm.py)

```bash
python3 scripts/run/run-gpu-system-realm.py prepare --bundle "$bundle"
python3 scripts/maintenance/lab-run.py --run-id "$run_id" --allow-rk-reboot -- \
  python3 scripts/run/run-gpu-system-realm.py schedule --bundle "$bundle"
```

`schedule` 默认先复验双端完整 720p，再在同一组三个常驻 Realm 对比整批独占、每两任务轮转和 50 ms 软时间片。每端默认提交四个 GEMM128 子任务，每个包含 5 次预热、30 次计时计算及输出校验。可传 `--tasks-per-client` 调整任务数，传 `--task-limit` 或 `--quantum-ms` 选择一组自定义策略。两项中的 `0` 表示禁用对应限制。 [调度复验入口](../../../scripts/run/run-gpu-system-realm.py)

| 策略 | GPU 租约数 | 两端都拿到首个结果（s） | 两端全部完成（s） |
| --- | ---: | ---: | ---: |
| 整批独占 | 2 | 30.507 | 32.495 |
| 每 2 个任务轮转 | 4 | 2.071 | 5.678 |
| 50 ms 软时间片 | 8 | 1.482 | 6.065 |

三组各完成 8 个任务。每两任务轮转的授予顺序为 1→0→1→0，定时组为 1→0→1→0→1→0→1→0，任务序号均连续，三个 Realm 的实例身份保持一致。50 ms 组的六次时间触发都在租约开始后 651–664 ms 才到达完成边界。该组比每两任务轮转早 0.589 s 让两端都拿到首个结果，整批多用 0.387 s。整批独占最先执行，两端各自的首个任务都花了约 14 s。后续任务约为 0.64–0.74 s，故整批独占的实测墙钟与后两组存在明显的首轮启动差异。 [三组原始时间戳和任务结果](../../../build/lab-runs/gpu-wide-systemrealm-scheduling-20261124-r1-scheduler/backend-result.json) · [System Realm 串口决策](../../../build/lab-runs/gpu-wide-systemrealm-scheduling-20261124-r1-scheduler/backend-vm-2.log)

改动目的为在任务完成边界轮转与续跑。完整 720p 的双端平均分从旧协议两轮均值 1058.25 到本轮 1064，变化 +5.75 分、+0.54%。本轮在相同名义配置下测一轮整批独占，授予顺序为 1→0，两端均完成 33 个场景，validation 为 26 成功、1 个已知例外、6 个无判据。保留本轮协议，图形数据用于回归，其中的分差仅描述两次实验。 [720p 复验数据](../../../build/lab-runs/gpu-wide-systemrealm-scheduling-20261124-r1-720p/backend-result.json) · [图形命令和退出码](../../../build/lab-runs/gpu-wide-systemrealm-scheduling-20261124-r1-720p/execution.json) · [调度命令和退出码](../../../build/lab-runs/gpu-wide-systemrealm-scheduling-20261124-r1-scheduler/execution.json)

主运行 `gpu-wide-systemrealm-scheduling-20261124-r1` 退出 0。两阶段共 24 份证据通过哈希校验，实际 GPU 频率采样为 594 MHz。每一笔新设备申请均晚于上一笔归还成功，两个阶段的 VM 全部正常退出。原 SD2 固件和 Host 配置已恢复，板端暂存载荷已清除，前后挂载集合一致。 [主运行](../../../build/lab-runs/gpu-wide-systemrealm-scheduling-20261124-r1/result.json) · [原栈恢复](../../../build/lab-runs/gpu-wide-systemrealm-scheduling-20261124-r1-restore/stack.json) · [板端资源](../../../build/lab-runs/gpu-wide-systemrealm-scheduling-20261124-r1/after.json)

## 真实模型调度测量

在同一组三个常驻 Realm 上，为每个模型依次执行四组。整批独占每端启动一次模型。拆批独占、每两块轮转和 50 ms 软时间片均使用四个独立子任务，每块为 MobileNetV2 50 次或 ResNet50 5 次，共计每端正式推理 200 次或 20 次。四组均为每端一个工作线程及五次预热，拆批时预热集中于首块。各子任务重新建立模型运行状态，校验全部 1000 项输出。拆批独占仅发生两笔设备租约，可用来衡量应用拆批与设备轮转各自的影响。 [调度测量入口](../../../scripts/run/run-gpu-system-realm.py)

整批时间从两端放行计至最后一端返回应用结果。首块等待以较晚拿到首个完整子任务结果的 Client 为准。该指标用于比较相同拆批方式的三组。单次推理取两个 Client 的全部正式样本均值，加载、预热和排队落在整批时间中。50 ms 由 System Realm 计时，到期后等模型子任务完成再交接。

```bash
python3 scripts/run/run-gpu-system-realm.py prepare-ml --bundle "$bundle"
python3 scripts/maintenance/lab-run.py --run-id "$run_id" --allow-rk-reboot -- \
  python3 scripts/run/run-gpu-system-realm.py ml-schedule --bundle "$bundle"
```

| 模型 | 策略 | GPU 租约数 | 单次推理（ms） | 两端都拿到首个子任务结果（s） | 整批完成（s） | GPU 模型加载累计（s） |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| MobileNetV2 | 整批独占 | 2 | 47.678 | 30.338 | 30.338 | 6.339 |
| MobileNetV2 | 拆批独占 | 2 | 48.504 | 28.337 | 44.958 | 20.729 |
| MobileNetV2 | 每两块轮转 | 4 | 48.499 | 17.201 | 45.158 | 20.679 |
| MobileNetV2 | 50 ms 软时间片 | 8 | 48.468 | 11.673 | 46.550 | 20.654 |
| ResNet50 | 整批独占 | 2 | 1776.478 | 227.254 | 227.254 | 121.142 |
| ResNet50 | 拆批独占 | 2 | 1782.896 | 366.179 | 569.756 | 454.379 |
| ResNet50 | 每两块轮转 | 4 | 1786.892 | 221.622 | 561.773 | 453.533 |
| ResNet50 | 50 ms 软时间片 | 8 | 1788.056 | 153.881 | 562.204 | 453.491 |

在相同拆批条件下，50 ms 组让两端拿到首个子任务结果的时间分别缩短 58.8% 和 58.0%。实际让出发生在租约开始后 MobileNetV2 的 5.514–5.776 s 和 ResNet50 的 67.821–76.895 s。两种轮转的单次推理均值接近。ResNet50 拆批独占累计加载比整批独占多 333.237 s，两组都只有两笔设备租约。四组按固定顺序各跑一轮，单轮差异无法估计重复运行的波动。 [MobileNetV2 样本和租约](../../../build/lab-runs/gpu-wide-systemrealm-ml-scheduling-20261124-r1-mobilenetv2/backend-result.json) · [ResNet50 样本和租约](../../../build/lab-runs/gpu-wide-systemrealm-ml-scheduling-20261124-r1-resnet50/backend-result.json)

主运行 `gpu-wide-systemrealm-ml-scheduling-20261124-r1`、两项模型和恢复阶段均退出 0。24 份板端证据通过哈希校验，GPU 实际采样为 594 MHz，原 Host 和 SD2 固件已恢复，测试载荷已回收。完整 720p 沿用原整批独占记录，本轮仅扩展模型测试。 [主运行命令](../../../build/lab-runs/gpu-wide-systemrealm-ml-scheduling-20261124-r1/result.json) · [MobileNetV2 执行记录](../../../build/lab-runs/gpu-wide-systemrealm-ml-scheduling-20261124-r1-mobilenetv2/execution.json) · [ResNet50 执行记录](../../../build/lab-runs/gpu-wide-systemrealm-ml-scheduling-20261124-r1-resnet50/execution.json) · [恢复记录](../../../build/lab-runs/gpu-wide-systemrealm-ml-scheduling-20261124-r1-restore/stack.json)

## 控制协议 2 重构（2026-11-27，状态保留交接尚未实现）

当前源码将附加设备、驱动恢复就绪和时间片运行分为独立阶段。`acquired` 进入 RESTORING，Client 完成驱动装载后上报 DRIVER_READY，System Realm 收到 `ready` 才进入 OWNED、启动单调时钟和 timerfd。Client 收到 `start` 后启动工作负载。独立 EXPIRE 事件记录到期时刻及随后完成边界的超限量。没有等待者时继续持有设备，等待者到达后处理已到期状态。下一端的授予仍依赖旧端释放成功回执。

到期后进入 DRAINING，现有 Client 在当前工作负载完成后归还设备。结果明确记录 `preemption=completed-workload-boundary` 和 `preserves_application_gpu_context=false`。GPU 队列暂停、冻结后续 DRM 提交、模型进程持续运行及 BO 跨交接保留尚未贯通。10 ms 到期事件不能证明物理 GPU 已在 10 ms 停止。

新 `timeslice` 入口只扫描时间参数，默认 Q=10、50、100 ms，各组任务数相同，任务数轮转限制关闭。原 `schedule` 等入口继续服务历史任务配额对照。协议版本保存在 bundle manifest，旧 bundle 在安装测试栈前拒绝，需重新 prepare。

```bash
python3 scripts/run/run-gpu-system-realm.py prepare --bundle build/system-realm-deadline/payload
python3 scripts/maintenance/lab-run.py --run-id gpu-wide-systemrealm-deadline-example --allow-rk-reboot -- \
  python3 scripts/run/run-gpu-system-realm.py timeslice \
  --bundle build/system-realm-deadline/payload --time-slices-ms 10 50 100
```

上述硬件命令为复验入口，本轮未执行。Host 记录阶段接收时刻、Acquire/Release API 时长、驱动恢复区间、排空至归还的观察区间和相邻租约的应用级间隔。`gpu_execution_gap_ns`、`check_ns`、`reset_ns` 为 null，表示缺少底层埋点。应用工作开始及串口接收时间不能充当 GPU 首次执行时间。

现有后端仍为 `driver-reload-reset`。`GpuRelease` 拆除 IRQ 后，通过 KVM/RMM 执行两阶段 native retirement。RMM 撤销访问并完成 reset 后，Host 才丢弃旧会话页引用。pmthor 的单一 GPU session 也将活跃 VM 与该会话绑定。每 K 次检查、每 R 次 reset 所需的独立底层操作尚不存在，本轮保留这些释放条件。

完成状态保留还需要以下实质改动。

- Guest 驱动提供能返回成功或失败的暂停／恢复，冻结新提交、保存 CSG 状态、暂停 watchdog，并恢复原 fence。现有 `panthor_sched_suspend()` 返回 void，超时可升级为终止队列，不能直接用作保存上下文的证明。
- Host/KVM 将每 Realm 的暂停 DMA session 与当前硬件 owner 分离，暂停期间保留 backing 引用，退出时继续执行可信撤销和退休。
- RMM 保存每个暂停 owner 的上下文、映射及绑定代次，分别核验停止、授权撤销和下一端恢复。现有 native retirement 会退休旧租约，需要新的暂停状态和恢复入口。
- 两端原生 Panthor 各自管理全局固件状态，需验证 reset 后完整恢复或固件上下文切换。这些路径验证完成后才能测量独立的 reset 周期。

离线验证使用实际 C 程序、Linux timerfd 和 Host 控制函数。8 项状态机用例覆盖三种时间片、恢复时间排除、无等待者、释放确认、错误及完成优先级、错误 owner 与提前 checkpoint 拒绝。Host 协调集成验证四笔交替租约与阶段记录，Client 工作负载和 GPU API 回执为替身。ARM64 静态程序及三种 initrd 已构建，打包内容逐项校验通过。首次集成测试误要求无等待者的最后一笔租约也产生轮转事件，修正测试预期后通过，失败记录保留。

改动目的｜独立软到期、恢复就绪计时和交接阶段记录｜历史完整 720p 双端均值 1064 → 本轮未测｜分差及百分比未测｜控制协议变化，本轮仅离线测试与 ARM64 打包，硬件正确性和性能尚未验证｜最终命令为 `python3 scripts/check/check-system-realm-deadline.py --out build/system-realm-deadline-refactor-20261127/protocol-test-final` 与 `python3 scripts/check/check-system-realm-runner.py --out build/system-realm-deadline-refactor-20261127/runner-test-final`，均退出 0；来源及打包见同目录 `payload-final/manifest.json`｜保留为待硬件验证的控制层重构，完整状态保留交接待实现。
