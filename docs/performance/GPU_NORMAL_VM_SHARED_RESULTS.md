# Normal-VM Trusted-Proxy 纯共享对照分支（阶段 0/1 记录，2026-12-02）

> 历史记录：旧 `d00c872e4` 原型已退役，以下阶段状态、排障和建议均保留其当时口径。
> 最终实现与正式结果见 [1170 普通 KVM 设计](GPU_1170_NORMAL_KVM_DESIGN_REVIEW.md) 和
> [安全机制消融结果](GPU_1170_SECURITY_ABLATION_RESULTS.md)，文档总入口见 [性能中心](README.md)。
> 旧 `build/gpu-normal-vm-shared-20261202/` 目录已在文档收口时清理；历史日志、补丁、
> 配置和源码差异归档至 `build/gpu-1170-normal-kvm-20261202/archives/retired-normal-vm/`。
> 本文下列旧路径为归档内成员的原始位置，不再作为活动构建或测试入口。

## 一、阶段 0：v2 正式 C09 留档（Layer 3：RMM 防御性检查消融）

| 区组 | run-id | 热批墙钟 (s) | C0 均值/P95 (ms) | C1 均值/P95 (ms) | 参考 digest |
| --- | --- | ---: | ---: | ---: | --- |
| b1 | `ablation-v2-c09-formal-b1-20261202-092736` | 127.787947 | 127.763 / 132.298 | 127.761 / 132.251 | PASS / PASS |
| b2 | `ablation-v2-c09-formal-b2-20261202-093444` | 125.806695 | 125.780 / 132.175 | 125.780 / 132.285 | PASS / PASS |
| 两组中位数 | — | **126.797321** | — | — | PASS / PASS |

- 冻结 1170 五区组中位数 128.413 s；v2 相对 1170 为 **-1.26%**。
- 两次 VM 退出码 `[0,0,0]`，无 GPU fault/OOM/内核异常；`build/lab-runs/<run-id>/shared-summary.json` 已回收。
- 阶段 0 后恢复冻结 1170：`ablation-v2-formal-restore-1170-20261202-093940`，SD `u-boot.itb=239b9cb5...`、boot area `8cd12150...`，Host `6.12.0-opencca-pmthor-opp3`/`pmthor`/CPU0-3。

## 二、阶段 1：Normal-VM 原型复苏与冒烟

### 2.1 构建来源（全部在隔离目录，不污染 1170）

| 组件 | 基点 | 产物 |
| --- | --- | --- |
| Guest 内核 | `Linux-Guest-GPU` `d00c872e4` | `build/gpu-normal-vm-shared-20261202/runtime/firecracker-bins/kernels/shared/{client,proxy}/Image` |
| Firecracker | `Firecracker-CCA-MZH` `530d114` | `.../firecracker`（aarch64 gnu 动态链接，含 vmshm） |
| vmshm-broker | `.git/modules/firecracker/vmshm-broker` `050edcb` | `.../vmshm-broker` |
| 配置/脚本 | 父仓库 `87f5403^` | `.../configs/vmshm-2client`、`.../scripts/run-vmshm-2client-*.sh` |
| rootfs | 复用 RK 现有 1170 运行时 | `rootfs.ext2`（Proxy）、`rootfs-panfrost.ext4`（Client） |

构建偏离历史 musl：控制器无 `aarch64-linux-musl-gcc`，Firecracker/broker 改用 `aarch64-unknown-linux-gnu` + `aarch64-linux-gnu-gcc`；RK glibc 2.41，二进制最高要求 GLIBC_2.38，兼容。

### 2.2 已通过的冒烟

| 测试 | run-id | 结果 | 证据 |
| --- | --- | --- | --- |
| 2-Client compute 冒烟 | `normal-vm-compute-smoke-20261202-101539` | 两端 `GPU_SMOKE_RESULT=PASS`，broker/proxy/client 全部启动 | `build/gpu-normal-vm-shared-20261202/runtime/log/shared/vmshm-2client/<run-id>/` |
| 2-Client 720p glmark | `normal-vm-720-r2-20261202-101828` | 两端 `GLMARK_RESULT=PASS`，score 29，validation 26 Success/1 Failure/6 Unknown，无 BO/VM_BIND 错误 | 同上 |

> 720p score 29 远低于 1170 的 1170，说明旧原型的同步 RPC（`wchan=client_comm_vmshm_call`）是主要瓶颈；这正是阶段 2 要补的完成通知快路径/本地 fence 直读。

### 2.3 C09 qual：PASS（384 MiB/Client + GPA 重排后）

| 项 | 实测 |
| --- | --- |
| run-id | `normal-vm-c09qual-r10-20261202-104731` |
| 输入 | `DUAL_INPUT width=32 height=32 channels=3 seed=0/1 kind=SYNTHETIC_NUMERICAL` |
| 参考 digest | seed 0 = `ef6213176161d602`，seed 1 = `f9d3f2deca7492a7`，与 1170 完全一致 |
| 结果 | 两端 `DUAL_QUAL_RESULT=PASS`、`GPU_SMOKE_RESULT=PASS`、`RESULT: GLES_PASS`，runner rc=0 |
| 热批 | C0 2 次 0.506 s，C1 2 次 0.380 s（qual，不是正式中位数） |

