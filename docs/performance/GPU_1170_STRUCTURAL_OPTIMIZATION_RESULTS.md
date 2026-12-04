# GPU 1170 结构优化收尾：最终仅保留优化 1+2

2026-12-03 用户明确终止本轮测试，要求删除优化3并整理优化1+2。本轮已停止续跑，
**最终保留优化1+2，未晋升替换冻结1170默认基线**。本次收尾不启动新的性能或安全测试。
优化3的源码、载荷、固件、构建缓存与续跑入口已删除，原始成功/失败日志与退出码保留。

## 最终代码与载荷

控制机保留目录：`build/gpu-1170-struct-opt-20261203/final/`，说明见其中 `README.md`，
完整源文件边界、产物哈希、配置、补丁与验证状态见 `manifest.json`。
原 `stage2` 为指向 `final` 的兼容链接，历史命令与证据路径继续可定位。

| 保留项 | 路径（相对 final） | SHA-256 |
| --- | --- | --- |
| Guest 完整源码 | `workspace/Linux-Guest-GPU/` | 相对冻结包的5个运行文件差异见 manifest |
| RMM / EL3 / shared 源码 | `source/` | 完整源代码保留；修改列表见 manifest |
| Guest 补丁 | `patches/Linux-Guest-GPU.patch` | `02024b9fff14ccf93e8f8379027c1c22b64498640bda7dfbbda36cb47e249e25` |
| RMM及夹具补丁 | `patches/tf-rmm.patch` | `0167df7d62a5188bc3bb0e8af5b110246c73251efef62f3b3135a1eeb22be4e2` |
| Client Image | `payload/client-Image` | `26ffa905eca567678d8dd7e12e258c58b07d353fe23e0fc29a082fd6105ca477` |
| RMM ELF | `firmware/tf-rmm.elf` | `19b49497e132dd00554f48f0b6d6d4fcb23f3baaea6c8b5c1a9edd01f2f68309` |
| SD2 FIT | `firmware/u-boot.itb` | `425d9794c2f4c367d0c4d267b4efab5bd37984c2d45a9dc66322785e8a7c4e22` |

源码基于冻结 `release/gpu-1170-20261114` 归档：
`build/baselines/gpu-1170-20261114/source.tar.gz`，SHA
`bb82a0c621726120c73a4df7ba03dc4de87b9b52abd5a3ec889fefb8a9fee05f`；
最初38个accepted-source文件核验一致。主Guest/RMM现有普通VM/System工作树没有用作起点，
冻结包与主 `GPU-SFTP/` 未被此分支覆盖。

Client release `6.12.0-struct-opt12`，配置SHA
`7f1854c4530abcd39ee4b1ffa372446a7cccdfa1808daf1300eff9dc82295f9f`，与冻结配置一致。
Proxy、EL3 IRQ、RMM固件任务/IRQ核心、xshm路径和 panthor-client 前端逐文件哈希保持冻结代码；
保留版没有 `TASK_EVENT/READY_BATCH`、新增SGI唤醒或优化3的异步完成记录。

## 保留的两项设计

**优化1：同DRM文件多槽BO复用。** 默认16槽/256MiB（硬上限64槽/256MiB），
精确尺寸匹配且至少1MiB；保留原 `NO_MMAP` 准入边界。准入/取出仍需完整UNCACHED转换、
非control/resident及RMM `BO_IDLE`成功，保留owner、handle、权限与所有引用检查。
命中保留NC属性，用持久WC vmap执行整块 `memset_io + wmb`，严格保持zero-on-alloc。
LRU/内存压力淘汰每次有界回收，shrinker trylock避免递归持锁；释放前先撤销WC别名，再走
原RMM RELEASE。失败释放仍保留backing，不以Proxy通知授权复用。

**优化2：单次MAP_BATCH RSI和连续extent。** Client提交一页私有快照，描述GPA连续段；
RMM在一次EL2进入内完成原有RESERVE/APPLY/COMMIT，逐页核对注册backing、owner、权限、
范围和mapping epoch，保持失败前回滚、失败后隔离、页引用与日志。GPA段与连续HPA按
最大512个L3页叶跨度处理并合并clean；**没有使用硬件L2大页**。过多碎片使用RMM已登记的
owner-bound列表，旧固件保留能力协商回退。未新增同文件已建表范围缓存。

仅5个运行文件改变：Guest `drivers/char/realm_gpu.c`、`include/uapi/linux/realm_gpu.h`；
RMM `runtime/core/opencca_gpu_private.c`、`runtime/include/opencca_gpu_private.h`、
`runtime/rsi/opencca_gpu_private.c`。另外2个映射RSI测试夹具适配描述页，原安全断言保留。
完整清单和前后哈希见 `closeout/opt12-source-differences.json`。

## 已有实测（每项各一轮）

固定CPU1800MHz、GPU请求600MHz（实际594MHz），真实Mali-G610、原权重/输入与全输出数值校验。
C03双端每端5预热/20正式、768MiB；C09双端每端5/1000、576MiB。
下表不把单轮候选结果冒充冻结五轮中位数。

