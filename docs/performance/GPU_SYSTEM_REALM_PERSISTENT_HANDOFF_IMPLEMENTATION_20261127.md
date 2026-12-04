# System Realm 固定时间片与分层持久交接

当前候选已接通 RMM、Host/KVM、Firecracker、Guest Panthor、System Realm 轮转器和常驻 MobileNetV2。最终构建完成 R1/R8 小规模实体资格验证，正常默认仍为 R=1；E 组通过同栈 R8 资格收据启用。冻结 1170 为默认栈、1200 为独立性能实验包，均未被本候选替换。

本轮不发布 glmark 分数或性能提升百分比。只执行每端预热 5 次、正式 2 次及额外 20 次保存恢复的功能资格；完整 200 次性能矩阵和大规模重复未运行。

## 实现

| 层 | 代码入口 | 具体行为 |
| --- | --- | --- |
| RMM | `opencca/tf-rmm/runtime/{core,rsi}/opencca_gpu.c`，`plat/rk3588/src/rk3588_gpu.c` | 四个有界驻留上下文，不循环复用 epoch；逐次撤销 MMIO、验证停止和 DMA/cache 排空；独立 K 次完整检查、R 次 reset；失败保留引用与故障历史，丢失状态禁止成功续跑 |
| Host/KVM | `Linux-Host-GPU/drivers/pmthor/`，`arch/arm64/kvm/` | 64 字节 `KVM_ARM_GPU_CONTEXT`；从 VM 推导真实 RD；`/dev/pmthor-context` 文件绑定会话；PARK 保留页引用，旧 fd 不干扰下一 owner 的 IRQ；失败停止不能释放 backing |
| Firecracker | `src/vmm/src/gpu_native.rs`，`gpu_passthrough.rs`，`rpc_interface.rs` | 显式环境变量启用、延后首次 IRQ/MMIO；运行期 CREATE/RESUME/PARK/RETIRE/QUERY/RECOVER；部分 IRQ 注册/注销可重试；丢失回复用 QUERY(0) 核对 |
| Guest | `Linux-Guest-GPU/drivers/gpu/drm/panthor/panthor_native.c` 及 scheduler/FW/MMU/GPU helpers | 门控新提交和映射变更，保留 BO/原 fence；确认队列 suspend、停 watchdog/MCU/MMU；专用暂停不隐含 GPU reset；授权新 epoch 后重新绑定 endpoint、恢复固件/地址空间/队列；W1C 前报告实际故障 |
| System Realm | `GPU-SFTP/tests/gpu-system-realm/native-system.c` | 恢复就绪后独立 timerfd，到期发起停止；不依赖应用子任务结束；处理 DONE 与到期竞态；无竞争者时不作自身交接 |
| 常驻负载 | `native-client.c`，`ncnn-bench/persistent_control.h`，`trained_model_check.cpp` | 控制进程与模型进程分离；每试次只加载/预热一次；READY/START 与 DONE/CLEANUP 分开；不同固定输入，逐次验证全部 1000 输出；暂停计入单次推理 |
| 执行/恢复 | `scripts/build/prepare-system-realm-native.py`，`scripts/run/{run,remote}-gpu-system-native.py` | 栈/载荷/rootfs 哈希检查，lab-run 独占，SD2 限定；PID/启动时间/程序路径三项匹配才清理进程；结束恢复原 Host 和 1170 固件，删除本轮候选及大载荷副本 |

Native 状态按 DRM 对象生命周期分配，文件操作持有模块引用，释放路径保留额外 DRM 引用直至门控退出。受控退出使用退休/VM 销毁，不将运行期任意平台解绑视为状态保留协议的一部分。

## 交接和权限

1. 两端常驻模型均预热后停在统一 START 屏障，BO 和驱动保留。
2. System Realm 选择下一端，Host/KVM 由 RMM RESUME 获得权威新 epoch，并连接该端 IRQ/MMIO。
3. Guest 先读自身 RMM 元数据，再重新 claim 已注册端点，恢复地址空间、固件和原队列；就绪后开始时间片。
4. 到期冻结旧端新提交，保存队列并停 MCU/MMU。最小检查、访问撤销、IRQ 交接和 owner/epoch 核对每次执行；完整审计和 reset 分别按 K/R。
5. 原 fence 随保存状态继续完成。异常进入恢复/丢弃路径；不能重启模型后把新结果当成原执行成功。所有输出校验完成后，重新授予各端以清理，最后 PARK/RETIRE。

运行期 `PUT /actions`：

```json
{"action_type":"GpuContext","gpu_context":{"action":"Create","check_interval":1,"reset_interval":1}}
```

其余操作使用权威 `epoch`。QUERY 的 epoch 0 仅用于只读获取当前状态。Guest sysfs `native_handoff` 接受 `suspend EPOCH` / `resume NEW_EPOCH`。

RMM/KVM 阶段：0 UNUSED、1 PARKED、2 ACTIVE、3 UNCERTAIN。Guest 阶段：0 ACTIVE、1 SAVING、2 PARKED、3 RESTORING、4 FAILED。两者不是同一个枚举。

## 最终实测资格

| 配置 | 额外交接 | 最小检查 | 完整检查 | reset | 错误代次/owner 拒绝 | 随后推理阶段交接 / reset | 输出 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| R=1 | 20 | 40 | 20 | 20 | 40 | 4 / 4 | 两端全部 1000 输出通过 |
| R=8 | 20 | 22 | 20 | 2 | 40 | 4 / 1 | 两端全部 1000 输出通过 |

