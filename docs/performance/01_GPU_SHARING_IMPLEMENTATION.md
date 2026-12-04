# 01. GPU 共享实现原理篇：跨 Client / Proxy / RMM / EL3 架构与运行机制

> 本文档说明 **`GPU 1170` 主版本**（代理共享 + RMM 私有 BO/页表隔离）的工程实现机制、三平面分离边界与端到端任务流转。
> 关联阅读：[00 架构哲学与 1170 基线](00_ARCHITECTURE_AND_BASELINE.md) · [02 安全设计与源码清单](../security/02_SECURITY_DESIGN_AND_CODE.md) · [逐接口耗时 Profiling](GPU_SHARED_TASK_LIFECYCLE_PROFILING_20261119.md)

---

## 一、核心设计思想：为什么能“既并发共享、又防恶意 Proxy”

传统 GPU 半虚拟化（如 `virtio-gpu`）由前端 VM 将命令和显存共享给后端，后端驱动完全可见 Client 显存且掌握设备控制权；而在 OpenCCA 机密共享方案中，**Proxy Realm 虽然承担 Panthor 设备与调度管理角色，但对 Client 机密数据不可信**。

项目通过**“功能服务权与安全决定权分离”**与**“三平面拆分”**实现这一目标：
1. **业务数据面留在 Client 私有内存**：Client 自己向 `/dev/realm-xshm`（`realm_gpu.c`）申请私有 BO，RMM 直接根据调用者的 `RD` 与 Realm RTT 将物理页登记到受保护表；Proxy 永不获得 Client 数据页的 Stage-2 映射（`mmap`/`vmap`/SG/`dma-buf export` 全禁）。
2. **元数据与调度协同面走有界 RPC（ABI 6）**：Client 与 Proxy 通过 RMM 授权共享环 `vmshm`（476B 载荷上限）同步不透明句柄与 `mapping_version`，Proxy 仅维护功能镜像并给出调度租约或进展提示。
3. **硬件页表、MMIO、固件与完成判定全部上收到 EL2 RMM + EL3 Monitor**：Proxy 启动交权（`SERVICE_ISOLATE`）后失去原始 GPU MMIO 访问权；真实 4 级 GPU Stage-1 页表、固件 `BEGIN/WRITE/SEAL`、队列发布、Doorbell 敲响以及基于物理中断证据链的 `FINISH` 判定均由 RMM 原子仲裁。

```text
+-----------------------+          +------------------------+
|     Client Realm      |          |      Proxy Realm       |
|  Mesa / NCNN 用户态   |          |  panthor.rmm_service=1 |
|  panthor_client_drv   |          |  panthor_proxy_drv     |
|  realm_gpu (私有BO)   |          |  (已交权, 无原始MMIO)  |
+----+-------------+----+          +----+--------------+----+
     |             |                    |              |
     | (2) 元数据/租约/提示 RPC         |              |
     |     client_comm_vmshm <==========> proxy_comm_vmshm (xshm 476B环 + RMM通知)
     |                                                 |
     | (1) 数据建表 / Stage / DISPATCH_LIVE /          | (3) DISPATCH_LEASE /
     |     READY_LAUNCH / FINISH (直通RSI)             |     OBSERVER_POLL / QUIESCE
     v                                                 v
+-------------------------------------------------------------------+
|                   EL2 RMM (tf-rmm GPU 安全与虚拟化核心)            |
|  - opencca_gpu_private.c : 私有BO登记、4级Stage-1表池(1280页表)   |
|  - opencca_gpu_firmware.c: 固件状态机、控制页/Ring、任务状态与发布 |
|  - opencca_gpu_irq.c     : 消费EL3物理IRQ记录，核验完成与故障      |
|  - plat/rk3588_gpu.c     : AS槽位、LOCK/FLUSH、DOORBELL、RESET    |
+-------------------------+-----------------------------------------+
                          ^  SMC (OGI_ABI=2: ogi_mailbox / ogi_fast_view)
+-------------------------+-----------------------------------------+
|   EL3 Monitor (TF-A)    |   Host (protected hVHE + pmthor)        |
|   rk3588_gpu_irq.c      |   pmthor_drv.c: VM绑定、PFN追踪、OPP调频 |
+-------------------------+-----------------------------------------+
                          |
                          v
                 [ Mali-G610 物理 GPU ]
```

---

## 二、分层组件与严格边界清单