排障记录：224 MiB window 下 152 MiB contiguous BO 分配失败（`-12`），Proxy VM 内存/CMA 加大均无效；根因是 vmshm window 的 contiguous 分配碎片 + GPA 布局贴着 virtio MMIO。改为 384 MiB/Client、client0 object `0x08000000`、client1 `0x20000000`、comm `0x04000000/0x06000000`、doorbell `0x02000000/0x02010000`，并在 virtio MMIO（0x40000000）前留 gap 后 PASS。Proxy VM 1536 MiB、CMA 256 MiB、Client 384 MiB（C09 模型很小，正式矩阵再按 1170 对齐 576 MiB）。

### 2.4 Profiling 发现（阶段 2 输入）

- 720p glmark 单轮 score **29**（1170 为 1170），两端 `GLMARK_VALIDATE=PASS`（26 Success/1 Failure/6 Unknown），无 BO/VM_BIND 错误。
- glmark 进度采样 `wchan=client_comm_vmshm_call`：每帧完成通知都走同步 `SYNCOBJ_WAIT` RPC 到 Proxy；`client_comm_vmshm` 自测 99k RPC/s，说明单次 RPC 成本不是问题，问题是每帧多次串行 RPC + Proxy 阻塞等待。
- 1170 的 `3cd87b3ee` 引入共享 completion page + 64 slot 非复用 cookie：Proxy 在 native fence 完成后写 cookie，Client 本地 acquire 读 slot 判完成，避免同步 RPC；这是阶段 2 的首要移植项。

## 三、阶段 2 建议（待批准）

按用户澄清，不沿用 memfd object window，改为 1170 式共享内存 + KVM 映射：

1. **完成通知快路径（首要）**：移植 1170 的 completion page + 非复用 cookie：Proxy 在 native fence 完成后写 cookie，Client 本地 acquire 读 slot 判完成，避免同步 `SYNCOBJ_WAIT` RPC。
2. **提交/映射快路径**：VM_BIND 批处理、GROUP_SUBMIT 形状缓存、减少 `panthor-client`/`panthor-proxy` 热路径锁竞争与冗余拷贝。
3. **BO 内存属性**：默认 WC 保证非一致性 DMA 正确性；profiling 后可试 `bo_mmap_cached=1` + 精准 cache maintenance，必须过 C09 digest。
4. **条件对齐 1170**：`-O2`、相同 rootfs/ncnn/glmark、4 核绑核（Proxy + C0 + C1）、相同 Panthor 调度参数；正式矩阵 Client 内存回到 576 MiB（需把 window 调到 384 MiB/Client 并保持当前 GPA 布局）。

## 四、诚实边界

- 阶段 1 的 C09 qual 未通过；`DUAL_REFERENCE` digest 匹配只证明 CPU 参考计算正确，GPU 端因 BO 分配失败未完成执行。
- 720p 29 分是未优化旧原型，不代表 Normal-VM 分支的最终性能。
- 平台前提：生产 CCA 硬件加密/GPT/SMMU/PL330 均为假设，RK3588 不测量。

## 五、阶段 2 优化实验记录（2026-12-02）

基线：`d00c872e4`（旧 normal-VM memfd/ioeventfd 设计），单 Client 720p **55 分**，2-Client C09 qual PASS。

| 优化 | 结果 | 结论 |
| --- | --- | --- |
| 热路径 `pr_info`→`pr_debug`、去 `earlycon`、`quiet loglevel=3` | 29 → **55 分** | 有效，保留；Proxy 日志从 16 万行降到 34 行 |
| `SYNCOBJ_WAIT` 非阻塞/多 handle 本地轮询 | 55 分 | 无收益，已回退 |
| `DEV_QUERY` 本地缓存 | 55 分 | 无收益，已回退 |
| `VM_BIND` 映射缓存（同 BO/VA/offset/flags 命中跳过 RPC） | 54 分 | 无收益，保留代码但未改变瓶颈 |
| completion page + slot/cookie（1170 native completion 思路） | C09 FAIL（`vkCreateFence -1000072003`/SIGSEGV） | 已回退；WIP patch 存 `build/gpu-normal-vm-shared-20261202/completion-page-wip.patch` |

**Profiling 结论**：旧设计每帧约 **32 次 `GROUP_SUBMIT` Proxy RPC**（11,973 次 / 约 370 帧），加 `SYNCOBJ_WAIT`/`CREATE` 等，构成 ~18 ms/帧（55 FPS）。逐项消除 wait/DEV_QUERY/VM_BIND 后分数不变，说明瓶颈是**每次提交都走一次跨 VM Proxy RPC**，而不是单个 RPC 的耗时。

1170 的 1170 分来自 `DISPATCH_LIVE`（Client 直连 RMM 提交，绕过 Proxy RPC）与 reusable execution plan；旧 normal-VM 设计没有等价的提交快路径。

**1170 迁移评估**：1170 的 RMM 依赖深——`client_comm_vmshm`/`proxy_comm_vmshm` 用 `realm_xshm` 传输，`panthor_client_drv.c` 有 72 处 `realm_gpu_*`，Proxy 用 `realm_gpu_private_call` 做 task control。整体迁移等于重写传输+任务生命周期，不是单文件替换。

**下一步建议**：在旧 normal-VM 设计上实现共享 submit ring + doorbell（或 Client→Proxy 直接提交），去掉每帧 32 次提交 RPC；这是超过 1170 的唯一可行路径。该改动较大，需确认后实施。
