# 00. 系统架构设计思想与当前基线（GPU 1170）

> 本文档替代原 `docs/shared/CURRENT_BASELINE.md`，统一作为**核心设计思想**与 **`GPU 1170` 冻结主版本基线**的权威入口。

---

## 一、核心设计思想：服务与权威分离

针对 ARM CCA（Confidential Compute Architecture）上多机密容器/虚拟机（Realm）安全高效地共享单个 Mali-G610 GPU，本项目提出**“功能服务权与安全决定权分离”**的代理共享架构：

1. **Client 私有数据与意图直达**：每个 Client Realm 在自身私有内存中分配数据 BO，通过标准 DRM/Panthor 接口表达提交意图和本地任务依赖；
2. **Proxy 剥离安全权限**：唯一常驻的 Proxy Realm 负责驱动功能对象（GEM/GPUVM 元数据）、多 Client 请求队列编排与调度建议，但**不持有真实页表、不能触碰 Client 私有物理页、也不具备判定任务完成的安全权威**；
3. **RMM（EL2）唯一可信仲裁**：RMM 掌控 GPU Stage-1 真实页表构建、对象与代次（`generation`）授权图、固件 `BEGIN/分片/SEAL` 安装、敏感 MMIO 仲裁，并结合 `EL3 Monitor -> Root -> RMM -> Proxy` 物理 IRQ 证据链核验可信完成与资源撤权。

---

## 二、当前主版本：GPU 1170 冻结输入与状态

**`GPU 1170` 是唯一默认主版本**，用于所有开发、安全回归与四方案评估（固定 Git 提交与独立恢复入口见 [版本保留与恢复](../../baselines/README.md)）。`GPU 1200` 仅作历史性能实验分支保留（单端 720p 1205/1203，但双端 ResNet50 恶化 ~2.5×，见 [1200 冻结说明](../../baselines/gpu-1200-20261122/README.md) 与 [1200 实验记录](GPU_1200_LOCAL_COMPLETION_20261122.md)）。

- **冻结载荷包**：`build/gpu-normalization-20261114/phase2/normalized-combination-r2/{graphics-runtime,compute-runtime,firmware}`
- **精确源码树**：同 `phase2` 下的 `matched-guests-r1/workspace`（Client/Proxy）与 `rmm-arm64-r1/source`（RMM 及固件源码）；来源哈希见 `accepted-source-identity.json`。
- **协议与运行环境**：私有 ABI2、内部 RPC6、Root/RMM IRQ ABI2；Host 为 `6.12.0-opencca-pmthor-opp3`，`kvm_arm.mode=protected`（protected hVHE）、闲置 CPU0–1 / `pmthor` / GPU 300 MHz。

### 1170 基础验收证据

| 项目 | 验收结果 |
| --- | --- |
| 完整 720p glmark2 | **1170**（33 场景，validation 26 成功 / 1 已知失败 / 6 未知；594 MHz） |
| 双 Client 功能 | 真实 DRM、每端 4×65536 计算、binary/timeline eventfd、IRQ/端点负例通过 |
| 离线安全与来源审计 | 63 项离线检查与 88 项 scoped evidence 通过（4 项物理边界由平台假设覆盖）；38 源、SD2/四输入、FIT、Host 健康与资源审计通过 |

---

## 三、威胁模型与已知边界

- **平台硬件前提假设**（详见 [01 威胁模型与平台假设](../security/01_THREAT_MODEL_AND_ASSUMPTIONS.md) 与 [AGENTS.md](../../AGENTS.md)）：将 **CCA 硬件内存加密、GPT/GPC 物理颗粒保护、完整硬件 IOMMU/SMMU 隔离及非受管外设（如 PL330）物理 DMA 阻断** 视为目标生产平台的既定前提，不在 RK3588 实验板上纠结硬件实现。
- **已知可用性与扩展边界**：
  - `1170` 主线未合并 `r26/r40` 静态 CSF 扫描与 `acceptance token` 诊断分支；
  - 恶意 `raw-CSF` 触发 FW low-VA fault 后数据哨兵 0 泄露且攻击被阻断，但共享 MCU/CSG 挂死后的跨 Client 不停机热恢复（`MCU_CSG_QUARANTINE`）尚未合入，需可信安全复位或全部 Realm 退出恢复；
  - 历史 `r18–r152` 诊断迭代归档于 [安全诊断迭代过程归档](../archive/20261117/SECURITY_DIAGNOSTIC_ITERATIONS.md)。

---

## 四、全仓文档快速导航

- **核心实现原理**：[01 GPU 共享实现原理篇](01_GPU_SHARING_IMPLEMENTATION.md)（Client 私有 BO / 64 位 Stage-1 页表 / `vmshm` ABI 6 / `DISPATCH_LIVE` vs `DISPATCH_LEASE` / 可信 `FINISH` 全流程）
- **安全文档中心**：[docs/security/](../security/README.md)（[01 威胁模型与假设](../security/01_THREAT_MODEL_AND_ASSUMPTIONS.md) · [02 安全设计与源码](../security/02_SECURITY_DESIGN_AND_CODE.md) · [03 攻击模拟与结果](../security/03_ATTACK_SIMULATION_AND_RESULTS.md)）
- **性能工程与测试**：[docs/performance/](README.md)（[02 优化与踩坑](02_PROFILING_AND_OPTIMIZATION.md) · [03 测试方法](03_BENCHMARK_METHODOLOGY.md) · [04 最新 140 轮与内存结果](04_CURRENT_RESULTS_AND_MEMORY.md)）
- **环境部署与刷机**：[docs/start/](../start/AGENT_ENVIRONMENT_AND_TEST_RUNBOOK.md)
- **开题、论文与文献调研**：[docs/research/](../research/)
- **历史归档**：[2026-10-18](../archive/20261018/README.md) · [2026-11-14](../archive/20261114/CURRENT_BASELINE_HISTORY_BEFORE_NORMALIZATION_20261114.md) · [2026-11-17](../archive/20261117/SECURITY_DIAGNOSTIC_ITERATIONS.md) · [2026-11-22](../archive/20261122/) · [2026-11-24](../archive/20261124/)