每组双 Client、每端预热 5 次、正式 2 次。两端模型 PID/VM 身份保持，输入 seed 为 0/1，CPU 参考摘要不同；每次比较全部 1000 输出。上述两组故障观测和恢复计数均为 0。R8 覆盖两次资格阶段的周期 reset，并在推理阶段跨越 reset 边界继续完成。

最终证据：

- R1：`build/lab-runs/system-native-final-r1-20261127/`。
- R8：`build/lab-runs/system-native-final-r8-20261127/`。
- 汇总：`build/system-realm-persistent-20261127/acceptance.json`。
- 构建：同目录 `host/guest/rmm/vmm/worker-build.json`；源码哈希、命令、退出码、不可变构建日志分别保留。
- 离线：`final-native-{context,smc,platform,host,client,controller,broker,vmm}`、`native-guest-lifetime-final`，以及既有回收、实际任务链、Realm 生命周期和旧控制器回归通过。模型 PASS 的范围在各收据中明确，不冒充实体结果。

第一次安装因复用脚本取到 Image 内的不完整版本模板而停止，尚未启动 GPU 负载；已修为匹配完整实际版本字符串，并保留失败及恢复证据。后续补齐 endpoint 注册、每代重新 claim，以及 DRM 状态/模块生命周期保护；最终资格针对最后构建重新执行，没有混用旧模块收据。

## 使用

已准备两个程序/模块哈希完全相同的载荷：

- `build/system-realm-persistent-20261127/payload-final-qualification/`：5/2 功能资格。
- `build/system-realm-persistent-20261127/payload-final-default/`：5/200 正式载荷，已打包，未运行完整矩阵。

| 组 | Q ms | K | R | 验证 |
| --- | ---: | ---: | ---: | --- |
| A | 10 | 1 | 1 | 同一路径，独立期限模型通过，未作完整实体性能测量 |
| B | 50 | 1 | 1 | 最终构建实体功能资格通过 |
| C | 100 | 1 | 1 | 同一路径，独立期限模型通过，未作完整实体性能测量 |
| D | 50 | 8 | 1 | K/R 独立逻辑和参数路径通过，未作完整实体性能测量 |
| E | 50 | 1 | 8 | 最终构建实体功能资格通过；常规执行须匹配该栈的资格收据 |

```sh
python3 scripts/run/run-gpu-system-native.py \
  --bundle build/system-realm-persistent-20261127/payload-final-default \
  --group E \
  --qualification build/lab-runs/system-native-final-r8-20261127/native-result.json \
  --plan
```

真正运行须用新的 `system-native-*` run-id 通过 `lab-run.py --allow-rk-reboot`。E 的短资格需要同栈 R1 收据，常规 E 需要同栈 R8 收据。程序/模块/Host/RMM/VMM/rootfs/控制器变更使旧收据失效；网络错误不算拒绝成功。不提供绕过资格的通用开关。

## 指标边界

- 单次推理 P50/P95 包含暂停等待；双端热批从统一放行到最后输出完成；模型冷批另包含上下文/模型加载及预热，排除 VM 启动。资格阶段附加的交接只用于功能验证，不能用于正式冷批性能比较。
- 每端服务时间是 RMM 时钟下“驱动就绪→停止”的设备可用窗口，包含 Client 准备/空闲；另记初次等待、恢复等待、实际持有、超限和窗口公平性。它不是硬件 GPU busy 计数。
- `first_csg_ack_rmm_ns` 是固件 START/RESUME ACK；前端停止→该 ACK 的间隔是交接边界观测，不声称是最后/第一条 shader 指令时间。
- 时间片是软期限。在最终资格和先期小试中，50 ms 到期后实际持有可约 100 ms；在途同步调用、队列保存、API/MMIO 和控制台转发均计入实际开销，没有把它写成严格 10 ms 抢占。
- RMM 检查、排空、reset 独立计时并核对实际次数；源码/载荷一致的小样本验证机制命中，不推导正式提分或策略优劣。

资格仅覆盖该同构可信原生驱动/负载的状态保存恢复、不同输入/完整输出和过期/错误 owner 请求。RK3588 Native 原型的可信驱动边界保留；不据此宣称恶意 Guest 内核、恶意 shader 或所有物理 DMA 隔离问题已解决。

## 恢复与产物

每轮最终试次均恢复实际原 Host 内核/配置和哈希匹配的冻结 1170 SD 固件，维持开工前 CPU0–3/pmthor 状态，无实验 VM/loop 残留。1170/1200 默认包及本地配置/软链接目标未覆盖。

SD 内核分区曾只剩 3 MiB。仅对启动配置未引用的旧 `vmlinuz-gpu-parameter-extension-20261119` 做了哈希校验备份后删除；正式内核、initrd、DT 和配置保留。每轮候选内核及可重建板端大载荷结束后删除，原只读模型 rootfs 始终复用。控制机重复下载的工具链和未使用中间载荷已清理，构建目录按组件各保留一套以便增量复验。

早期实现历史归档到 `docs/archive/20261127/GPU_SYSTEM_REALM_NATIVE_IMPLEMENTATION_HISTORY.md`，只作为历史记录。最终改动目的为状态保留与分层交接；本轮 glmark 分数、绝对/百分比变化均未测，无新的性能提升声明。
