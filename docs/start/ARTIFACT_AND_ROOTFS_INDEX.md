# GPU 产物与 rootfs 关系索引

机器可读权威入口为 [artifact-registry.json](../../baselines/artifact-registry.json)，解析器为
[resolve-test-artifacts.py](../../scripts/check/resolve-test-artifacts.py)。文件名、内核 release
或“上次跑过”不能代替哈希与栈依赖。索引补齐不改变既有运行数据，也不授权刷写或重启。
源码检查点见[设计索引](../../baselines/designs/README.md)，入口职责见[测试框架索引](../../scripts/README.md)。GitHub 源码检查点不提供本机登记的生成镜像、模型或原始日志。

## 活跃栈

| stack_id | 用途 | Host Image SHA256 前缀 | KVM 模式 | 启动前设备/驱动 | 固件与运行包 |
| --- | --- | --- | --- | --- | --- |
| `1170` | 唯一默认机密共享基线 | `f79105ad2809` | protected | pmthor，`/dev/kvm`、`/dev/pmthor` | 冻结 1170 FIT；普通共享、Worker3、模型与 M01 各自精确 bundle |
| `single-realm-passthrough` | 单机密 Realm 常驻直通，1P/2P 对照 | `f79105ad2809` | protected | 同 1170 | 冻结 1170 FIT；独立 `graphics-v1`、`models-v3`、`burst-v2`；只读复用图形盘与训练盘 |
| `1170-struct-opt12` | 机密共享 Opt1+2，非默认 | `f79105ad2809` | protected | 同 1170 | Opt1+2 Client 和专属 FIT；仅登记已保存的负载范围 |
| `1200` | 保留的独立性能实验 | `f79105ad2809` | protected | 同上 | 自己的 1200 FIT，不能配 1170 RMM；部分包以冻结 tar 成员登记，须先显式物化 |
| `system-realm` | Q50/K1/R1 持久分时交接 | `511192d5594d` | protected | 另需 `/dev/pmthor-context` | System 专属 Host/RMM/Guest/VMM/原生模块与资格收据，不等于默认 1170 |
| `virtio-gpu` | virgl 图形、Venus Vulkan | virgl `f79105ad2809`；Venus `edf9253e9613` | nvhe | 入口要求 pmthor；负载阶段由 Host Panthor 渲染；Venus 另需 `/dev/udmabuf` | 依负载选择 graphics/Worker3/Venus assets；同 release 的两个 Host Image 不可混淆 |
| `host-native` | Host 原生进程 | `f79105ad2809` | nvhe | 入口从 pmthor 切换到 panthor，结束恢复 | 普通模型、M01 与图形 worker 分别登记 |
| `normal-vm-kvm` | 已适配的普通 VM 共享对照 | `ed232b890378` | protected Host 上的普通 VM | pmthor，`/dev/kvm`、`/dev/pmthor` | HVC65/67 Host、配套 Client/Proxy；正式主口径 `clear_reused_bo=1`，热路径不经 RMM |
| `normal-vm-kvm-opt12` | 普通 VM Opt1+2 的 r5 载荷与 `r8-r5final` 入口 | `bbbabf5008ba` | protected Host 上的普通 VM | 同普通 VM v3 | 只登记该入口的 Proxy 启动、720p、C03、C09；不替代 v3，也不代表 r11、r13 harness 验收 |

完整 release、`/proc/version`、SHA256、SD2 FIT/loader 偏移、RMM ELF 来源、必需节点、
入口和 `allow_rk_reboot` 均见 JSON。普通 VM 栈也需要自己的 Host，不能因为 release
相同就当作默认 1170 可直接运行。当前“不改 Host/固件”的实验约束优先于任何入口的部署能力。

## rootfs 与资产盘

| rootfs_id / assets_id | SHA256 前缀 | 能力 | 权威控制机源 | 禁止用途 |
| --- | --- | --- | --- | --- |
| `graphics-mesa25` | `5d0c2ec8e5c1` | glmark2 shaders、Mesa/GLES | `build/baselines/shared-rk3588-opp3/rootfs-panfrost.ext4` | C01–C04/C09/D01/M01 模型母镜像 |
| `trained-fp32` | `b90d16232910` | 训练权重、NCNN/PanVK 库 | `build/gpu-comprehensive-20261114/trained-runtime-r1/rootfs-trained-expanded.ext4` | glmark、gate-720p、G01–G04；本镜像没有完整 glmark 目录 |
| `minimal-proxy` | 见 JSON | Proxy 启动、精简 shell | `GPU-SFTP/firecracker-bins/rootfs/rootfs.ext2` | 作为图形/模型工作负载根盘 |
| `worker3-assets` | `a7b3982dcc85` | Worker3 固定帧数程序 | `build/gpu-dual-expanded-20261127/completion-graphics-assets-v3/assets.ext4` | 用作根文件系统 |
| `G01-assets`、各 `Cxx-assets`、`D01-assets`、`M01-assets` | 见 JSON | 对应 worker / 输入 / 参考 | JSON 指定各实验组合的独立 `assets.ext4` | 互相替代或用作 rootfs |