| 项目 | 冻结1170历史 | 仅优化1 | 最终优化1+2 | 最终状态 |
| --- | ---: | ---: | ---: | --- |
| 双端compute | — | PASS | PASS | rc=0 |
| 单端完整720p | 1170分 | 1215分 | **1212分** | rc=0，26/1/6，+3.59% |
| C03热批 | 54.406959s | 13.804662s | **11.698829s** | rc=0，-78.50%，4.65× |
| C09热批 | 128.412995s | 128.724961s | **78.411753s** | rc=0，-38.94%，1.64× |

最终批：

```sh
python3 scripts/maintenance/lab-run.py --run-id gpu-struct-opt12-20261203-r1 \
  --allow-rk-reboot -- python3 build/gpu-1170-struct-opt-20261203/run-stage2.py
```

父批rc=0；四个子run-id为 `gpu-struct-opt12-20261203-r1-{compute,gate720,C03,C09}`，均rc=0。
精确子命令、退出码与全部summary：`build/lab-runs/gpu-struct-opt12-20261203-r1/stage-results.json`；
原始Guest/Host日志：各子目录 `board/`、`host-before.log`、`host-after.log`；
精简性能与阶段计数：`final/performance-results.json`。Guest/Host本次健康检查无新增错误。

C03每端572次MAP_BATCH覆盖8,073,310页操作；C09每端10,120次覆盖78,354,978页操作。
C03改善主要在大BO生命周期复用，优化2又减少映射往返；C09在优化1未改善，加入优化2后
由128.725s降至78.412s。计数覆盖全会话，不能按此从热批逐项扣秒。
`97.58%`仅适用于先前C09所选消融差值，不推广为C03或所有安全检查的普遍比例。

## 验证边界与保留的失败记录

- 优化1早期完整63项离线检查rc全0：`stage1/offline-security-r2/summary.json`；
  最终NO_MMAP缓存实际函数检查：`stage1/cache-test-final.log` rc=0。
- 最终优化1+2：实际MAP_BATCH分派器6场景+旧3场景，`final/map-batch-unit-r3.log` rc=0；
  20个实际映射核心场景（含回滚、隔离、耗尽）保留 `final/map-core-tests/`。编译/固件布局/FIT通过。
- **最终优化1+2完整63项、最终C01/G01正式补测：NOT_RUN，按用户终止指令不再启动。**
  不用早期优化1的63/63替代最终版验收。
- 优化1初版扩展到可mmap BO导致C03预热数值失败，`gpu-struct-opt1-20261203-r1` rc=1；
  关闭缓存与清零消融各rc=0后删除额外准入扩展，最终Opt1 `gpu-struct-opt1-20261203-r2` rc=0。
- 优化3 r1 compute失败（父/子rc=1），r2 compute通过但720p323分门槛失败（父rc=1）；
  两次恢复子批均rc=0。r3最后一项在停止指令送达前自然完成：compute/gate1133/C03/C09均rc=0；
  用户要求丢弃全部优化3，**这些结果不计入最终优化1+2**。
  原日志在 `build/lab-runs/gpu-struct-opt123-*`，摘要/检查日志/哈希回执在
  `evidence/discarded-opt3/`；优化3源码、镜像和运行入口已删除。
- 最初离线夹具版本/路径不匹配及900秒聚合超时均保留，见 `offline-frozen*/` 与stage1日志。
  这些是历史失败，不作最终安全PASS。

全部父run-id、命令、退出码集中于 `closeout/all-run-exit-codes.json`。
CCA加密、GPT/GPC与完整硬件IOMMU仍为目标平台前提，不冒充本板物理安全PASS。

## 恢复、清理与索引

恢复批 `gpu-struct-opt12-final-restore-20261203` rc=0，只恢复SD2冻结固件：FIT
`239b9cb5d067fbdba84b4c0bed867a6e48ce5f1c10161653fd86fd3b6fc03f47`；Host保留原
`6.12.0-opencca-pmthor-opp3` / Image `f79105ad…` / protected / pmthor / CPU0–3 / RME1。
原extlinux与kernel分区保持原字节，最终只读核验记录于 `closeout/`。

清理批 `gpu-struct-opt12-closeout-clean-20261203` rc=0：删除RK本轮独立临时运行树，
230个日志文件先流回控制机并逐文件SHA验证；RK回收501,134,689字节（逻辑），Pi删除7个
本轮上传目录。未动基础rootfs、模型、默认1170运行树或其他任务。
控制机删除优化3全部代码/载荷，以及废弃诊断镜像、重复源码、内核/RMM/U-Boot构建缓存和
可重建离线可执行文件，清单 `closeout/local-deletion-manifest.json`；保留一份最终源码、
配置、补丁、载荷、成功/失败日志及Opt1历史差分。此次未修改主工作树运行代码，无新增性能测量。

机器索引最终只登记派生栈 `1170-struct-opt12`；默认1170与其他活跃基线不变。
人类入口：[产物与rootfs索引](../start/ARTIFACT_AND_ROOTFS_INDEX.md)。
最终全量产物哈希、冻结1170板检和资源空闲核验的命令与退出码见 `closeout/final-checks.json`。

最终收尾核验均rc=0：`--validate-all`（154产物/54绑定）、冻结1170/G01板检、
`lab-resources --check`、`git diff --check`。Host kernel分区与extlinux逐字节SHA保持原值。
RK无VM/实验进程、无loop/本次挂载；Pi仅保留系统既有swap loop，本轮无残留。任务结束，不自动续跑。
