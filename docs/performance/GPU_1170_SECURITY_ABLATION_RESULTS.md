# GPU 1170 安全机制消融实验结果（2026-12-02）

> **正式主矩阵完成，外层 rc=0，离线证据审计 8/8 PASS，冻结 Host 已恢复。**
> 主口径始终保持 `clear_reused_bo=1`。最终单端 720p **1192 分**，
> C09 两区组中位数 **61.692209 s**，双端 1080p **587.5 分**。
> Host Native 与冻结 1170 未重跑，引用既有五区组中位数。

## 正式结果

| 方案 | 单 Client 720p score ↑ | C09 热批 s ↓ | C01 热批 s ↓ | C03 热批 s ↓ | G01 双 Client 1080p 平均 score ↑ |
| --- | ---: | ---: | ---: | ---: | ---: |
| Host Native，历史冻结 | 未引用同口径值 | 207.188 | 16.029 | 19.210 | 597.5 |
| **1170 Normal-VM KVM，复用清零=1，正式主口径** | **1192** | **61.692209** | **16.021713** | **13.434740** | **587.5**（591 / 584） |
| Normal-VM KVM，复用清零=0，仅附加对照 | NOT_RUN | 33.502694 | NOT_RUN | NOT_RUN | NOT_RUN |
| v2 RMM Checks-Only，已留档 | 1177（单轮准入） | 126.797321 | NOT_RUN | NOT_RUN | NOT_RUN |
| Frozen 1170，完整机密共享 | 1170 | 128.413 | 16.568 | 54.407 | 515.5 |

新候选 C09 为两个区组中位数；其余主项各一个完整区组，不冒充五区组中位数。
720p 比冻结单端提升 **1.88%**；G01 比冻结双端 1080p 提升 **13.97%**，
相对 Native 的平均 score 差 **-1.67%**。图形按标准时长评分，禁止由套件墙钟
推导等工作量吞吐。未执行的可选扩展为 C02、C04、D01。

最终运行统一 run-id：`normal-kvm-formal-final-v3-20261202`。
下表的子项是该 run-id 下的独立试次目录，负载退出码均为 0：

| 子项 | 每端预热 / 正式工作量 | 热批墙钟 s | C0 均值 / P50 / P95 ms | C1 均值 / P50 / P95 ms | 判定 |
| --- | --- | ---: | --- | --- | --- |
| `C09-qual` | 5 / 2，清零=1 | 0.140554 | 64.012 / 62.805 / 65.219 | 64.197 / 62.547 / 65.846 | PASS，正式矩阵前资格测试 |
| `720p-b1` | 800×600 validation；1280×720 完整 33 场景 | 339.701680 | score 1192 | 不适用 | PASS，26/1/6 |
| `C09-b1` | 5 / 1000，清零=1 | 61.471170 | 61.453 / 61.422 / 61.831 | 61.454 / 61.419 / 61.889 | PASS |
| `C09-b2` | 5 / 1000，清零=1 | 61.913248 | 61.895 / 61.797 / 62.260 | 61.896 / 61.794 / 62.314 | PASS |
| `C01-b1` | 5 / 200，清零=1 | 16.021713 | 79.877 / 79.955 / 80.707 | 79.994 / 80.001 / 80.672 | PASS |
| `C03-b1` | 5 / 20，清零=1 | 13.434740 | 668.959 / 669.092 / 669.519 | 670.702 / 669.279 / 672.256 | PASS |
| `G01-b1` | 每端独立 validation；1920×1080 各 33 场景 | 341.129872 | score 591 | score 584 | PASS，两端各 26/1/6 |
| `C09-no-clear-b1` | 5 / 1000，清零=0 | 33.502694 | 33.466 / 33.444 / 33.659 | 33.467 / 33.430 / 33.744 | PASS，仅附加对照 |

热批从两端均预热 READY 后由 Host 共同放行，至最后一端完成并验证结果的 DONE；
批量样本打印、对象销毁、VM 退出在该窗口之后。模型吞吐按总输出 / 同一热批墙钟
计算：C09 主口径 **32.419 输出/s**，C01 **24.966**，C03 **2.977**。
单端 P95 分别计算，不把两端 P95 平均成一个分位数。

