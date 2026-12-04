# 固定时间片与持久状态交接

本目录包含原 workload-boundary 控制协议和新的 native retained 协议。新协议让每个 Client 的模型进程、Panthor 模块和 GPU BO 跨交接存活；System Realm 在恢复就绪后使用独立 timerfd 触发轮转。原冻结 1170/1200 载荷由 `baselines/` 管理。

## 新路径

- `native-system.c`：独立期限、轮转队列、恢复就绪和停止确认。最后一个未完成 Client 没有竞争者时继续服务，不作无意义的自身交接。
- `native-client.c`：独立处理控制台，与常驻模型通过继承的 seqpacket socket 协作；在推理等待 fence 时仍可处理暂停命令。
- `lease-init.c` 的 `/lease-native-client`：复用 `/init` 的环境准备，注册 Realm 端点、加载匹配的 DRM 依赖模块，再转交控制通道。
- Guest `panthor_native.c`：冻结提交、保存队列、停止 watchdog/MCU/MMU，按新 epoch 恢复原 fence；普通 PM suspend 的隐含 reset 不进入这条路径。
- Host `/dev/pmthor-context` 和 `KVM_ARM_GPU_CONTEXT`：保留页引用，文件绑定到具体会话，旧 fd 不能修改下一 owner 的 IRQ。
- RMM `GPU_PM` 操作 9：CREATE/RESUME/PARK/RETIRE/QUERY/RECOVER。逐次撤销和最小检查、独立 K/R、异常恢复与保留故障历史。

`PARK` 不退休 BO；只有确认停止的上下文才可 `RETIRE`。不确定的保存或恢复不能继续交付原执行的成功结果。RMM 最小检查和排空每次都执行；K 只控制额外完整检查，R 只控制完整 GPU soft-reset 周期。

## 入口

构建收据、匹配 Image/模块和固定 NCNN 依赖准备后，打包：

```sh
python3 scripts/build/prepare-system-realm-native.py \
  --out build/system-realm-persistent-20261127/payload-default

python3 scripts/run/run-gpu-system-native.py \
  --bundle build/system-realm-persistent-20261127/payload-default --group B --plan
```

默认双 Client，各预热 5 次、正式 200 次。每个试次只加载一次模型；每次校验全部 1000 个输出。固定输入按 Client 为 seed 0/1，CPU 参考结果不同；这些输入在所有策略之间保持不变，不直接混用历史不同输入的性能数字。

硬件执行通过 `scripts/maintenance/lab-run.py --allow-rk-reboot`，run-id 必须以 `system-native-` 开头。执行入口备份实际启动状态，只写 SD storage ID 2；结束后恢复冻结 1170 固件和原 Host 内核/配置，核验哈希并移除本轮候选内核及可重建的板端大载荷。原 workload rootfs 只读复用。

| 组 | Q ms | K | R |
| --- | ---: | ---: | ---: |
| A | 10 | 1 | 1 |
| B | 50 | 1 | 1 |
| C | 100 | 1 | 1 |
| D | 50 | 8 | 1 |
| E | 50 | 1 | 8 |

E 的常规执行需要同一代码栈的 R8 实体资格收据。R8 的短资格试验先需要 R1 实体收据。`--qualify-preservation` 只允许 B/E、预热 5 次且正式不超过 4 次，先做 20 次跨 Client 保存恢复，核对真正的 ESTALE/EBUSY 拒绝及实际 RMM 计数。网络中断不算成功拒绝。资格核对同时在控制机和板端执行；改变相关程序、模块、RMM、Host、VMM 或 rootfs 后，旧收据失效。

```sh
# 先为功能资格单独打包，正式性能载荷保持默认 200 次。
python3 scripts/build/prepare-system-realm-native.py \
  --out build/system-realm-persistent-20261127/payload-qualification \
  --warmup 5 --iterations 2

# 通过 lab-run 运行 B --qualify-preservation 后，再运行 E：
python3 scripts/run/run-gpu-system-native.py \
  --bundle build/system-realm-persistent-20261127/payload-qualification \
  --group E --qualify-preservation \
  --qualification build/lab-runs/已完成的R1试次/native-result.json --plan
```

资格覆盖该同构可信驱动与工作负载下的状态保持、不同输入/完整输出检查和过期/错误 owner 请求。它不替代恶意 Guest 内核、恶意 shader 或所有物理 DMA 隔离评估；Native 路径沿用 RK3588 原型的可信原生驱动边界。

## 时间和状态口径

时间片到期会发起暂停；正在执行的同步调用、队列保存和控制通道会造成超限。报告实际持有与超限，不宣称严格 10 ms 抢占。

- `service_window_ns`：驱动就绪到停止的设备可用窗口，包含 Client 准备与空闲；不是硬件 GPU busy 计数。
- `max_resume_wait_ns`：同端上次停止到下次驱动就绪，使用 RMM 时钟；不把模型加载时间混入暂停等待。
- `first_wait_host_ns`：统一放行到首个运行确认，使用 Host 时钟。
- `first_csg_ack_rmm_ns`：固件 START/RESUME ACK 的观测，不能写成第一条 shader 指令时间。
- 单次推理包含暂停等待；热批从统一放行到最后一个输出校验完成；冷批另包含模型/上下文准备及预热，排除 VM 启动。

Guest 日志阶段：0 ACTIVE、1 SAVING、2 PARKED、3 RESTORING、4 FAILED。KVM/RMM API 阶段：0 UNUSED、1 PARKED、2 ACTIVE、3 UNCERTAIN。两者不是同一个枚举。

运行期 `PUT /actions` 示例：

```json
{"action_type":"GpuContext","gpu_context":{"action":"Create","check_interval":1,"reset_interval":1}}
```

后续操作带权威返回的非零 `epoch`；`Query` 的 `epoch:0` 只读获取当前代次，用于丢失回复后的核对。Guest sysfs `native_handoff` 接受 `suspend EPOCH`/`resume NEW_EPOCH`；每次恢复还会重新绑定已注册端点。禁止猜测代次后重放变更调用。

## 验证与证据

`check-system-realm-native-{context,platform,smc,host,guest,vmm,broker,client,controller}.py` 分别验证实际实现函数、控制协议和资源失败路径。模型测试明确标注其设备替身范围。实体结果、源码/载荷哈希、命令、退出码和失败均见 `docs/shared/GPU_SYSTEM_REALM_PERSISTENT_HANDOFF_IMPLEMENTATION_20261127.md` 及对应 `build/lab-runs/system-native-*`。功能资格的小样本不作为正式性能比较。
