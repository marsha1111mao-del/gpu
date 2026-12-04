# 3-Client 扩展性补充（2026-12-03，用户暂停）

**已通过12/15项**：1170共享、Native、Venus缺项全齐；System C01/C02已PASS。
**System C09/D01/完整720p暂停，待用户指定后续跑。** 当前不再启动任何测试或续跑监控；
收尾通过独占维护流程恢复冻结1170，供优先验证1170优化代码。

每项仅保留一轮有效正式结果，失败/中断原件全部保留，不冒充PASS。未运行ResNet50。
历史已有共享/Venus MobileNetV2和三方案720p直接复用，本轮未重复测量。
统一CPU2/CPU3/CPU2、1800 MHz，GPU请求600/实际594 MHz、FP32单线程；分类5/200，
C09为5/1000，YOLO为5/50；Guest576 MiB，YOLO768 MiB，图形目标476 MiB。
Native为Host进程，无Guest RAM配额。三端固定输入种子0/1/0，复用冻结CPU参考并对
每个输出逐元素校验；YOLO交替两张冻结RGB图，保持lightmode=0和全输出/NMS校验。

## 已落盘12项结果

热批从三端预热后统一放行至最后一端完成（包含必要读回和校验），P50/P95分端统计。
YOLO延迟是预处理+网络/读回+CPU NMS的请求耗时，校验另计但包含在热批中。
System延迟包含Q50/K1/R1的暂停、检查与复位等待，不是纯GPU kernel耗时。
以下全部PASS、退出码0；每行run-id的原始日志目录是 `build/lab-runs/<run-id>/board/`。
完整数值与路径另存 `build/gpu-three-client-20261203/pause-20261203/verified-12-results.json`。

| 方案/负载 | 热批s | C0/C1/C2均值ms | C0/C1/C2 P50 ms | C0/C1/C2 P95 ms | run-id（rc0） |
| --- | ---: | --- | --- | --- | --- |
| 1170 C02 | 37.084050 | 185.279 / 129.494 / 184.011 | 192.558 / 124.220 / 190.700 | 234.151 / 160.120 / 223.991 | `gpu-three-shared-reset-20261203-1043-C02` |
| 1170 C09 | 160.666621 | 158.963 / 98.918 / 160.637 | 164.414 / 98.063 / 167.336 | 201.417 / 113.477 / 203.271 | `gpu-three-shared-reset-20261203-1043-C09` |
| 1170 D01 | 245.223576 | 4848.984 / 3083.767 / 4858.115 | 4085.569 / 3130.698 / 3991.927 | 6338.032 / 3861.504 / 6350.490 | `gpu-three-shared-D01fix-20261203-1055-D01` |
| Native C01 | 24.191205 | 97.546 / 113.411 / 120.905 | 97.088 / 107.849 / 142.522 | 124.708 / 153.075 / 172.507 | `gpu-three-native-20261203-1105-C01` |
| Native C02 | 73.914604 | 369.449 / 221.332 / 369.501 | 367.115 / 210.956 / 365.654 | 406.764 / 265.383 / 409.758 | `gpu-three-native-20261203-1105-C02` |
| Native C09 | 361.863750 | 361.848 / 185.534 / 361.854 | 360.865 / 184.882 / 360.754 | 373.696 / 191.567 / 372.998 | `gpu-three-native-20261203-1105-C09` |
| Native D01 | 187.945708 | 3722.961 / 2209.283 / 3731.257 | 3666.203 / 2198.647 / 3698.514 | 4037.208 / 2279.569 / 4024.379 | `gpu-three-native-20261203-1105-D01` |
| Venus C02 | 115.243906 | 576.175 / 567.582 / 576.118 | 597.306 / 591.896 / 593.743 | 644.972 / 653.626 / 656.323 | `gpu-three-venus-20261203-b2-C02` |
| Venus C09 | 535.689985 | 535.588 / 533.103 / 535.680 | 534.642 / 534.189 / 534.286 | 570.798 / 566.125 / 573.770 | `gpu-three-venus-20261203-b2-C09` |
| Venus D01 | 274.379818 | 5304.277 / 5455.772 / 5470.738 | 5296.033 / 5470.723 / 5490.366 | 5693.581 / 5951.641 / 6115.946 | `gpu-three-venus-20261203-b2-D01` |
| System C01 | 70.284742 | 351.218 / 283.873 / 344.012 | 480.202 / 282.397 / 463.554 | 576.402 / 551.648 / 560.486 | `gpu-three-system-20261203-b1-C01` |
| System C02 | 538.674624 | 2692.583 / 1658.743 / 2669.144 | 2305.073 / 1626.702 / 2269.521 | 3730.492 / 2321.978 / 3692.454 | `gpu-three-system-20261203-b2-C02` |

