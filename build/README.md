# 本机产物索引

唯一默认基线为 **GPU 1170**：按[当前架构与基线](../docs/performance/00_ARCHITECTURE_AND_BASELINE.md)、
[产物与 rootfs 索引](../docs/start/ARTIFACT_AND_ROOTFS_INDEX.md)及 `baselines/artifact-registry.json`
解析匹配的 Host/RMM/Guest/rootfs。1170、1200、System、virtio、Native、普通 VM 共享的
精确组合分别登记；目录存在不代表当前可运行，也不授权更换板端栈。

本页是文本索引，制品不进入 Git。可发布的纯文本资产及构建回执见[五套设计索引](../baselines/designs/README.md)，现役入口见[测试框架索引](../scripts/README.md)。本地 `build/` 运行输入以 registry 中的原路径和 SHA-256 为准，受控源码副本不替换这些路径。

- `bo-capacity-20261018/`：已退役历史版本、BO容量诊断与失败证据，不作为默认基线。
- `native-current-20261018/`、`native-proxyclient-summary-20261018/`：历史原生/P42对照输入和当时的统计工具。
- `realm-performance-20261018/`：P1–P42冻结输入、回退与逐轮统计。
- `verified-kernels/`：可复用内核构建缓存，不能把其中产物自动当成当前已测包。
- `firmware-runs/`、`lab-runs/`：部署备份/UART和运行租约、命令、前后资源，保留失败。
- `proxy-service-v2/`、`glmark-optimization/`等：历史实验与复验来源；路径被历史证据引用，不因整理搬移。
- `workspace-cleanup-20261018/`：本轮迁移/删除审计与废弃OPP源码的小归档，无当前构建作用。
- `baselines/gpu-1170-20261114/`、`baselines/gpu-1200-20261122/`：各自精确冻结包；1200不替换1170。
- `gpu-1170-normal-kvm-20261202/`：普通VM共享最终源码/运行输入/证据及旧实验必要归档，需要自己的HVC65/67 Host。
- `gpu-normal-kvm-opt12-20261203/`：普通 VM r5 实测输入与分轮 harness；`normal-vm-kvm-opt12` 不替代旧 v3。保留失败和中断证据。
- `gpu-1170-struct-opt-20261203/final/`：机密共享 Opt1+2 的固定配置、补丁及载荷，不包含 Opt3，不替换默认 1170。
- `gpu-ablation-no-sec-v2-20261202/`：RMM Checks-Only消融的保留证据，不是默认1170。
- `system-realm-persistent-20261127/`：持久交接候选载荷，所需Host/RMM与默认1170不同。
- `gpu-supplement-20261202/`：四阶段补充评估的独立预检、诊断、失败与只读重分析证据。

目录中并非所有候选都保留为设计。保留/撤回判断查历史报告；对旧派生镜像按开发规范逐个确认后清理，不按目录名批量删除。不在源码树新增备份或编译产物。
