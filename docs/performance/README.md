# GPU 性能工程与评估中心（优化篇 + 测试篇）

本目录集中存放 **RK3588 / OpenCCA GPU 虚拟化** 的架构基线、共享实现原理、性能优化经验、评估方法论与最新实测结果，采用**“架构基线 → 实现原理 → 优化篇 → 测试篇 → 当前实测”**结构（原 `10/18–11/24` 过程流水账与废弃计划已归档至 [docs/archive/](../archive/)）。

## 阅读顺序（Agent / 研究者快速入口）

0. **[00_ARCHITECTURE_AND_BASELINE.md](00_ARCHITECTURE_AND_BASELINE.md)**（**架构与基线篇**）
   核心设计思想（“功能服务权与安全决定权分离”）以及唯一默认主版本 **`GPU 1170`** 的冻结载荷、源码与验收边界。
1. **[01_GPU_SHARING_IMPLEMENTATION.md](01_GPU_SHARING_IMPLEMENTATION.md)**（**实现原理篇**）
   详述 `1170` 共享方案如何跨 **Client / Proxy / RMM / EL3 / Host** 协同工作：私有 BO 与 RMM 64 位 Stage-1 页表、`vmshm` ABI 6 通道、`DISPATCH_LIVE` 无代理直通快路径、`DISPATCH_LEASE` 回退与可信 `FINISH` 完成机制。
2. **[02_PROFILING_AND_OPTIMIZATION.md](02_PROFILING_AND_OPTIMIZATION.md)**（**优化篇**）
   总结项目历史上**有效的 Profiling 手段**、**已证实有效的优化方案**（含 `1170` 主线、内存/上下文优化、以及 `1200` 实验分支的取舍教训），以及**已证伪的无效优化黑名单**（防止后续重复踩坑）。
3. **[03_BENCHMARK_METHODOLOGY.md](03_BENCHMARK_METHODOLOGY.md)**（**测试篇**）
   明确定义四种评估方案（**Host Native**、**GPU 共享 1170**、**System Realm 分时直通**、**virtio-gpu**）、选用的核心与补充负载矩阵、测试目标与统计口径、以及固定实验参数（关联 [rk3588-gpu-eval](../../.agents/skills/rk3588-gpu-eval/SKILL.md) Skill）。
4. **[04_CURRENT_RESULTS_AND_MEMORY.md](04_CURRENT_RESULTS_AND_MEMORY.md)**（**当前结果篇**）
   汇总最新的 **140 轮双 Client 正式对比数据**、**System Q10/50/100 扫频**、**Burst 试跑**、**全量内存对比大表**，以及收敛后的 **5 项优先补充测试**。

## 专项实测明细

[设计源码索引](../../baselines/designs/README.md) · [现役测试框架](../../scripts/README.md)

- [单 Realm 常驻直通对照](GPU_SINGLE_REALM_PASSTHROUGH_RESULTS.md)：单机密 VM 1P/2P，完整 720p 与 1080p，以及图形、推理、混跑和 Burst 的独立评估证据。

- [GPU_NORMAL_KVM_OPT12_RESULTS.md](GPU_NORMAL_KVM_OPT12_RESULTS.md) — 普通 VM 共享迁移 1170 优化 1+2 单轮对照：720p 1186、C03 10.387s（-22.7%）、C09 64.098s（+3.9%）、C01 16.062s、G01 586.5；含 r1–r5 失败与恢复证据
- [GPU_1170_STRUCTURAL_OPTIMIZATION_RESULTS.md](GPU_1170_STRUCTURAL_OPTIMIZATION_RESULTS.md) — 本轮已结束，仅保留优化1+2：720p1212、C03 11.699s、C09 78.412s；优化3已删除，最终全量安全/C01/G01未执行，板端恢复1170

- [GPU_ANOMALY_DIAGNOSIS_RESULTS.md](GPU_ANOMALY_DIAGNOSIS_RESULTS.md) — C03单轮诊断、Worker3门槛与terrain固定帧数原始证据；部分验收受栈约束阻塞
- [GPU_3CLIENT_SCALING_RESULTS.md](GPU_3CLIENT_SCALING_RESULTS.md) — 历史3-Client数据复用与Native/System缺项的只读阻塞证据
- [GPU_SYSTEM_REALM_HANDOFF_BREAKDOWN_RESULTS.md](GPU_SYSTEM_REALM_HANDOFF_BREAKDOWN_RESULTS.md) — C01/C03各一历史Q50区组的交接分布重算；K/R新消融未执行
- [GPU_M01_HETEROGENEOUS_ISOLATION_RESULTS.md](GPU_M01_HETEROGENEOUS_ISOLATION_RESULTS.md) — 2-block计划、单角色共享pilot与角色互换数值失败，正式区组保持未放行
- [GPU_1170_SECURITY_ABLATION_RESULTS.md](GPU_1170_SECURITY_ABLATION_RESULTS.md) — 普通 KVM 同零填充语义正式消融：720p 1192、C09 61.692s、双端 1080p 587.5，含三层差值、失败与恢复证据
- [GPU_1170_NORMAL_KVM_DESIGN_REVIEW.md](GPU_1170_NORMAL_KVM_DESIGN_REVIEW.md) — 从冻结 1170 迁移普通 VM 的 KVM/Proxy/Client 分层与设计记录

以上两份报告同时收录于 [当前结果与内存汇总](04_CURRENT_RESULTS_AND_MEMORY.md#2026-12-02-安全机制消融索引)。本次索引收口与控制机产物清理未改运行代码，无新增性能测量，未连接板子。

- [GPU_SHARED_TASK_LIFECYCLE_PROFILING_20261119.md](GPU_SHARED_TASK_LIFECYCLE_PROFILING_20261119.md) — 16 MiB 单请求与三 Client ResNet50 生命周期逐接口耗时剖析
- [GPU_MEMORY_OPTIMIZATION_RESEARCH_20261125.md](GPU_MEMORY_OPTIMIZATION_RESEARCH_20261125.md) — Winograd 定形剪枝、紧凑预留降档与 720p/GEMM128 BO 内存对照
- [GPU_SYSTEM_REALM_PERSISTENT_HANDOFF_IMPLEMENTATION_20261127.md](GPU_SYSTEM_REALM_PERSISTENT_HANDOFF_IMPLEMENTATION_20261127.md) — System Realm 分层持久交接实现与 R1/R8 资格
- [2026-11-24 三方案扩展归档](../archive/20261124/GPU_EXTENDED_THREE_WAY_COMPARISON_20261124.md)：1–4 Client 扩展、11.2s `getrandom()` 阻塞定位与三方案内存边界
- [GPU_WC_TIMESLICE_4WAY_COMPARISON_20261119.md](GPU_WC_TIMESLICE_4WAY_COMPARISON_20261119.md) — 历史 1–3 Client 720p/GLES/MobileNetV2 四方案复用数据

- **性能评估专属 Skill**：[rk3588-gpu-eval](../../.agents/skills/rk3588-gpu-eval/SKILL.md)
- **当前冻结基线**：[00_ARCHITECTURE_AND_BASELINE.md](00_ARCHITECTURE_AND_BASELINE.md)