| 所属域 | 关键模块与源码路径 | 核心实现职责 | 明确禁止/隔离边界 |
| --- | --- | --- | --- |
| **Client Realm** | `Linux-Guest-GPU/drivers/gpu/drm/panthor-client/panthor_client_drv.c`<br>`Linux-Guest-GPU/drivers/char/realm_gpu.c`<br>`Linux-Guest-GPU/drivers/char/client_vmshm_comm/client_comm_vmshm.c` | • 暴露标准 `/dev/dri/renderD*` DRM 接口（`DEV_QUERY`、`VM_*`、`BO_*`、`GROUP_*`、`TILER_HEAP_*`）<br>• 本地维护 `dma_fence` / `drm_syncobj` 依赖<br>• 通过 `REALM_GPU_*` RSI 直接与 RMM 建表、暂存任务、直通派发及完成核验 | 不暴露旧共享池回退开关（`private_gpu` 参数只读返回 `1`）；不把本地 syncobj 句柄发给 Proxy |
| **Proxy Realm** | `Linux-Guest-GPU/drivers/gpu/drm/panthor-proxy/panthor_proxy_drv.c`<br>`Linux-Guest-GPU/drivers/char/proxy_vmshm_comm/proxy_comm_vmshm.c`<br>`Linux-Guest-GPU/drivers/gpu/drm/panthor/panthor_{drv,mmu,gem}.c` | • 由 `panthor.rmm_service=1` 启动受限服务并执行 `SERVICE_ISOLATE` 交权<br>• 基于已认证 `xshm channel` 解析真实 `owner_vmid`，实施会话/对象配额限流<br>• 协调多 Client 的 `DISPATCH_LEASE` 调度许可与 `WAIT_HINT` 进度轮询 | 不持有任何 Client 业务页的 Stage-2 映射或 CPU 指针；禁止 `mmap`/`vmap`/SG/`dma-buf export`；不具备任务完成权威 |
| **EL2 RMM** | `opencca/tf-rmm/runtime/rsi/opencca_gpu_private.c`<br>`opencca/tf-rmm/runtime/core/opencca_gpu_private.c`<br>`opencca/tf-rmm/runtime/core/opencca_gpu_firmware.c`<br>`opencca/tf-rmm/runtime/core/opencca_gpu.c`<br>`opencca/tf-rmm/runtime/core/opencca_gpu_irq.c`<br>`opencca/tf-rmm/plat/rk3588/src/rk3588_gpu.c` | • 从调用 REC 读取真实 `RD`，拒绝一切跨 owner 伪造与自报 HPA<br>• 私有表池管理与硬件格式 64 位 Stage-1 四级页表构建<br>• `BEGIN/WRITE/SEAL` 固件校验与受保护 Ring/Control 页（VA 末尾 16 MiB）管理<br>• 固定寄存器后端读写 AS 槽位（`0..15`，AS 0 留给可信 FW）、TLBI/Cache Flush 与 Doorbell | 不接受 Caller 传入寄存器脚本或任意 HPA；固定 44 MiB 预留空间内配置 `GPU_PRIVATE_TABLES = 1280` 表池上限 |
| **EL3 Monitor** | `opencca/trusted-firmware-a/plat/rockchip/rk3588/opencca/rk3588_gpu_irq.c`<br>`opencca/shared/include/opencca_gpu_irq_abi.h` | • 捕获物理 GPU/JOB/MMU 中断（INTID `124/125/126`）与原始状态/故障寄存器<br>• 维护 EL3->Root->RMM 共享邮箱页 `ogi_mailbox` 与 128B 无锁读视图 `ogi_fast_view`（奇偶序锁校验） | 不把 `ogi_fast_view` 暴露给任何 Guest，也不单独凭它宣布某个任务成功完成 |
| **Host 内核** | `Linux-Host-GPU/drivers/pmthor/pmthor_drv.c` | • 在 `protected hVHE` 下完成 VM/PFN 绑定、设备复位协调及 DVFS/OPP 频率（实测 GPU `594 MHz`）与供电管理 | 不绕过 RMM 修改受保护任务完成态或解封 Client 私有页 |

---

## 三、关键子系统实现机制

### 3.1 私有内存（BO）与 GPU Stage-1 页表管理

1. **私有物理页登记与 NC 属性控制**
   - Client 发起 `DRM_IOCTL_PANTHOR_BO_CREATE` 时，`panthor_client_drv.c` 通过 `realm_gpu.c` 分配零初始化的离散物理页，并向 RMM 发起 `REALM_GPU_BO_CREATE` / `BO_APPEND` / `BO_SEAL`。
   - RMM 仅从调用方 REC 的 `RD` 与受保护 Realm Stage-2（RTT）逐页解析真实物理页框并验证未共享；如为非缓存需求（`REALM_GPU_BO_UNCACHED`），RMM 执行“隐藏 -> TLBI/Flush -> 以 Stage-2 Normal NC 属性恢复”，保留 Client 线性/用户空间可控映射。
   - **Proxy 侧零数据可见性**：Client 随后发出的 `BO_IMPORT` RPC 仅传递 `private_handle`、大小与标志，Proxy 创建的原生 GEM 仅作对象 ID 登记占位，无 backing 物理页。