资产盘的大小、完整哈希和控制机/板端路径均由机器索引给出，不能仅按 `assets.ext4`
这个同名文件选择。模型中的外置权重、参考或 worker 可能来自 bundle/initrd/资产盘；
合法组合由 `workload_bindings` 显式映射，不从文件名推断。

已有历史固定板端路径继续保留其哈希约束。**新增部署**统一使用
`/root/gpu-artifacts/<用途>-<SHA256前12位>.ext4`（ext2 使用 `.ext2`），登记精确路径后再附加。
旧入口若必须就地注入，只操作 `cp --reflink=auto --sparse=always` 产生的独立副本，
不要覆盖或挂载写入只读母镜像。普通 VM formal runner 的 rootfs 是按负载准备的独立产物，
母镜像绑定不能代替准备结果本身的哈希；新准备结果在执行前另行登记。

## 只读解析与执行顺序

```sh
# 离线：校验所选栈/运行包/rootfs/资产盘，并输出合法路径与参数。
python3 scripts/check/resolve-test-artifacts.py --stack 1170 --workload G02

# 只读 SSH；不占独占锁、不写板端、不挂载、不修复、不重启。
python3 scripts/check/resolve-test-artifacts.py --stack 1170 --workload G02 --check-board

# 校验全部登记文件、tar 成员和绑定，仍不接触板端。
python3 scripts/check/resolve-test-artifacts.py --validate-all

# 预检通过后照常检查资源并获取独占锁；解析器不取代 lab-run。
python3 scripts/maintenance/lab-resources.py --check
python3 scripts/maintenance/lab-run.py --run-id <唯一ID> -- <受管实验入口及参数>
```

`--check-board` 核对 `/proc/version`、release、模式、RME capability、GPU driver、
必需 `/dev/*`、实际 Host Image、原始 SD2 loader/FIT 和 rootfs 内容哈希。
Host Image 通过不带 `-w` 的 debugfs 读取 kernel 分区内文件；固件只读原始偏移。
失配返回非零，并在 JSON `mismatches` 中标明层、期望、实测与权威恢复源。
**它不会自动恢复任何内容**。检查失败后不能继续启动，也不能删去或降低已有哈希检查。

JSON `entry_command` 指向**目标栈已经准备好后**的具体负载入口；`entry_environment`
给出必要环境参数。Native/virtio 的改模式 wrapper 另记为 `mode_transition_entrypoint`，
相应 `run_requires_allow_rk_reboot` 与 `mode_transition_requires_allow_rk_reboot` 分开标注。
图形 G01 绑定完整 accounting 套件，G02–G04 绑定显式单场景 profile，不把整条资格链
冒充单场景入口。1200的归档成员条目标记 `materialization_required=true`，未物化前不能
直接把 tar 路径当作 `--images`。System C01/C03分别绑定5/200与5/20的模型包，
不能把默认MobileNet载荷用于ResNet50。

通用 Realm 入口可显式传递：

```sh
python3 scripts/run/run-realm-xshm.py --images <精确bundle目录> \
  --workload glmark --rootfs <精确板端路径> --rootfs-sha256 <64位SHA256> ...
```

该选项在上传运行载荷前校验 rootfs；不传时保持既有行为。专用入口如果已经内置
rootfs 哈希，继续保留原检查；解析器输出的 `rootfs_arguments` 只适用于支持这些参数的入口，
不向不兼容的冻结 wrapper 强行传参。

本轮已登记的派生组合还包括 `C03-diagnostic`（已有RPC统计）、`G02-diagnostic`
（v4派生的terrain-only入口）与 `M01-h0-pilot` / `M01-h1-pilot`。这些别名仍继承
原负载族的rootfs能力限制；诊断或pilot条目不代表正式验收通过。M01原5-block和新
2-block控制器的来源哈希同时保留，原模型/到达计划/编译资产哈希保持不变。

## 增量登记

每次阶段收尾，把新确认可复用的产物增量登记到三个区段：`stacks`、`rootfs_catalog`、
`workload_bindings`。记录确切路径、完整 SHA256、大小、语义能力和禁止用途；保留旧版本
条目或来源收据，不以新文件的当前哈希覆盖原有期望来掩盖漂移。更新后运行
`--validate-all` 与离线回归检查；本轮已有运行结果始终按其原始清单解释。

## 2026-12-03 最终保留的1170结构优化副本

`1170-struct-opt12` 对应 `build/gpu-1170-struct-opt-20261203/final/`（原stage2为兼容链接）：
只含同文件BO多槽LRU/WC整块清零与单次MAP_BATCH/连续L3 extent处理。
Client Image `26ffa905…`、RMM `19b49497…`、FIT `425d9794…`，完整哈希见机器索引与final/manifest.json。
图形 `gate-720p` 绑定实际accounting图形runner/initrd与graphics-mesa25；C03/C09绑定原模型包与
trained-fp32；compute使用冻结compute包。历史可复用载荷只在控制机保留，板端临时部署已清理。

该副本已有各一轮compute PASS、720p1212、C03 11.699s、C09 78.412s；完整63项与C01/G01
最终验收未执行。用户已结束任务，不自动续跑。优化3全部源码/载荷已删除，仅保留日志与哈希证据。
此索引不改变已有数据或默认1170；板端已恢复默认固件。后续另获指令复验前仍需预检与独占锁。
