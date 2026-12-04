# 单 Realm 常驻 GPU 直通

这套设计用于测量机密 VM 内的 GPU 性能，而不是提供跨租户隔离。一个 Firecracker Realm 启动时绑定整块 GPU，直到退出才归还。Realm 内的 Panthor 直接服务 1 或 2 个标准进程；没有 Proxy、第二个 Realm、周期分时、周期 reset 或交接。Guest 驱动只对独占、符合条件的 BO 启用原有静态直通 WC 路径，保留其 fence 和顺序屏障。

Host、SD2 FIT、RMM 保持冻结 `1170`。生产级 CCA 内存加密、GPT/GPC、SMMU 与非受管 DMA 阻断是平台假设，不是本板的硬件实测结论。两个进程共享单个机密信任域；数据、生命周期和故障隔离不能与双 CVM 等同。和旧静态复现一致，历史 Firecracker 入口用 `--no-seccomp`；本对照不验证 VMM 进程的沙箱安全。

## 制品与复现

组件见 [components.json](components.json)，运行制品及允许的 workload/rootfs 关系见 [登记表](../../artifact-registry.json)。Guest 源等于冻结 Guest `9bf0be1a5` 加六个文件的差分；[guest.config](guest.config) 来自原始实际 WC 构建。编译器为 GCC `15.2.0` / binutils `2.46`。用固定 Guest 源、独立 Kbuild 输出、配置和已校验的 `arm/mali/arch10.8/mali_csffw.bin` 构建 `Image modules`；固件文件不入库。不能用还原结果覆盖历史 `Image`、模块或任何期望 SHA。已验证的是基于留存 Image/模块重打包出相同 initrd，不宣称新编内核、VMM、用户态或模型可逐字节重建。

先按[环境与测试主手册](../../../docs/start/AGENT_ENVIRONMENT_AND_TEST_RUNBOOK.md)准备实验室留存输入。`prepare.py` 从历史实验树读取固定输入，构建目录必须在独立的 `build/gpu-single-realm-passthrough-20261204/` 下；已经生成的目录不可覆盖。模型数据、编译结果、二进制固件及日志不属于源码分支。

```sh
design=baselines/designs/single-realm-passthrough
python3 "$design/prepare.py"
python3 "$design/prepare.py" --models
python3 "$design/prepare.py" --burst
python3 scripts/check/resolve-test-artifacts.py --stack single-realm-passthrough --workload G01-720 --check-board
python3 scripts/maintenance/lab-resources.py --check
python3 scripts/maintenance/lab-run.py --run-id single-realm-YYYYMMDD-720 -- \
  python3 "$design/run.py" --case G01-720 --case G01-720+G01-720
```

实际运行前，对同一批 `--case` 涉及的每个 workload 分别预检；模型包还要预检图形盘（`G01-qual`，与模型盘同时挂载但不一定执行图形）。一次仅使用一个租约。一个 runner 调用对应一个 Realm，可以多次 `--case`；不在用例之间卸载 Panthor，不创建新 Realm。G01-720 是本任务指定分辨率，G01-1080 是历史正式分辨率，不能混比。每端固定一个 worker，2 vCPU 绑定 CPU2/3，1P 只用 Guest CPU0；1P/2P 用相同 VM 配额做进程扩展对比。轻负载用 1152 MiB，`C03/C04/D01` 默认 1536 MiB，组合用较重档。表中只对齐 Client 合计 VM 内存，不把 Proxy 或 System Realm 内存计成应用配额。

同构为 `G01-720 / G01-1080 / C01 / C02 / C03 / C04 / C09 / D01` 各自的单/双进程。例如 `--case C01 --case C01+C01` 在同一 Realm 内依次执行单、双进程。现役模型包为 `models-v3`；`models-v1`、`models-v2` 只留作已执行试次的产物证据。异构支持 `C01+C03`、`C03+C01` 及 `G01-1080+C01`；共同起跑的异构结果不能替代历史 M01 固定到达率实验。B01 使用 `burst-v2`，六个深度 `B01-d1/d2/d4/d8/d16/d32` 分别以 `--case B01-d1+B01-d1` 等形式执行，每端 4096 次 GEMM128 输出。`G01-qual`、`C01-qual`、`D01-qual` 仅用于资格，不参与正式对比。

`controller.json` 保存完整板端命令、SSH 返回码、输入和下载哈希；`board-result.json` 保存 VM 配置、Guest 命令、每项退出码、共同放行/各端完成、冷启动墙钟、场景或推理样本和资源恢复。原始串口及频率留在 `build/lab-runs/<run-id>/board-*`。结果与未测项见[评估报告](../../../docs/performance/GPU_SINGLE_REALM_PASSTHROUGH_RESULTS.md)。