2. **RMM 直建 64 位 GPU Stage-1 页表与事务版本（`mapping_version`）**
   - 在 **ABI 6** 中，Client 执行 `DRM_IOCTL_PANTHOR_VM_BIND` 不再让 Proxy 代为建表：
     - 有序 bind worker 先等待本地 syncobj 依赖，再持有上下文 `mapping_lock`；
     - Client 调用 `realm_gpu_context_map()` 向 RMM 发起 **`REALM_GPU_MAP_BEGIN -> REALM_GPU_MAP_STEP`（单批最多 `REALM_GPU_BATCH_PAGES = 512` 页）**；
     - RMM 经四阶段状态机（`RESERVE -> APPLY -> COMMIT -> DONE`）在自有表池创建 4 KiB 粒度 64 位 Panthor Stage-1 描述符（属性索引仅允许 `0=NC`、`1=WB R/W`，其余设为 fault）；
     - `COMMIT` 成功并返回递增的 `mapping_version` 后，Client **原地更新本地映射链表并立即 `dma_fence_signal(op->done)`**（绑定完成的权威在 RMM 与 Client 本地，后续异步发送给 Proxy 的 `VM_SYNC` RPC 仅刷新 Proxy 的元数据序列号与版本视图）。
   - **受保护控制 VA 分区**：48-bit GPU VA 空间最末 16 MiB（`GPU_PRIVATE_CONTROL_GPU_VA = 0x0000ffffff000000`）硬编码保留给 RMM 管理的受保护固件控制页、CS Ring 与私有描述符，禁止普通业务 BO 映射到该区间。

---

### 3.2 跨 VM 控制传输与会话配额（`vmshm` + `xshm`）

Client 与 Proxy 之间的通信基于 RMM `xshm` 授权共享通道构建双端环形队列（`client_comm_vmshm.c` <-> `proxy_comm_vmshm.c`），采用固定头结构与 **476 字节载荷上限**（`PANTHOR_VMSHM_COMM_PAYLOAD_LIMIT`）：
- **无静态自报信任**：每条通道在绑定时即由 RMM 记录对端身份，Proxy 通过 `proxy_comm_vmshm_channel_client_vmid(channel)` 反查真实 `owner_vmid`，所有请求首先复制私有副本再解析，防止 TOCTOU 双重读取。
- **消息集精简（`PANTHOR_VMSHM_ABI_VERSION = 6`）**：仅保留 `OPEN/CLOSE_SESSION`、`DEV_QUERY`、`VM_IMPORT/DESTROY/SYNC/GET_STATE`、`BO_IMPORT/DESTROY`、`GROUP_CREATE/DESTROY` 以及 3 个 `RMM_TASK` 动作（`QUIESCE=3`、`DISPATCH_LEASE=6`、`WAIT_HINT=7`）。旧版本中的直接提交或内存共享动作 ID（1/2/4/5）永久退役禁用。
- **防 DoS 资源预算**：Proxy 在每会话强制上限（`64` 全局会话、`8` 会话/Client、`32` VM、`4096` BO、`128` Group）；RMM 同步维护上下文/对象级授权槽与表池边界。

---

### 3.3 任务提交流水线：Stage -> 双路径 Dispatch -> Ready/Launch -> Finish

一笔任务通过 `DRM_IOCTL_PANTHOR_GROUP_SUBMIT` 进入 Client 驱动后（参考 `panthor_client_drv.c` 约 `L2350–L2680` 与 `opencca_gpu_firmware.c` `L2601–L2652`），按 **4 个强序阶段**推进：