所有模型均精确匹配冻结 CPU 参考 digest，并对真实 GPU 全元素输出和分类 top1
执行既有数值容差校验；这不是数据集准确率测试，也不声称 GPU 输出逐位等于 CPU。
六个冻结 digest 为 C09 `ef6213176161d602` / `f9d3f2deca7492a7`，
C01 `0fcac7b56be82850` / `72f095d4f68c9497`，
C03 `8ebc2dfdbddf3d3c` / `7adf4bad1f2eaedf`。
正式 GPU worker 读取参考文件（`generated=0`）；参考文件准备发生在热批之外。
遇到 `vkCreateDevice`、VM_BIND、fence 或 Mesa 错误时，即使 worker 打印数值 PASS，
也会拒收，避免 CPU 回落被误判为 GPU 成功。

## 固定条件、实现与证据

固定候选来自 `build/gpu-1170-normal-kvm-20261202/run-inputs/formal-final-v3/`，
其中 runner 与镜像只读，清单为 `sha256.json`。最终运行期间未修改输入。

| 条件 | 正式设置 |
| --- | --- |
| 内存 | Proxy 308 MiB；单端 720p Client 452 MiB；G01 每端 476 MiB；C09/C01 每端 576 MiB；C03 每端 768 MiB |
| 共享控制区 | 每端 2049 页；Proxy `cma=36M`，Client `cma=0`；不从固定共享池分配数据 BO |
| CPU / GPU | CPU 1800 MHz；GPU 请求 600 MHz，前后实读 594 MHz |
| 绑核 | Proxy/C0/C1 的 vCPU 分别在 CPU1/2/3；各 VMM 非 vCPU 线程在 CPU0 |
| 工作负载 | FP32、单应用线程；图形 validation 800×600 / 1 FBO，评分 3 FBO、`--frame-end finish` |
| 日志与统计 | 无 earlycon，`quiet loglevel=3`；`PROFILE=0`；Client BO/阶段/RPC 与 Proxy submit/IRQ/RPC 参数均实读为 N |

新 BO 使用普通 Client Guest RAM，初次零填充后维护 WB 别名，用户映射为 WC。
复用 BO 通过持久 WC `vmap` 做整块 `memset_io` + `wmb`，避免旧实现 WB 清零后
逐页 clean/invalidate 的冗余开销；释放时先 `vunmap` 再释放页面。
**免清零对照另快 45.69% 的部分不计入安全成本**：它改变了同文件 BO 复用的
零填充语义，新分配页仍保持零填充。

KVM 仅提供 HVC65 的控制页共享/vIRQ 与 HVC67 的跨 VM GPA→HPA/PFN 固定。
HVC67 在 Client 的 mm 中执行 remote GUP，页引用交给 Proxy 的 pmthor session。
GPU 页表、CSG/ring、原生调度和硬件中断处理均在 Proxy Panthor；Client 使用
本地 drm_syncobj/dma_fence。VM_BIND 单次发布 GPA 列表，GROUP_SUBMIT 返回后由
原生 scheduler fence 聚合完成，发布共享 cookie/status 并 xshm NOTIFY。
没有 SYNCOBJ_WAIT 轮询 RPC，没有 Proxy 数据 BO 池或 Proxy IPA 镜像表。
已删除废弃 Proxy RMM IRQ observation worker。

最终 Client Image SHA256：`edf4893943437df7a38bfc251a8738398d8a778fae95a222b562253d47fbfd0e`；
Proxy：`c1f2e3d0b43cd89849a035027ea64e980258faeccdc6dfcb2723de0b7ff763cc`；
候选 Host：`ed232b890378f894015ffc3a68e9575620a0ee992551bdfc5285667c6cbebde9`。
Guest/Host 源码归档为隔离目录 `run-inputs/final-source.tar.gz`，已通过 gzip 校验，
SHA256 `bdace670534affeb2482e0f16565f66ea7b0b58eeaf8a3fe362151353511c9ce`。
Guest 构建使用现有 GCC 15.2 ARM64 工具链与匹配固件目录；Host 保持
`LOCALVERSION=-opencca-pmthor-opp3`，部署回执确认配置差异为空。