共享原始证据是 `summary.json` / `realm-N.log`；Native为 `result.json` / `worker-N.log`；
Venus/System为 `result.json` / `vm-N.log`。Native四项已用冻结严格解析器重算样本数、
均值、分位数和参考digest。System C02内核序列5771条，独立重放PASS；其他完成项均按
各自原收尾检查PASS。所有模型均为真实Mali-G610硬件执行，未放宽数值容差。

## 当前暂停与待续跑

| 方案/负载 | 状态 | 恢复进度与证据 |
| --- | --- | --- |
| System C09，5/1000、576 MiB/端 | INTERRUPTED_BY_USER / 待续跑 | 当前 `gpu-three-system-20261203-b5-C09` 已按用户要求SIGTERM；原控制器负责清理其VM，后续D01/720p未启动 |
| System YOLOv8n，5/50、768 MiB/端 | NOT_RUN / 暂停 | 已准备只延长CLEANUP等待的独立worker，数值源码/库/模型/参考不变 |
| System完整720p，476 MiB/端 | NOT_RUN / 暂停 | 已准备三端全部full33场景入口，不使用一帧peer模式 |

最后在途外层 `gpu-three-system-20261203-b5` 因用户中止退出1；该C09远程调用返回255，
原始trace明确 `KeyboardInterrupt: signal 15`。这是用户暂停，不是已完成的性能试次。
暂停信号/PID/所属VM记录位于 `build/gpu-three-client-20261203/pause-20261203/`。
`restore-after-system-b5.py` 监控已先停止，所有旧advance/restore监控已无活动进程，
不会继续触发D01/720p。目标状态为paused，后续必须由用户重新指定续跑。

后续从 `system-batch-cleanup-v3.py` 和 `live-progress.md` 接续，只补上述3项，
保留已经PASS的12项；不能直接重跑整矩阵或信任旧的RUNNING字段。须核对真实进程/栈后
再授权启动，恢复当前暂停状态不等于允许再次切至System。

## 命令、失败修复与证据保留

所有硬件运行由 `python3 scripts/maintenance/lab-run.py --run-id <id> [--allow-rk-reboot] -- python3 build/gpu-three-client-20261203/<入口>` 管理。
每个外层目录有实际命令与退出码；表内外层0仅表示脚本正常结束，不能覆盖子项失败。

| 外层run-id | 入口 | reboot | 外层rc与实际状态 |
| --- | --- | --- | --- |
| gpu-three-shared-20261203-1040 | shared-batch.py | 否 | 0；三个子项GPU MMIO授权EPERM，各rc1 |
| gpu-three-shared-reset-20261203-1043 | shared-after-rmm-reset.py | 是 | 0；C02/C09 PASS，D01缺计时辅助函数rc1 |
| gpu-three-shared-D01fix-20261203-1055 | shared-D01-fixed.py | 否 | 0；D01 PASS |
| gpu-three-native-20261203-1105 | native-batch.py | 是 | 0；四项PASS |
| gpu-three-venus-20261203-b1 | venus-batch.py | 是 | 1；Python入口软链接导致导入失败，VM未启动 |
| gpu-three-venus-20261203-b2 | venus-batch-fixed.py | 否 | 0；硬链接修复后三项PASS |
| gpu-three-system-20261203-b1 | system-batch.py | 是 | 1；C01 PASS，C02收尾dmesg锚点被覆盖 |
| gpu-three-system-20261203-b2 | system-batch-stream.py | 否 | 1；C02 PASS，C09清理等待超时 |
| gpu-three-system-20261203-b3 | system-batch-cleanup.py | 否 | 1；旧CPIO脚本缺失，未开始测量 |
| gpu-three-system-20261203-b4 | system-batch-cleanup-v2.py | 否 | 1；initrd页尾填充不足导致Realm population EINVAL，未开始测量 |
| gpu-three-system-20261203-b5 | system-batch-cleanup-v3.py | 是 | 1；修复启动后C09在途，由用户要求中止，D01/720p未运行 |