```text
[1] GROUP_SUBMIT (Client 内核)
     └─ 等待本地 input syncobj -> 入队有序 workqueue
     └─ 确保 VM_SYNC 对齐 -> 调 RSI STAGE (最多 6 条队列命令快照) -> 获得一次性 token
          │
          ▼
[2] PREPARE 阶段：双路径派发（优先无 Proxy 直通）
     ├─ 快路径: Client 直调 RSI `REALM_GPU_TASK_DISPATCH_LIVE` (携带 token + mapping_version)
     │    ├─ RMM 核验该 Group 硬件锚点已驻留且 `anchor->continue_domain == true`
     │    │    ├─ 返回 5: 已接纳准备/发射 (launch_accepted) ──► 直接跳到 Stage [4] 或完成观察
     │    │    └─ 返回 4: 已准备, 需 Client 执行 READY_LAUNCH ──► 进入 Stage [3]
     │    └─ 返回 0 (Clean Miss, 无副作用, 例如跨Client切换/槽位未激活): 允许回退 Proxy
     │
     └─ 回退路径: Client 发 `DISPATCH_LEASE` RPC 给 Proxy
          └─ Proxy 核对 `sync_sequence` / `mapping_version`, 绑定 context/group
          └─ Proxy 调 RMM `REALM_GPU_TASK_DISPATCH_LEASE` 授予该 token 一次性发射许可
          │
          ▼
[3] READY 阶段 (`REALM_GPU_TASK_READY_LAUNCH`)
     └─ Client 分片调用 RMM 完成数据页缓存交接 (每片 <= 512 项; 返回 -EAGAIN 则让出锁重排)
     └─ 全部就绪后, RMM 向受保护 CS Ring 写入工作项并写 `GLOBAL_DOORBELL` 唤醒 Mali-G610 FW
          │
          ▼
[4] COMPLETE 阶段（辅助提示无权威，RMM FINISH 唯一裁决）
     ├─ (可选调度优化) 单命令任务调至多 1 次 `WAIT_HINT` RPC (Proxy 循环 POLL<=64次 / 200us)
     │                + Client 基于历史 EWMA `private_poll_delay_ns` 做短暂停/观察 NC 提示页
     ├─ 唯一权威入口: Client 调 RSI `REALM_GPU_TASK_FINISH`
     │    ├─ RMM 消费 EL3->Root 中断证据链 + 读新鲜 FW/CS 状态 + 检查 Fault / 写回
     │    ├─ 未完成且遇动态堆扩容事件 -> Client 调 `heap_service` 处理后继续重试 FINISH
     │    └─ 已完成 -> RMM 执行有界 CPU `RETURN` (归还缓存所有权) 并 `RETIRE` 销毁 token
     └─ Client 本地执行 `dma_fence_signal()` + 有界 `irq_work` 批处理 (S8, 上限 64) 唤醒应用
```

**为什么这样设计（两处关键工程巧思）：**
1. **`DISPATCH_LIVE` 锚点续跑机制**：连续提交的同 Group 任务如果尚未被其他 Client 抢占硬件槽位，RMM `FINISH` 会在时间片配额内为该 Group 保留“已排空且可续域的锚点（`continue_domain`）”。下一笔任务通过 `DISPATCH_LIVE` 直接从 Client 进 EL2 RMM 核验并消费该锚点，**彻底省去跨 VM Proxy RPC（`~280 µs` 级）**，这正是 `1170` 能够在 `glmark2` 等高提交率图形负载达到高分的核心硬件-软件协同路径。
2. **中断仅作证据而非完成权威**：物理 GPU 中断（`JOB`/`MMU`/`GPU`）先经过不可信 Host/Proxy 路由，因此 TF-A EL3 在硬件第一时间捕获物理事件和故障地址写入 `ogi_mailbox` / `ogi_fast_view`。Proxy 只能调用受限的 `OBSERVER_POLL` 来建议 Client 何时复查，**绝对无法伪造 `FINISH` 成功或诱导 Client 在设备未静止前提前释放内存或 signal fence**。

---

## 四、实现机制与性能/内存行为的对应关系

理解本架构后，可以直接解释 [02 优化篇](02_PROFILING_AND_OPTIMIZATION.md) 与 [04 实测结果篇](04_CURRENT_RESULTS_AND_MEMORY.md) 中的核心实测现象：

| 实测现象 | 本实现架构中的根因定位 |
| --- | --- |
| **双 Client `glmark2` 表现领先 `virtio-gpu`，高频短请求保持高效率** | 同一 Group 连续图形绘制大量命中 `DISPATCH_LIVE` 快路径绕过 Proxy RPC；`unpublished-prepare` 与 `S8` 本地 `irq_work` 批处理压低了发布和 fence 投递耗时。 |
| **双 Client `ResNet50` 相比 `Native` 延迟上升明显** | 一是私有 NC/WB 缓存交接按页随工作集增大（重模型激活张量高达数百 MiB）；二是双 Client 并发争抢有限硬件槽位导致 `DISPATCH_LIVE` miss 增加、频繁回退 Proxy `DISPATCH_LEASE` 并触发 AS/CSG 切换。 |
| **`1200` 批量 `observer_poll` 使双 Client `ResNet50` 恶化 ~2.5 倍** | 单次进入 RMM 合并 4 次 `OBSERVER_POLL` 读取后，RMM 全局策略锁单次持有更久，且每笔任务的 64 次观察额度被更早耗尽、提示等待回流到 Client 侧重排与长尾延时（见 [02 优化篇](02_PROFILING_AND_OPTIMIZATION.md#22-已验证有效但作为独立候选专项保留的优化)），在重计算多端争用下反而拉长了整体完成延迟。 |
| **每端私有 BO 独立计账，Proxy 内存开销有界且远低于 `virtio-gpu`** | 业务 BO 完全存放在各自 Client RAM 中（受 476/576/768 MiB 配额保护），Proxy 仅需维护少量元数据结构（2 Client 约 `308 MiB` 配额）与 RMM 固定表池，不会将两端的数百 MiB GEM backing 重复驻留在 Host 端。 |