执行命令（仓库根目录；凭据通过私有环境提供）：

```sh
TASK_INPUTS="$PWD/build/gpu-1170-normal-kvm-20261202/run-inputs/formal-final-v3" \
QUAL_FIRST=1 python3 scripts/maintenance/lab-run.py --allow-rk-reboot \
  --run-id normal-kvm-formal-final-v3-20261202 -- \
  bash build/gpu-1170-normal-kvm-20261202/run-inputs/formal-final-v3/formal-cycle.sh

python3 build/gpu-1170-normal-kvm-20261202/audit-formal-results.py \
  --experiment build/gpu-1170-normal-kvm-20261202 \
  --inputs build/gpu-1170-normal-kvm-20261202/run-inputs/formal-final-v3 \
  --run-id normal-kvm-formal-final-v3-20261202
```

两条命令均 rc=0。各模型实际命令为冻结 Guest runner 中的
`/root/dual-model-bench /root/normal-model.param /root/normal-model.bin 5 <正式次数>`；
各端真实 worker rc=0，图形负载 rc=0。完成后 VMM 由本轮清理发送 SIGTERM，
其进程 rc=-15 单列保留，不冒充 VMM 自然退出 0。

本地证据均在 `build/gpu-1170-normal-kvm-20261202/`：

- `logs/board-evidence/normal-kvm-formal-final-v3-20261202/`：`matrix.json`、各子项 `summary.json`、Firecracker 配置、Client/Proxy 原始日志、逐次样本 JSON、参考生成记录及 Host dmesg。
- `logs/normal-kvm-formal-final-v3-20261202-audit.json`：8/8 PASS，重算样本分位数、校验参考/输入哈希、配额/绑核/频率/统计参数、真实退出码、Client/Proxy/Host 健康与恢复。
- `logs/formal-final-comparison.json`：由原始结果和精确历史中位数生成的数值拆解。
- `logs/formal-final-v3-cycle.log`：完整外层执行输出；`build/lab-runs/normal-kvm-formal-final-v3-20261202/result.json`：独占执行命令及 rc=0。
- `logs/historical-baselines.csv`：40 个历史 Native/1170 核心试次的 run-id、原始返回码和已接受结果 SHA256；来自 `build/gpu-dual-expanded-20261127/core-formal-audit-v1/trial-index.csv`，没有重新执行硬件基线。

历史五区组值见 [当前结果](04_CURRENT_RESULTS_AND_MEMORY.md)；G01 的来源还包括
`build/gpu-dual-expanded-20261127/G01-accounted-formal-results/summary.json`。
v2 两个正式 C09 run-id、命令入口、退出码和留档路径保留在本文后部。

## 三层开销拆解

令 N 为 Native，V 为同零填充语义的普通 VM，R 为完整 1170，C 为 v2 Checks-Only。
计算热批使用秒，正差表示变慢；百分比分母在列标题中明确。

| 负载 | 纯共享实现与 Native 差 `(V-N)/N` | 机密架构总差 `R-V` | 相对普通 VM 增量 `(R-V)/V` | 去安全后相对完整 1170 节省 |
| --- | ---: | ---: | ---: | ---: |
| C09 | -145.495732 s / -70.22% | 66.720786 s | +108.15% | 51.96% |
| C01 | -0.007304 s / -0.046%（基本齐平） | 0.546052 s | +3.41% | 3.30% |
| C03 | -5.775291 s / -30.06% | 40.972219 s | +304.97% | 75.31% |

C09 可继续作三项算术拆解：

- 所选 RMM 防御性检查/擦除差 `R-C` = **1.615674 s**，占完整 1170 热批 **1.258%**。
- 剩余架构与实现差 `C-V` = **65.105112 s**。
- 二者合计 `R-V` = **66.720786 s**；所选检查占这一差值 **2.42%**，其余约 **97.58%**。