修复边界：

- 共享首次GPU授权拒绝在同冻结Host/RMM重启后排除；D01复用既有v4计时辅助函数，GPU内核/initrd/worker不变。
- Venus导入失败改为硬链接，新ID重跑，同栈不重复切换或大rootfs校验。
- System b1 C02热批537.242s、数值已完成，但dmesg锚点丢失导致rc1，不晋升。持久journal补取5761条仅作诊断；b2使用既有连续/dev/kmsg序列验证重跑，最终538.675s且完整收尾PASS。
- System b2 C09热批2632.232s且三个DONE，最早完成端等待慢端超过固定10分钟CLEANUP barrier而rc1，不晋升。内核28562条独立重放PASS。新副本仅把CLEANUP等待改为2小时，START仍10分钟；计算C++源码和静态库均匹配原SHA，模型、参考、容差全不变。构建命令/新binary哈希位于 `cleanup-barrier-workers/{C09,D01}/`。
- 本地newc替代器补齐Realm要求的4KiB尾填充后，对C09/YOLO/图形原始包验证逐字节往返一致；b5正常启动并进入正式轮转，当前因用户暂停未完成。

同栈只做一次完整板端SHA预检；诊断重跑复用已有SHA及只读rootfs身份，无放宽或删除校验。
未改artifact-registry。resolver新增可选 `--board-image-path` 以校验实际候选Image，预期SHA不变，
原有14项测试PASS；没有额外UART或内存采样。System连续kmsg仅用于保证完整health日志。
历史复用来源：[1–3 Client四方案表](GPU_WC_TIMESLICE_4WAY_COMPARISON_20261119.md#2-13-client-四方案对比)
及[1–4 Client扩展](../archive/20261124/GPU_EXTENDED_THREE_WAY_COMPARISON_20261124.md)，不同历史计时口径单独标注，不替代本轮热批结果。

## 暂停恢复与最终健康核验

用户指定的恢复命令：

```bash
python3 scripts/maintenance/lab-run.py --run-id gpu-three-pause-restore-20261203 --allow-rk-reboot -- python3 build/gpu-three-client-20261203/final-restore.py
```

恢复目标：原Host `f79105ad…`、原extlinux、冻结1170 SD2固件 `239b9cb5…`、protected、
pmthor、CPU0–3、RME=1和默认运行树；清理本轮 `/boot/vmlinuz-three-system`。
备份在 `build/gpu-three-client-20261203/rollback/`，全部固件写入仅storage ID2。
**恢复已完成，维护run-id `gpu-three-pause-restore-20261203`，退出码0，独占锁已释放。**

| 最终核验 | 退出码 | 证据 |
| --- | ---: | --- |
| `python3 scripts/check/resolve-test-artifacts.py --stack 1170 --workload G01 --check-board` | 0 | `build/lab-runs/gpu-three-pause-restore-20261203/final-board-check.json`；该命令作为指定恢复脚本的最后一步，在维护锁内执行 |
| `python3 scripts/maintenance/lab-resources.py --check` | 0 | `build/gpu-three-client-20261203/pause-20261203/final-lab-resources.json`；恢复脚本退出、锁释放后执行 |

实测Host `6.12.0-opencca-pmthor-opp3`，Image完整SHA `f79105ad2809859801a39a1dd3f9db9768c41e6b8e8f4d129e78e60f8d90fbb1`；
SD2 FIT `239b9cb5d067fbdba84b4c0bed867a6e48ce5f1c10161653fd86fd3b6fc03f47`，图形rootfs `5d0c2ec8…`；
protected、pmthor、CPU0–3、RME=1。指定恢复脚本在实际挂载的SD内核分区内校验并回收本轮候选Image，
恢复原extlinux SHA，默认1170 Guest/Proxy/initrd/runner哈希另外留证 `default-runtime-sha256.txt`。
RK/Pi均无实验进程或实验挂载；RK无loop，Pi原系统swap loop保留；RK可用约9.27 GiB。
续跑监控进程已全部停止，清单见 `no-followup-processes.json`。所有12项PASS、失败与中断证据、
构建副本和恢复备份均完整保留；当前目标paused，硬件已释放，等待用户新任务。