因此，这一 C09 对照支持“选定防御性检查只占小部分，结构性路径占主要差值”。
它不支持把全部 RMM 检查都归到 2.42%，也不能把 C01/C03 的差值套用这一比例，
因为这些负载没有对应的 v2 正式测量。G01 独立按 score 报告：完整 1170 比普通 VM
低 **12.26%**，不把 score 倒数伪装成可加的 GPU 时间。

这些是**同语义、不同实现的系统对照估计**：V 同时使用原生 Panthor、HPA 批量建表、
同文件 BO/HPA 元数据复用和 WC 清零优化。负的 `(V-N)` 反映系统实现差异，
不代表 VM exit 有负成本；`C-V` 也包含实现优化，不能全部宣称为安全指令耗时。
历史基线五区组，新候选 C09 两区组、其他各一组，不给出未经支持的统计显著性。
CCA 内存加密/GPT/IOMMU 等仍属平台前提，本板测试不测量其生产硬件成本。

## 失败、未执行项与恢复

所有失败均保留原日志，不以之后的 PASS 覆盖。以下 run-id 省略共同日期后缀
`-20261202`，各项外层 rc=1，完整命令/退出码见 `build/lab-runs/<run-id>/result.json`：

| run-id 前缀 | 失败或停止原因 |
| --- | --- |
| `normal-kvm-formal-protocol-qual-v1` | 冻结时丢失 Firecracker 可执行位，启动 126；未执行 GPU。恢复已成功，附加健康脚本误读根分区 `/boot` 的错误也保留，后续改为只读挂载真实 SD kernel 分区核验。 |
| `normal-kvm-formal-protocol-qual-v2`、`normal-kvm-formal-matrix-v4` | 错误使用旧 Proxy runtime，VM_BIND 超时和 Mesa 设备创建失败；CPU 回落结果被拒收。启动等待由 2 秒改 8 秒仍不能修复镜像不匹配，最终以配套构建镜像解决。 |
| `normal-kvm-formal-matrix-v3` | 模型日志被整体重定向，READY 不可见，主动停止本轮 VM并恢复。 |
| `normal-kvm-formal-matrix-v5` | 精简 rootfs 缺 head / sed 所需 libacl，图形结果解析不可靠，主动停止；C09 qual 已通过。 |
| `normal-kvm-formal-matrix-v6` | 预检磁盘不足 4 GiB，未部署/未采样；仅回收已有控制机备份的重复 Host 上传文件后再运行。 |
| `normal-kvm-formal-matrix-v6-r2` | 33 场景实际得 1185，score 行尾空格导致解析失败；该运行不计正式 PASS。 |
| `normal-kvm-formal-final-v1` | 精简 rootfs 缺 mkfifo；修为普通管道加退出码文件，主动停止并恢复。 |
| `normal-kvm-formal-final-v2` | GPU qual 通过，Proxy 未挂载 sysfs 导致统计参数验证失败；补挂载后最终运行通过。 |

`normal-kvm-formal-matrix-v7-20261202` 曾完整通过且外层 rc=0，720p1185、
C09 中位数61.848949 s、C01 15.992134 s、C03 13.487418 s、G01 588、
免清零 C09 33.592194 s。因保留旧阶段统计且未收集 Proxy dmesg，仅作诊断矩阵，
不混入最终主表。完整尝试清单还见隔离目录 `logs/formal-attempts.json`。

最终恢复 run-id：`normal-kvm-formal-final-v3-20261202-restore`，恢复/健康检查 rc=0。
`logs/normal-kvm-formal-final-v3-20261202-restore-health.json` 核验：
SD Image SHA256 **`f79105ad2809859801a39a1dd3f9db9768c41e6b8e8f4d129e78e60f8d90fbb1`**，
内核 `6.12.0-opencca-pmthor-opp3`，驱动 `pmthor`，CPU0-3，RME capability=1，
残留 VM 空列表。部署回执与完整 SD kernel 分区备份在 `build/host-runs/<run-id>/`。
本轮未刷写 TF-A/RMM/U-Boot，冻结 1170 源码与归档未改动。

诚实边界：Host pmthor **仅在设备 open/close/回收生命周期执行既有 RMM quiesce**，
按用户批准保留；普通 VM GPU 工作负载热路径不经 RMM/EL3。最终源码仍沿用部分
`realm_gpu` 等兼容接口名称，不表示依赖 Realm 执行。未声称完整生命周期零安全调用。

文档收口时将两份新报告链接回 [性能中心](README.md) 与
[当前结果索引](04_CURRENT_RESULTS_AND_MEMORY.md#2026-12-02-安全机制消融索引)。
控制机废弃的旧 normal-VM 与 v1 消融目录已清理，历史日志/源码差异分别保存在
`build/gpu-1170-normal-kvm-20261202/archives/retired-normal-vm/` 与
`build/gpu-ablation-no-sec-v2-20261202/archives/retired-v1/`；
清理清单、逐文件哈希及本机占用检查见前者的 `cleanup-receipt.json`。
两个废弃目录已移除，必要证据归档校验通过后，控制机净释放约 **7.17 GiB**；
旧原型的两个专属 Git worktree 登记同时移除，冻结 1170 共享元数据保持完整。
本次收口**未改运行代码，无新增性能测量，未连接板子**。

## RMM v2 与早期迁移的历史记录

以下状态描述对应记录当时，当前正式结果以上文为准。

## 一、隔离副本与构建

- 隔离目录：`build/gpu-ablation-no-sec-v2-20261202/`（RMM 源码、构建、FIT 重打包、payload）。
- 源码基线：冻结 `1170` 的 `phase2/rmm-arm64-r1/source`（干净复制，未继承上轮 v1 的 `-Og` 与 S5=0 问题）。
- 构建参数与 `1170` 完全一致：`CROSS_COMPILE=aarch64-linux-gnu-`、`RMM_CONFIG=rk3588_defcfg`、`LOG_LEVEL=50`、`RSI_LOG_LEVEL=0`、`CMAKE_BUILD_TYPE=Debug`、`CMAKE_C_FLAGS_DEBUG=-O2 -fno-omit-frame-pointer -g`、`ENABLE_OPENCCA_PERF=1`。
- FIT：按 `1170` 原位 `data-offset/data-size` 替换 `rmm-1`/`rmm-2`；LOAD0 `0x93000` 零填充到 `0x94000`，LOAD1 `0x2da0` 不变；`check-rmm-firmware.py` 与 `check-firmware-layout.py` 均 PASS。

## 二、消融开关与保留功能

| 开关 | 状态 | 关闭的安全逻辑 | 保留的功能 |
| --- | --- | --- | --- |
| S1 命令流扫描 | 开 | `gpu_private_task_scan_commands` 的逐页 PTE 与逐指令 opcode 校验 | 命令流 staging、wrapper 构造、固件发布 |
| S2 页擦除 | 开 | `bo_destroy` 中 `clear_page` 残留数据擦除 | `restore_page`/`unpin_control_page` 的 CPU 可见性恢复 |
| S3 IRQ 证据链 | 开（修正） | `opencca_gpu_irq_sync` 的 `ogi_consumer_healthy` | `drain()`、epoch 路由、claim 的 epoch 检查（功能必需） |
| S4 身份/代次复核 | 开 | `mapping_epoch` 冗余比较、`bo->owner/service` 重检 | RSI 调用者身份、service 绑定、context 状态 |
| S5 映射事务 RESERVE | 开（修正） | RESERVE 阶段逐页归属校验与 rollback journal | RESERVE 的 `walk()` 表分配、APPLY 写 PTE、COMMIT barrier |
| S6 task_cache 全表扫描 | **关** | 未启用 | 保留 cache handoff、lease 与 C4 queue-publication 快路径 |
| S7 task_hold 逐页 walk | 开 | admission 阶段逐页 PTE/ownership walk | context 状态检查、`task_refs` 计数 |
| S8 mapping_check 逐页比较 | 开 | `gpu_private_mapping_check` 的逐页 PTE/ownership 比较 | 返回 extent 与 mapping epoch |

## 三、关键耦合发现（本轮修正）

1. **S5 不能跳过 RESERVE 阶段**：Client 的 `realm_gpu_context_map()` 硬编码 `MAP_BEGIN -> batches 次 RESERVE -> batches 次 APPLY -> COMMIT -> DONE` 的序列，并严格校验 `result[3]` 的 phase。若 RMM 直接从 APPLY 开始，Client 立即 `-EPROTO`（实测 `PRIVATE_BIND_ERROR stage=map-transaction ret=-71`）。因此 S5 只删 RESERVE 的逐页校验与 journal，保留 `walk()` 表分配和三阶段协议。要彻底删掉三阶段事务，必须同步改 Client 为单步 map 或新增 RSI。
2. **S6 与 C4 快路径耦合**：`task_cache` 的全页表扫描/lease 同时是 C4 queue-publication 快路径的触发条件。直接短路后 compute 数值仍 PASS，但 runner 的 `queue_publication_status` 计数器不前进，报 `Queue notification inactive or counter regressed`。这既省不了多少（compact-v4 实测 `TASK_READY_LAUNCH` 仅占热批 0.4%–0.6%），又会禁用性能快路径，因此 S6 不进入最终设计。要干净删除，需要把 C4 快路径与安全 handoff 解耦后重新实现。
3. **S3 的 claim epoch 是功能路由**：`opencca_gpu_irq_claim` 的 `consumer.bindings[csg].epoch != epoch` 检查参与事件路由；跳过它会导致 FINISH 状态机 `-16`（`GPU_PRIVATE_STATE`）。最终只删 `ogi_consumer_healthy`，保留 claim epoch。

## 四、基础测试证据（非正式性能结论）

| 测试 | run-id | 结果 | 证据 |
| --- | --- | --- | --- |
| 2-Client compute 冒烟 | `ablation-v2-s78-compute-20261202-084736` | PASS，VM `[0,0,0]`，无 GPU fault/OOM/内核异常 | `build/lab-runs/<run-id>/`、RK `log/realm-xshm/<run-id>/` |
| 720p glmark 单 Client | `ablation-v2-s78-720-20261202-085058` | score **1177**，`glmark_720_gate=PASS`（≥1000），queue publication witness PASS，VM `[0,0]` | `build/lab-runs/<run-id>/`、`shared-summary.json` |
| C09 qual 2-Client | `ablation-v2-s78-c09qual-r2-20261202-090133` | PASS，`hot_wall=0.263214s`，C0 P95 `129.832ms` / C1 P95 `129.222ms`，两端参考 digest PASS | `build/lab-runs/<run-id>/shared-summary.json` |
| 冻结 1170 恢复 | `ablation-v2-restore-1170-20261202-090529` | `DEPLOYED_HOST_RECOVERED`，`rme_capability=1`，SD `u-boot.itb=239b9cb5...`，boot area `8cd12150...` | `build/firmware-runs/<run-id>/summary.json`、SD 读回哈希 |

> 720p 1177 是单轮，不是 5 区组中位数；C09 qual 是 2 次迭代，不是 1000 次正式中位数。二者只证明功能与数值正确性，不能用于安全开销定量。

## 五、v2 正式 C09 留档（Layer 3：RMM 防御性检查消融）

按用户要求只跑 2 个正式区组（每端 1000 次、2-Client、576 MiB、FP32、CPU2/3 @ 1800 MHz、GPU 请求 600 MHz），未达到 5 区组中位数轮次，以下为快速留档值。

| 区组 | run-id | 热批墙钟 (s) | C0 均值/P95 (ms) | C1 均值/P95 (ms) | 参考 digest | 退出码 |
| --- | --- | ---: | ---: | ---: | --- | --- |
| b1 | `ablation-v2-c09-formal-b1-20261202-092736` | 127.787947 | 127.763 / 132.298 | 127.761 / 132.251 | PASS / PASS | 0 |
| b2 | `ablation-v2-c09-formal-b2-20261202-093444` | 125.806695 | 125.780 / 132.175 | 125.780 / 132.285 | PASS / PASS | 0 |
| **两组中位数** | — | **126.797321** | — | — | PASS / PASS | 0 |

- 冻结 `1170` 的 5 区组中位数为 **128.413 s**；v2 两组中位数相对 `1170` 为 **-1.26%**（约 -1.62 s）。
- 两次运行 VM 退出码均 `[0,0,0]`，无 GPU fault / OOM / 内核异常；`build/lab-runs/<run-id>/shared-summary.json` 已回收。
- 该差值只代表 Layer 3（RMM 防御性检查）的量级，不能外推为全部安全开销；Layer 2 结构性开销需由 Normal-VM 对照分支拆分。
- 阶段 0 结束后已恢复冻结 `1170`：run `ablation-v2-formal-restore-1170-20261202-093940`，SD `u-boot.itb=239b9cb5...`、boot area `8cd12150...`，Host `6.12.0-opencca-pmthor-opp3`/`pmthor`/CPU0-3。

## 六、v2 当时的正式测试建议（历史）

1. 直接复用现成正式口径：`C09`（1000 次）、`C01`（200 次）、`C03`（20 次）、`G01`（1080p 2-Client），每项 1 轮正式工作量；时间允许补 `C02`、`C04`、`D01`。
2. 与冻结 `1170` 的 140 轮正式中位数直接对比（`C09 128.413s`、`C01 16.568s`、`C03 54.407s`、`G01 515.5`），不重跑 `1170`。
3. 如正式结果仍接近 `1170`，说明剩余开销属于共享架构（DISPATCH miss、Proxy RPC、observer 等待、AS/CSG 切换），而非软件安全检查；可再做少量单因子拆解（S1–S5 vs S7/S8）验证。

## 七、v2 当时的诚实边界（历史）

- 平台前提：生产级 ARM CCA 的硬件内存加密、GPT/GPC、完整 SMMU/IOMMU 与 PL330 等非受管 DMA 阻断均为假设，RK3588/OpenCCA 实验板不测量，不冒充硬件 PASS。
- 本轮只做 RMM 侧消融，未改 Host/Client/Proxy 镜像；S5/S6 的彻底删除需要 Client 协同重构，尚未实施。
- 旧 v1 副本曾隔离为 `build/superseded-gpu-ablation-no-sec-20261202/`，现已归档必要源码/失败证据并清理目录；保留状态与哈希清单见 `build/gpu-ablation-no-sec-v2-20261202/superseded-v1-manifest.json`，归档位于同目录 `archives/retired-v1/`，不再作为任何构建输入。

## 1170 普通 KVM 副本：功能验收与性能门槛（2026-12-02）

后续优化审核稿见 [普通 KVM 设计审核](GPU_1170_NORMAL_KVM_DESIGN_REVIEW.md)：
HPA 批量建表、BO 复用、HPA 元数据复用后，保留同文件复用清零为
160.233 / 158.910 ms；显式关闭同文件复用清零后为 **20.902 / 29.728 ms**，
两端 GPU 数值校验通过。新候选完整 720p **1180 分**（33 场景、validation
26/1/6），负载/外层均 rc=0，run-id `normal-kvm-trusted-reuse-720p-20261202`。
该候选的复用清零策略变化、内存配额差异和 pmthor 生命周期残留 RMM 调用
均在审核稿中单列，不能直接据此计算完整安全机制成本。正式矩阵仍未执行。
以下为此前 1182/536 ms 功能候选的历史记录，保留其失败与未达项。

隔离目录：`build/gpu-1170-normal-kvm-20261202/`。Guest 源码从冻结
`gpu-1170-20261114/source.tar.gz` 恢复；未修改冻结归档。此处是迁移候选的
冒烟/准入记录，不是正式安全开销消融结果。

当前实现边界：KVM 只提供控制页共享、vIRQ 和跨 VM 页翻译/固定。
翻译使用 Client 的 `mm` 做 remote GUP，页引用交给 Proxy 的 pmthor session。
Proxy 原生 Panthor 管理 GPU 页表、硬件队列、调度、中断及 tiler heap；
Client 按需分配普通 Guest RAM BO，本地维护 DRM syncobj，单次 VM_BIND RPC
发布实际 GPA 页列表。提交返回后由所有队列的 scheduler fence 聚合完成，
回调向共享完成页发布 cookie/状态，再经 xshm 通知唤醒 Client 本地 fence。
BO mmap 当前为 WC；未使用固定 BO 共享池或 Stage-2 BO_UNCACHED 转换。

| 项目 | run-id | 实测 | 判定与退出码 |
| --- | --- | --- | --- |
| 2-Client C09 qual（5 次预热、各 2 次采样） | `normal-kvm-direct-hpa-qual-20261202-r5` | C0 536.060 ms；C1 535.969 ms；两端 GPU 全输出比较与参考 digest 一致 | 功能 PASS，负载/外层/独立验证器均 rc=0；性能门槛未达 |
| 单 Client 完整 720p glmark2 | `normal-kvm-720p-20261202-r1` | 1182 分，33 个评分场景；validation 26 Success / 1 已知 Failure / 6 Unknown | 图形负载 rc=0、`GLMARK_RESULT=PASS`；外层收尾脚本 rc=2，单列保留 |

C09 digest 分别为 `ef6213176161d602` 和 `f9d3f2deca7492a7`。
两项均记录 CPU 1800 MHz、GPU 请求 600 MHz，Proxy/C0/C1 分别绑 CPU1/2/3。
720p 候选分数比冻结单端 1170 分高 12 分（+1.03%）；单轮不是正式中位数。
本轮 C09 仍明显慢于冻结 1170 的约 128 ms，不能宣称阶段 2 全部达标。

当前内存配置为 Proxy 1536 MiB，控制区 32 MiB/Client；C09 Client 384 MiB，
720p Client 476 MiB。尚未严格对齐冻结评测的内存配置，禁止据此计算安全成本。
Host pmthor 现有打开/回收路径还会调用 RMM quiesce；迁移候选尚不能宣称
整个设备生命周期完全没有 RMM/EL3 调用，后续需在既有 pmthor 边界内清理。

执行命令（从仓库根目录，凭据经私有环境提供）：

```sh
python3 scripts/maintenance/lab-run.py --allow-rk-reboot \
  --run-id normal-kvm-direct-hpa-qual-20261202-r5 -- \
  bash build/gpu-1170-normal-kvm-20261202/run-managed-cycle.sh
MODE=glmark python3 scripts/maintenance/lab-run.py --allow-rk-reboot \
  --run-id normal-kvm-720p-20261202-r1 -- \
  bash build/gpu-1170-normal-kvm-20261202/run-managed-cycle.sh
```

原始日志：`build/gpu-1170-normal-kvm-20261202/logs/board-evidence/<run-id>/`。
C09 独立校验结果为 `logs/normal-kvm-direct-hpa-qual-20261202-r5-validation.json`。
720p 外层 rc=2 的原因是在途本地 runner 被编辑，Bash 后续读取发生解析错误；
原始负载日志已另行完整拉回，后续执行必须使用固定 runner 快照。
更早曾把 CPU reference PASS 与 GPU task 失败并存的运行误判为 C09 PASS，
现已撤回，见隔离目录 `logs/c09-reaudit.json`。

两项收尾均恢复冻结 Host Image，SHA256 为
`f79105ad2809859801a39a1dd3f9db9768c41e6b8e8f4d129e78e60f8d90fbb1`。
`build/host-runs/<run-id>-restore/summary.json` 记录读回哈希，隔离目录
`logs/<run-id>-restore-health.json` 核验内核 `6.12.0-opencca-pmthor-opp3`、
pmthor、CPU0-3、`rme_capability=1`。未刷写 TF-A/RMM/U-Boot 固件。
这一早期候选当时尚未执行正式矩阵；最终 C09/C01/C03/G01 已完成，以上文正式结果为准。
