# GPU 共享 1170 内存优化

双 Client ResNet50 在 640 MiB/端时于预热的 `private_bo_alloc()` 中发生 Guest OOM。同一轮统计显示普通文件缓存已接近耗尽，约 19.6 MiB 空闲 CMA 仍无法供这次普通页分配使用。首要指标是 Guest 私有 BO 高水位及各阶段内存余量，然后才是可以稳定降低的 Guest 容量和 Host 可用内存。 [降档原始记录](#附compact-client-内存实验合并自-gpu_compact_client_memory_20261125md)

## 外部方案与本项目的取舍

| 来源 | 机制 | 与 1170 的关系 |
| --- | --- | --- |
| TensorFlow Lite GPU 内存规划 | 根据张量依赖和生命周期，把互不重叠的中间张量放进同一缓冲或分配区间 | 同一概念适用于 NCNN 的中间张量和算子工作区。固定 NCNN 已在 `lightmode` 下按依赖释放中间张量，并复用块内区间。跟踪 Vulkan 命令持有的引用和可信完成是提前复用的前提。 [TFLite 内存优化](https://blog.tensorflow.org/2020/10/optimizing-tensorflow-lite-runtime.html) |
| NCNN Vulkan 子分配 | 默认 blob 和 workspace 共用分配器。分配器优先用已有块的空闲区间，新块大小取首选块和单次对齐请求的较大值 | 首选块的默认值为 16 MiB。试验提供 4 MiB 的进程内分配器，试图减少尾部余量。单个大型张量仍按实际需要分配。保存原层执行顺序、模型精度和输出校验。 [固定 NCNN 分配器实现](../../build/gpu-normalization-20261114/research/ncnn-trained-source/src/allocator.cpp#L695) |
| Vulkan Memory Allocator | 按用途选内存类型，支持自定义内存池和块内子分配 | 小块减少闲置容量，大块能减少 `vkAllocateMemory` 等调用。现有 NCNN 已有这两个抽象，优先用其构造参数验证取舍。 [VMA 内存类型策略](https://gpuopen-librariesandsdks.github.io/VulkanMemoryAllocator/html/choosing_memory_type.html) |
| Lavin 与 Gray 的 Winograd 卷积 | 使用小块变换降低 3×3 卷积的乘法复杂度，变换单元尺寸也决定每个滤波器的变换系数数目 | F(2,3) 与 F(4,3) 的权重格式不同。固定模型的具体分支和可去除权重由 NCNN 运行规则确定。 [CVPR 2016 论文](https://openaccess.thecvf.com/content_cvpr_2016/html/Lavin_Fast_Algorithms_for_CVPR_2016_paper.html) |
| vDNN | 在训练期间将部分激活张量迁出 GPU，使用时搬回 | RK3588 GPU 与 CPU 使用同一系统 DRAM，单靠在二者之间复制不能降低 Host 总占用。跨信任域存储还涉及 Realm 的数据机密性、完整性和可信完成。此轮未采用迁出。 [vDNN 论文](https://arxiv.org/abs/1602.08124) |

固定 NCNN 的模型上传按累计上传量达到 256 MiB 分批。累计值同时包括直接写到可映射设备内存的数据和经 staging 上传的数据。压低阈值前需要看到实际 staging 的存活峰值，否则可能只增加提交和同步。 [上传分支](../../build/gpu-normalization-20261114/research/ncnn-trained-source/src/command.cpp#L2554) · [分批条件](../../build/gpu-normalization-20261114/research/ncnn-trained-source/src/net.cpp#L1867)

## 项目历史证据

| 设计 | 已验证的收益 | 证据边界 |
| --- | --- | --- |
| 将 GPU BO 从连续分配改成分段后备 | 历史单端 1080p 的池从 512 MiB 降到 192 MiB，能继续运行原场景 | 两个历史运行的 Realm/CMA 与绑核也有变化。内存池差额有配置证据，性能只记录组合结果。 分段 BO 报告 |
| 共享挂接成功后释放源池之外的旧目标后备 | 单端历史 ResNet50 直接核对释放 384 MiB 的旧目标页 | 现有 VMM 已包括回收。历史图形同条件得分 1158→1157，模型耗时变化尚未隔离。 [旧后备回收报告](../archive/20261117/GPU_SHARED_MEMORY_RECLAIM_20261022.md#实现原理) |
| 1170 私有 BO 与 Proxy 元数据分离 | 数据页在 Client 分配，Proxy 只保留授权句柄和协议状态。控制池独立，每端约 8 MiB | GEMM128 的 Client BO 高水位 10.58 MiB/端，包含驱动工作区。模型权重及推理工作区按各自负载计量。 [GEMM128 实测](#附gemm128-bo-内存对比合并自-gpu_gemm128_bo_memory_comparison_20261125md) |
| 调整 CMA 和 DMA bounce 缓冲容量 | 单端 720p 从 476 降到 452 MiB，历史 1170→实测 1170 | 双端 ResNet50 在 696 MiB/端通过两批，680 MiB 独立复验 OOM。696 档的 Host 低点没有改善，尾延迟稳定性仍待核验。 [紧凑配置](#附compact-client-内存实验合并自-gpu_compact_client_memory_20261125md) |

## 本轮试验

复用冻结 1170 的 BO 计数版 Client、Proxy、RMM 和固定真实权重，对两端 ResNet50 各运行 5 次预热和 20 次正式推理。基线使用 NCNN 默认首选块，候选使用 `--blob-block-mib 4` 创建工作区分配器。记录 Guest 加载、预热、执行等阶段最低余量、Client BO 高水位、Host 采样低点、整批时间及单次 P95。按同配额对照后再决定是否尝试降档。此改动作用在 Guest 进程内，BO 授权、硬件映射、完成检查和页释放路径沿用 1170。 [镜像准备入口](../../scripts/run/prepare-gpu-model-memory.py)

| 双 Client · 768 MiB/端 | 16 MiB 默认块 | 4 MiB 候选块 |
| --- | ---: | ---: |
| 每端 BO 峰值 | 485.82 MiB | 481.82 MiB |
| 两批中执行期 Guest 最低可用 | 43.1 / 47.8 MiB | 51.3 / 51.6 MiB |
| Host 最低可用 | 1268.1 / 1236.4 MiB | 1270.8 / 1230.9 MiB |
| 双端整批 | 143.889 / 154.818 s | 144.682 / 152.231 s |
| 双端合并 P95 | 2991.613 / 3430.878 ms | 2910.694 / 3292.365 ms |

每端 BO 峰值少 4 MiB（约 0.82%）。两批整批耗时变化 +0.55% 和 −1.67%。各配置的两批都复用同一次启动，已有样本支持记录这两轮的结果，长期波动和可降档幅度还需复验。两个试次均退出 0，完整数值校验、任务观察/IRQ 检查和运行载荷恢复通过。保留 4 MiB 作为实验参数，默认值沿用 16 MiB。两次配置均未运行新的 glmark，复用此前已完成 720p 复验的 BO 计数版 Client。 [基线运行](../../build/lab-runs/gpu-wide-ml-bo-baseline-20261125-r2/result.json) · [候选运行](../../build/lab-runs/gpu-wide-ml-bo-blob4-20261125-r1/result.json) · [基线 Client BO 日志](../../build/lab-runs/gpu-wide-ml-bo-baseline-20261125-r2-resnet50-m768/realm-2.log) · [候选 Client BO 日志](../../build/lab-runs/gpu-wide-ml-bo-blob4-20261125-r1-resnet50-m768/realm-2.log)

首次基线在 Pi SSH 认证阶段退出。调用命令中的口令回退变量展开多了一个右花括号，修正后重新通过认证并完成正式运行，首次尝试保留。 [失败记录](../../build/lab-runs/gpu-wide-ml-bo-baseline-20261125-r1/result.json)

## 固定形状的卷积权重

NCNN Vulkan 会为符合条件的 3×3 卷积准备并上传两种 Winograd 权重。执行时根据实际输入经过 padding 的宽高、设备类型和协作矩阵状态选择一种。当前实验显式关闭 FP16，协作矩阵分支也要求启用 FP16。对固定 ResNet50 224×224 输入，按转换文件的形状与移动端尺寸判断，58×58、30×30 和 16×16 的 13 层选择 F(4,3)，9×9 的 3 层选择 F(2,3)。 [转换源](../../build/gpu-normalization-20261114/research/resnet50-converted/resnet50_v1_12.pnnx.param) · [选择规则](../../build/gpu-normalization-20261114/research/ncnn-trained-source/src/layer/vulkan/convolution_vulkan.cpp#L1690)

按每层输入通道 × 输出通道 × 未使用的变换系数数 × 4 字节估算，省去的权重载荷约为 136.75 MiB/端。其中 F(4,3) 有 36 项，F(2,3) 有 16 项。构建时逐层比对 PNNX 与 NCNN 的 53 个卷积参数签名，给通过检查的 16 层设置掩码。实验库仅替换两个对象文件。执行时按原规则重算分支，与预留的权重格式不一致时返回错误。固定输入的数值校验与原来的程序相同。 [构建和镜像回读](../../build/gpu-ml-memory-winograd-20261125/prepare.py) · [分支校验源码](../../build/gpu-ml-memory-winograd-20261125/convolution_vulkan.cpp#L1692) · [逐层清单与哈希](../../build/gpu-ml-memory-winograd-20261125/manifest.json)

| 双 Client ResNet50，768 MiB/端 | 原 NCNN | 定形候选 | 变化 |
| --- | ---: | ---: | ---: |
| 每端 BO 峰值 | 485.82 MiB | 353.73 MiB | −132.09 MiB（−27.2%） |
| 两批 Guest 执行期最低可用 | 43.1 / 47.8 MiB | 140.6 / 150.7 MiB | +97.5 / +102.9 MiB |
| 双端整批 | 143.889 / 154.818 s | 119.787 / 125.494 s | −16.8% / −18.9% |
| 双端合并 P95 | 2991.613 / 3430.878 ms | 2633.002 / 2871.340 ms | −12.0% / −16.3% |
| Host 最低可用 | 1268.1 / 1236.4 MiB | 1355.6 / 1248.6 MiB | +87.5 / +12.2 MiB |

同配额下，实测 BO 峰值与理论权重差额的量级接近。跨两批、四个 Client 样本，GPU 模型装载由 61.31–65.33 s 降至 44.96–45.47 s。该计时包含 GPU 模型的读入、权重变换、缓冲分配和上传。设备准备与 CPU 参考计算单独计时。正式推理在装载和预热结束后测量，每端均值从 2.71–3.19 s 变为 2.47–2.72 s。原参数在 640 MiB/端曾发生 Guest OOM，说明较大的工作集也会限制部署容量。现有结果没有分别计出 GPU 内核执行、内存带宽竞争及排队对正式推理延迟的贡献。 [基线阶段计时](../../build/lab-runs/gpu-wide-ml-bo-baseline-20261125-r2-resnet50-m768/summary.json) · [候选阶段计时](../../build/lab-runs/gpu-wide-ml-bo-winograd-20261125-r1-resnet50-m768/summary.json)

Host 低点还包含 Guest 以外的驻留和缓存，按各次原始采样读取。两侧按同一工作完成窗口对照，单方案两批复用同一次启动。定形候选通过数值校验及已有任务观察和 IRQ 检查，退出 0，原载荷已恢复。该轮为固定模型试验，无新增 glmark 性能测量。 [768 MiB 命令和退出码](../../build/lab-runs/gpu-wide-ml-bo-winograd-20261125-r1/result.json) · [定形 BO 日志](../../build/lab-runs/gpu-wide-ml-bo-winograd-20261125-r1-resnet50-m768/realm-2.log) · [载荷恢复](../../build/lab-runs/gpu-wide-ml-bo-winograd-20261125-r1-runtime-restore/runtime-restore.json)

同一镜像降到 640 MiB/端后，两轮均通过全部输出、已有任务观察和 IRQ 检查，退出 0。每端私有 BO 峰值仍是 353.73 MiB，Guest 执行期最低余量为 64.1 / 52.1 MiB，Host 最低可用为 1504.4 / 1487.3 MiB。双端整批为 123.024 / 132.155 s，P95 为 2818.935 / 3434.070 ms。对比原 NCNN 的 768 MiB/端，配额少 128 MiB/端，整批两轮均缩短，第二轮 P95 与原配置基本相同。原 NCNN 在已记录的双端 640 MiB 对照中于预热发生 OOM。 [640 MiB 命令和退出码](../../build/lab-runs/gpu-wide-ml-bo-winograd-m640-20261125-r1/result.json) · [640 MiB 原始结果](../../build/lab-runs/gpu-wide-ml-bo-winograd-m640-20261125-r1-resnet50-m640/summary.json) · [原 640 MiB 失败记录](../../build/lab-runs/gpu-wide-extended-budget-shared-20261124-r1-resnet50-m640/verified-realm-1.log)

608 MiB/端沿用 28 MiB CMA、16 MiB SWIOTLB 时也通过两批。Guest 执行期最低余量为 44.9 / 35.8 MiB，整批为 124.253 / 129.312 s，P95 为 2889.201 / 3641.590 ms。第二轮 P95 比 640 MiB 高约 6.0%，待同档独立复验。下一对照沿用同一 608 MiB 配额，只有启动预留切换到已有的 12 MiB CMA 和 8 MiB SWIOTLB。 [608 MiB 普通预留](../../build/lab-runs/gpu-wide-ml-bo-winograd-m608-20261125-r1/result.json)

608 MiB/端切换已有紧凑预留后，两批均通过。板端实际下发的 Client CMA 为 12 MiB，SWIOTLB 为 8 MiB，模型加载未见 SWIOTLB 饱和。每端 BO 峰值仍为 353.73 MiB。执行期 Guest 最低可用 40.2 / 42.0 MiB，Host 最低可用 1562.9 / 1551.1 MiB。整批为 125.816 / 130.922 s，合并 P95 为 2923.743 / 3305.518 ms。与原版 768 MiB/端试次相比，每端少配置 160 MiB（20.8%），两批整批分别缩短约 12.6% 和 15.4%，P95 分别下降约 2.3% 和 3.7%。每档两批复用同一次启动，性能结论限定于本次实测。 [608 MiB 紧凑命令和退出码](../../build/lab-runs/gpu-wide-ml-bo-winograd-m608-compact-20261125-r1/result.json) · [实际预留及模型结果](../../build/lab-runs/gpu-wide-ml-bo-winograd-m608-compact-20261125-r1-resnet50-m608/summary.json)

576 MiB/端继续沿用紧凑预留，两次独立启动各通过两批。首次每端 BO 峰值为 353.73 MiB，执行期 Guest 最低可用 55.2 / 50.1 MiB，Host 最低可用 1625.2 / 1625.1 MiB。整批为 125.966 / 131.739 s，合并 P95 为 2935.009 / 3431.394 ms。独立复验两批整批为 129.653 / 136.480 s，合并 P95 为 3180.860 / 3649.113 ms，执行期 Guest 最低可用 54.9 / 60.0 MiB，Host 最低可用 1618.6 / 1609.7 MiB。较原 768 MiB/端配置少 192 MiB/端（25%），四批整批均缩短。复验的两批 P95 分别比原参数试次高 6.3% 和 6.4%。 [首次命令和退出码](../../build/lab-runs/gpu-wide-ml-bo-winograd-m576-compact-20261125-r1/result.json) · [首次阶段数据](../../build/lab-runs/gpu-wide-ml-bo-winograd-m576-compact-20261125-r1-resnet50-m576/summary.json) · [独立复验退出码](../../build/lab-runs/gpu-wide-ml-bo-winograd-m576-compact-20261125-r2/result.json) · [复验阶段数据](../../build/lab-runs/gpu-wide-ml-bo-winograd-m576-compact-20261125-r2-resnet50-m576/summary.json)

544 MiB/端使用同一定形镜像和紧凑预留，两批数值、既有任务观察与 IRQ 检查通过，子试次退出 0。GPU 实测 594 MHz，每端私有 BO 峰值仍是 353.73 MiB。执行期 Guest 最低可用为 17.3 / 25.6 MiB，整批为 186.667 / 191.517 s，合并 P95 为 5677.379 / 6203.380 ms。四个 Client 样本的模型装载仍在 44.83–45.40 s，正式推理均值升至 5.02–5.51 s。相对独立复验的 576 MiB，整批增加 44.0% / 40.3%，Host 最低可用反而升至 1679.0 / 1676.5 MiB。该档保留为达到容量但性能退化的边界，现有采样未拆分 Guest 回收、GPU 执行和排队时间。 [544 MiB 命令和退出码](../../build/lab-runs/gpu-wide-ml-bo-winograd-compact-20261125-r3-resnet50-m544/parameter-command.json) · [544 MiB 阶段数据](../../build/lab-runs/gpu-wide-ml-bo-winograd-compact-20261125-r3-resnet50-m544/summary.json)

512 MiB/端使用同一镜像和紧凑预留。两端完成 GPU 模型装载，Client 2 在首次预热为私有 BO 分配普通页时触发 Guest OOM，应用退出 137，子试次及整轮退出 1。另一端返回正确结果。Host 内核健康检查和默认载荷恢复通过。 [512 MiB 命令和退出码](../../build/lab-runs/gpu-wide-ml-bo-winograd-compact-20261125-r3-resnet50-m512/parameter-command.json) · [Guest OOM 堆栈](../../build/lab-runs/gpu-wide-ml-bo-winograd-compact-20261125-r3-resnet50-m512/realm-2.log#L359) · [批次退出码](../../build/lab-runs/gpu-wide-ml-bo-winograd-compact-20261125-r3/result.json)

保留定形权重作为固定 FP32 224×224 ResNet50 的可复现实验。它在相同 Guest 配额下同时降低 BO 峰值、整批耗时和 P95。608 MiB/端是本轮两批整批与 P95 均优于原版的最低实测配额，证据来自一次启动。576 MiB 两次启动均完成，复验的尾延迟增加。544 MiB 和 512 MiB 用于记录性能与容量边界。候选在 Client 用户态减少权重变换和上传，原有逐任务授权、GPU 映射、完成及回收仍由 1170 运行载荷执行。

## 复现

用已校验的阶段采样基础镜像、固定 NCNN SDK 和固定 PNNX 转换文件重建载荷。构建入口检查原始图、形状记录及 NCNN 来源的哈希，应用已测补丁，重新链接探针，并回读镜像内的二进制和模型参数。重建的探针、NCNN 静态库与定形参数的 SHA-256 均与板端已测件一致。ext4 镜像整体哈希会随构建时写入的文件系统元数据变化。 [构建入口](../../scripts/run/prepare-gpu-resnet50-winograd.py) · [固定 NCNN 补丁](../../GPU-SFTP/tests/ncnn-bench/resnet50-fixed-winograd.patch) · [重建核对](../../build/gpu-ml-memory-winograd-rebuild-20261125/manifest.json)

```bash
python3 scripts/run/prepare-gpu-resnet50-winograd.py build/resnet50-winograd-rebuild
```

复现受控负载时使用定形镜像及其哈希清单，选择运行包中的 `compact.json`（608 MiB/端）或 `frontier.json`（576 MiB/端），由 `lab-run.py` 独占运行 `run-gpu-extended-cohort.py` 的 `shared` 路线，并设置 `GPU_COMPACT_CLIENT_MEMORY=1`。模型定形、块大小和启动配额均保留在试验载荷内。安全验收限于本次执行的正常路径、任务观察与 IRQ 检查，冻结主版本仍使用原运行载荷。 [运行包](../../build/gpu-ml-memory-winograd-m608-compact-20261125/) · [板端已测镜像和模型哈希](../../build/gpu-ml-memory-winograd-20261125/manifest.json)

本轮结束时已复核各试次的默认运行载荷、CPU 与 GPU 驱动、挂载和进程状态。板端临时定形镜像完成哈希与引用核验后已回收约 517 MiB。控制机留存了经过校验的板端已测镜像、构建来源和原始日志，回收了两份本机重建副本。 [默认载荷恢复](../../build/lab-runs/gpu-wide-ml-bo-winograd-compact-20261125-r3-runtime-restore/runtime-restore.json) · [板端镜像回收](../../build/lab-runs/gpu-wide-ml-winograd-reclaim-20261125-r2/rootfs-reclaim.json)


---

## 附：720p BO 内存对比（合并自 GPU_720P_BO_MEMORY_COMPARISON_20261125.md）

# 双 Client 720p GPU BO 内存补测

RK3588 双 Client，每端 476 MiB，完整 1280×720 glmark2 共 33 个场景，GPU 实际运行频率 594 MHz。共享使用 protected hVHE，virtio 使用 nVHE 和硬件 virgl。共享仅临时替换带 BO 计数的 1170 Client 镜像。virtio 使用原 Host 和 Guest 镜像，通过独立 tracefs 实例记录 Panthor BO 创建、成功获取后备页、清除及销毁事件。

| 内存项目（MiB） | GPU 共享 1170 | virtio-gpu virgl |
| --- | --- | --- |
| Client Guest 配额 | 476 / 476，共 952 | 476 / 476，共 952 |
| 渲染期间 Guest 最低可用 | 166.4 / 168.6 | 292.2 / 290.3 |
| Guest glmark2 RSS 峰值 | 194.4 / 195.0 | 142.2 / 142.3 |
| GPU 任务 BO 后备峰值 | Client 私有页，113.1 / 111.1 呈现各端独立高水位 | Host Panthor，双端同时 323.2。其中 QEMU 创建 160.9 / 160.4，内核工作线程创建 2.0 |
| Proxy Realm | 配额 308，Firecracker PSS 20.7，完整私有驻留未采 | 渲染后端在 QEMU 进程内 |
| Guest 与 Proxy 通信 | 8.004/端，共 16.008，Proxy 提供源页 | virtqueue 与传输缓冲未单列 |
| GPU 固件控制区 | Proxy 提供 16，由可信 GPU 服务使用 | Host Panthor 管理，未单列 |
| RMM | 静态 BSS 41.4，其中已核算 GPU 结构 25.4 | GPU 任务状态由 Host 后端与驱动管理 |
| Host 上 Client VMM 的 PSS | Firecracker 36.5 / 36.5，共 73.0。KVM 另持有 Realm 私有后备 | QEMU 409.1 / 414.7，共 823.7。其中匿名 740.7、文件 75.2、共享内存 7.8 |
| Host 最低可用 | 1982.9 | 2035.9 |
| Host 可用内存降幅 | 1105.1 | 1100.6 |

共享页计数按已实际分配的 4 KiB 私有页累计。已缓存 BO 和延迟释放 BO 保持入账直至 `free_backing()`。两端独立峰值分别为 28946 和 28442 页，缺少同一时刻的共享合计值。Host Panthor 样本从 Panthor 绑定后开始，覆盖本轮跟踪到的 shmem GEM 后备。任务下发前 93.9 MiB，渲染峰值 323.2 MiB，高于下发前 229.3 MiB，应用结束时 166.8 MiB，VM 退出后跟踪对象回到 0。Panthor 绑定前后的固定资源、外部导入后备、驱动页表和用户态分配未单独计入这个 BO 账本。内核探针计数与采集逐项相符，创建、取页和销毁各 2627 次，purge 为零，无丢失或跳过。预算、PSS、BO 后备和整机可用量分别读数，通信和固件控制后备来自 Proxy 配额。 [Client 0 峰值](../../build/lab-runs/gpu-wide-bo-shared-720p-20261125-r1-720p/realm-1.log#L1339) · [Client 1 峰值](../../build/lab-runs/gpu-wide-bo-shared-720p-20261125-r1-720p/realm-2.log#L1361) · [virtio BO 汇总](../../build/lab-runs/gpu-wide-bo-virtio-720p-20261125-r2-720p/bo-accounting-summary.json) · [采集状态](../../build/lab-runs/gpu-wide-bo-virtio-720p-20261125-r2-720p/backend-bo-trace-status.json)

| 目的 | 同条件对照 → 本次 | 分差 | 条件差异 | 运行证据 | 判定 |
| --- | --- | --- | --- | --- | --- |
| Client 私有 BO 计数 | 710 / 643 → 710 / 641 | 0 / −2，0% / −0.31% | Client 诊断镜像增加 BO 统计，Proxy、固件和负载复用 | `gpu-wide-bo-shared-720p-20261125-r1`，退出 0，两端 validation 26/1/6 | 保留诊断证据 |
| Host Panthor BO 计数 | 71 / 72 → 71 / 71 | 0 / −1，0% / −1.39% | Host 加入 tracefs 采样，Guest 镜像和负载复用 | `gpu-wide-bo-virtio-720p-20261125-r2`，退出 0，两端 validation 27/0/6 | 保留诊断证据 |

Client 首次构建因默认内置固件目录缺文件失败。改用冻结构建目录中哈希匹配的 Mali 固件后增量构建通过。Virtio 首次启动在注册探针时失败，未运行 glmark2，退出 1。改用 tracefs 支持的非截断写入方式后通过。两轮正式测试均核验 VM 退出、Host 内核健康和恢复。RK 恢复 protected hVHE、pmthor 和原 CPU 集合，挂载集合一致。 [共享命令](../../build/lab-runs/gpu-wide-bo-shared-720p-20261125-r1/result.json) · [共享运行载荷恢复](../../build/lab-runs/gpu-wide-bo-shared-720p-20261125-r1-runtime-restore/runtime-restore.json) · [virtio 首轮失败](../../build/lab-runs/gpu-wide-bo-virtio-720p-20261125-r1-720p/backend-result.json) · [virtio 命令](../../build/lab-runs/gpu-wide-bo-virtio-720p-20261125-r2/result.json) · [virtio 启动栈恢复](../../build/lab-runs/gpu-wide-bo-virtio-720p-20261125-r2-restore/stack.json)


---

## 附：Compact Client 内存实验（合并自 GPU_COMPACT_CLIENT_MEMORY_20261125.md）

# GPU 共享 1170 的 Client 内存预留

## 归因

双 Client ResNet50 的 1170 在每端 704 MiB 通过两轮，在 640 MiB 的预热中触发 Guest OOM。virtio-gpu 通过最低已测的每端 476 MiB。同为每端 768 MiB 时，1170 的 Host 最低可用 1227.4 MiB，virtio-gpu 为 907.2 MiB。两条路线把模型和图形后端的数据分布在不同位置，Guest 配额和整机内存低点都要测量。System Realm 在同档位的 Guest 执行期最低可用 55.7 MiB，接近 1170 的 55.4 MiB。共同使用的 Guest PanVK 和模型工作集值得单独归因。 [三路线实测](../archive/20261124/GPU_EXTENDED_THREE_WAY_COMPARISON_20261124.md#模型内存和回收)

640 MiB 首次 OOM 的发起点为 `private_bo_alloc()` 的普通页分配。此时尚未为正在创建的 BO 调用 RMM 注册。该 Client 的 `CmaFree` 为 20080 KiB，普通非移动页分配无法把空闲 CMA 计作可用供给。该进程约有 332132 KiB file RSS 和 46956 KiB anon RSS，光凭 RSS 无法拆出 DRM 映射、普通文件和驱动持有的页。退出时该工作负载的 DRM 文件记录两次 BO 缓存 miss、零 hit。该计数缺少缓存占用峰值。 [OOM 串口](../../build/lab-runs/gpu-wide-extended-budget-shared-20261124-r1-resnet50-m640/verified-realm-1.log) · [冻结 Client BO 源码](../../build/gpu-normalization-20261114/phase2/matched-guests-r1/workspace/Linux-Guest-GPU/drivers/char/realm_gpu.c)

Client 用普通私有页存放数据 BO，Proxy 的 BO 导入保存句柄及归属元数据。旧 VMM 的重复后备页回收已经有独立证据，当前方案继续使用原 VMM。Linux SWIOTLB 在受保护 VM 里处理普通设备 DMA 的 bounce 缓冲。本轮选择测量固定缓冲容量，动态 SWIOTLB 会引入新的内存转换与分配路径。Graviton 的 GPU 保护设计也将受信数据路径和传输缓冲分开，支持把注意力放在缓冲容量及生命周期上。其 NVIDIA 原型的开销数字只适用于论文的设备与加密传输设计。 [冻结 Proxy 导入源码](../../build/gpu-normalization-20261114/phase2/matched-guests-r1/workspace/Linux-Guest-GPU/drivers/gpu/drm/panthor-proxy/panthor_proxy_drv.c) · [旧后备页回收](../archive/20261117/GPU_SHARED_MEMORY_RECLAIM_20261022.md) · [Linux SWIOTLB](https://docs.kernel.org/core-api/swiotlb.html) · [Graviton, OSDI 2018](https://www.usenix.org/conference/osdi18/presentation/volos)

## 候选与试验

候选 `--compact-client-memory` 对已绑定 Client 使用 12 MiB CMA。2049 页控制池约 8 MiB，配置留约 4 MiB 对齐及运行余量。第一组尝试 4 MiB SWIOTLB，将常规 720p 配额从 476 MiB 降为 448 MiB。完整 33 场景得 1169 分，较历史验收的 1170 分低 1 分（0.085%），退出 0，validation 为 26 项通过、1 项已知例外、6 项无判据。两次测试均使用冻结的 1170 GPU 载荷，本轮更换了测试 runner 和 Client 内存配置，分差只描述两次实测。ResNet50 首次加载权重时两端出现 `swiotlb buffer is full`，因此撤回 4 MiB。下一组试验使用 8 MiB，计划每 Client 减少 24 MiB，总预算随两项预留同步调整。原有 Client 和 Proxy Image、固件、设备树、驱动、控制池页数及数据 BO 路径使用同一冻结载荷。 [控制端入口](../../scripts/run/run-realm-xshm.py) · [板端分配](../../GPU-SFTP/tests/realm-xshm/run-realms.py) · [初次 720p 原始结果](../../build/lab-runs/gpu-wide-compact-720p-20261125-r1/summary.json)

模型首轮两端以 676 MiB 启动，但实验适配器的 NCNN 分支仍返回了 28 MiB CMA。该轮两端预热 OOM，应用退出 137，外层退出 1。这个 OOM 对应实际配置。4 MiB SWIOTLB 饱和在模型读取阶段另有日志证实。已合并适配器的 GLES 和 NCNN 配置分支，后续对照直接核对每端启动参数。 [首轮退出及其设置](../../build/lab-runs/gpu-wide-compact-model-20261125-r1-resnet50-676/result.json) · [首轮运行日志](../../build/lab-runs/gpu-wide-compact-model-20261125-r1-resnet50-676/controller.log)

先做完整 720p，同条件复验分数、33 个场景及验证结果、DMA 错误和清理。通过 1000 分门槛后再测双 Client 正常计算、既有权限与完成检查以及 ResNet50 降档。ResNet50 对照固定真实权重、每端五次预热和二十次正式执行，比较单次 P95、双端墙钟、输出验收、Host 和 Guest 内存。统计分数及耗时变化时保留轮间波动。原始 Guest 日志用于检查块设备读负载下的 bounce 缓冲容量。

## 8 MiB SWIOTLB 结果

| 试验 | Client 配额 | 成绩或双端墙钟 | 每批 40 笔合并 P95 | Host 最低可用 | 结果 |
| --- | ---: | ---: | ---: | ---: | --- |
| 历史单端 720p | 476 MiB | 1170 | | | 冻结基线 |
| 紧凑单端 720p | 452 MiB | 1170 | | 2481.1 MiB | 33 场景，退出 0 |
| 历史双端 ResNet50 | 704 MiB | 149.870 / 159.337 s | 3470.651 / 3878.056 ms | 1399.5 / 1350.3 MiB | 两批输出通过 |
| 本轮双端 ResNet50 对照 | 704 MiB | 149.876 s | 3201.377 ms | 1387.3 MiB | 首批通过，第二批一端预热 OOM，外层退出 1 |
| 紧凑双端 ResNet50 | 680 MiB | 152.623 / 152.857 s | 3274.355 / 3833.303 ms | 1411.0 / 1406.1 MiB | 首次启动两批通过，独立复验一端预热 OOM |
| 紧凑双端 ResNet50 | 696 MiB | 148.347 / 150.759 s | 3128.033 / 3643.784 ms | 1369.1 / 1369.5 MiB | 两批输出通过，退出 0 |

720p 同为 1280×720、实际 GPU 594 MHz，1170 → 1170，差 0 分（0%）。新轮在 452 MiB 下完成 342.290 s 正式区间，validation 26 通过、1 项已知例外、6 项无判据。两次使用同一冻结的内核和固件，本轮使用支持紧凑配置的 runner。该轮未观察到 SWIOTLB 饱和。板端 runner 恢复，Host 内核健康检查通过。 [紧凑 720p 汇总](../../build/lab-runs/gpu-wide-compact-720p-20261125-r2/summary.json) · [命令、退出码](../../build/lab-runs/gpu-wide-compact-720p-20261125-r2/result.json)

680 MiB 前两批在同一次 Realm 启动中运行，均通过全部 1000 项输出的数值对照。预热阶段 Guest `MemAvailable` 最低分别为 12、88 KiB，正式区间最低为 2208、40 KiB。独立启动复跑时一端在预热 OOM，退出 137，外层退出 1，撤回该档作为推荐配额。 [704 MiB 完整首批和失败记录](../../build/lab-runs/gpu-wide-compact-model-reference-20261125-r1-resnet50-704/summary.json) · [680 MiB 首次通过](../../build/lab-runs/gpu-wide-compact-model-20261125-r2-resnet50-680/summary.json) · [680 MiB 复验失败](../../build/lab-runs/gpu-wide-compact-model-20261125-r3-resnet50-680/realm-2.log)

696 MiB 每端比 704 MiB 参考配置少 8 MiB（1.14%），每端缩减的 24 MiB 预留中另外 16 MiB 用来容纳 Guest 工作集。相对本轮 704 MiB 成功首批，两批墙钟分别变化 −1.529 s（−1.02%）和 +0.883 s（+0.59%），P95 分别变化 −73.344 ms（−2.29%）和 +442.407 ms（+13.82%）。首批对首批的结果接近，现有重复次数不足以排除尾延迟变化。696 MiB 预热最低可用 3.56 / 7.52 MiB，执行期 5.88 / 4.07 MiB。Host 采样低点没有改善，双端配置预算减少 16 MiB 与整机实测应分别解读。保留 696 MiB 作为一次独立启动、两批通过的可选档。 [696 MiB 命令及退出码](../../build/lab-runs/gpu-wide-compact-model-20261125-r4-resnet50-696/parameter-command.json) · [696 MiB 原始结果](../../build/lab-runs/gpu-wide-compact-model-20261125-r4-resnet50-696/summary.json)

通过的 680 和 696 MiB 试次均完成了会话限额、Client 任务观察、IRQ 自检和 Proxy 事件声明检查，原始日志中未见 SWIOTLB 饱和。离线矩阵的冻结载荷校验通过，当前开发树产生 76 项范围内通过、12 项失败、4 项未验证，退出 1。失败来源包括现有 RMM 测试的编译输入以及静态写入计数断言。候选的改动范围为两个测试 runner 的启动配额，物理安全结论限定于本轮直接执行的检查。 [离线矩阵](../../build/security-runs/gpu-compact-client-memory-offline-20261125-r1/summary.json) · [硬件运行与恢复](../../build/lab-runs/gpu-wide-compact-model-20261125-r4/result.json)

进一步降低配额需要定位每一阶段的已映射 BO 页、未映射 BO 页、缓存空闲页和退役待释放页。经正常生命周期释放引用并由 RMM 确认空闲的缓存页可以评估压力回收。模型张量和 staging 若占主要份额，可对照两条保护路径采用的 ncnn/Vulkan 分配策略，量化不同方案导致的装载或拷贝开销。

本轮保持紧凑配置为显式选项。最后一轮恢复了板端 1170 默认运行载荷，临时模型镜像在校验控制机保留副本及板端哈希后回收了约 517 MiB。 [运行载荷恢复](../../build/lab-runs/gpu-wide-compact-model-20261125-r4-runtime-restore/runtime-restore.json) · [临时镜像回收](../../build/lab-runs/gpu-wide-compact-reclaim-20261125-r1/rootfs-reclaim.json)


---

## 附：GEMM128 BO 内存对比（合并自 GPU_GEMM128_BO_MEMORY_COMPARISON_20261125.md）

# 2–4 Client GEMM128 内存补测

RK3588 Mali-G610，GEMM128，每端 476 MiB，每批每端预热 5 次、正式 30 次。每档三批使用同一组 VM，所有结果通过数值校验。复用上一轮的工作负载和 BO 诊断镜像。共享使用 protected hVHE，virtio 使用 nVHE 和硬件 virgl。该轮为内存诊断，无新增 glmark 性能测量。 [原 GEMM128 实测](../archive/20261124/GPU_EXTENDED_THREE_WAY_COMPARISON_20261124.md#14-client-三路线对照) · [BO 诊断来源](#附720p-bo-内存对比合并自-gpu_720p_bo_memory_comparison_20261125md)

| 项目（MiB） | 共享 1170 · 2 Client | 共享 1170 · 3 Client | 共享 1170 · 4 Client | virtio virgl · 2 Client | virtio virgl · 3 Client | virtio virgl · 4 Client |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Host 空闲 → 运行最低可用 | 3086.4 → 2327.3 | 3060.8 → 2038.1 | 3088.3 → 1760.2 | 3141.8 → 2432.5 | 3089.6 → 2105.3 | 3134.7 → 1782.5 |
| Host 可用内存降幅 | 759.1 | 1022.7 | 1328.1 | 709.3 | 984.2 | 1352.2 |
| Client Guest RAM 配额 | 952 | 1428 | 1904 | 952 | 1428 | 1904 |
| GEMM 纹理请求量 | 0.75 | 1.125 | 1.50 | 0.75 | 1.125 | 1.50 |
| GPU BO 后备峰值 | Client 独立峰值 10.58/端 | Client 独立峰值 10.58/端 | Client 独立峰值 10.58/端 | Host 同时峰值 135.44 | Host 同时峰值 200.82 | Host 同时峰值 266.00 |
| Host Panthor BO 在任务下发前 → 峰值 | Client 后备 | Client 后备 | Client 后备 | 93.12 → 135.44（+42.32） | 138.09 → 200.82（+62.73） | 186.34 → 266.00（+79.67） |
| Client 与 Proxy RPC 控制池 | 16.008 | 24.012 | 32.016 | virtqueue 与传输分配未单列 | 同双端 | 同双端 |
| Proxy 提供的受保护 GPU 固件控制区 | 16.0 | 16.0 | 16.0 | Host 驱动资源未单列 | 同双端 | 同双端 |
| Proxy Realm 配额 / VMM PSS | 308 / 20.7 | 348 / 20.5 | 388 / 20.4 | virgl 在 QEMU 内 | 同双端 | 同双端 |
| Client VMM 可见 PSS 合计 | 73.2 | 108.8 | 145.5 | 600.0 | 853.1 | 1107.2 |
| 其中 QEMU Guest RAM 映射 PSS | Realm 私有后备未分账 | 同双端 | 同双端 | 348.0（58.0%） | 512.0（60.0%） | 676.0（61.1%） |
| 其中 QEMU 其余映射 PSS | — | — | — | 252.0（42.0%） | 341.1（40.0%） | 431.2（38.9%） |
| RMM 静态 BSS，含已核算的 GPU 结构 | 41.4，其中 25.4 | 共用同一全局容量 | 共用同一全局容量 | GPU 任务状态由 Host 后端管理 | 同双端 | 同双端 |

纹理请求量为每端两张 R32F 输入加一张 RGBA32F 输出，共 0.375 MiB。共享 BO 读各端实际分配的 4 KiB 私有页高水位。virtio 以 Panthor 绑定后采到的 shmem GEM 对象记账，每组同一时刻求和。双端、三端分别记录 335、502 笔创建、取页和销毁，各组事件数逐项相等，零丢失，退出后跟踪 BO 回到零。BO 统计范围见 720p 诊断说明。 [双端 BO 原始汇总](../../build/lab-runs/gpu-wide-gemm-bo-virtio-20261125-r1-scale-u2/bo-accounting-summary.json) · [三端 BO 原始汇总](../../build/lab-runs/gpu-wide-gemm-bo-virtio-20261125-r1-scale-u3/bo-accounting-summary.json) · [共享双端原始峰值](../../build/lab-runs/gpu-wide-gemm-bo-shared-20261125-r1-scale-u2/realm-1.log) · [共享三端原始峰值](../../build/lab-runs/gpu-wide-gemm-bo-shared-20261125-r1-scale-u3/realm-3.log)

QEMU Guest RAM 按每台 VM 唯一匹配 476 MiB 配额的可写匿名映射识别。按距 Host 低点最近的映射样本报告，双端早约 0.12 秒，三端早约 0.15 秒。其余 PSS 含 VMM、virgl 和库映射，virgl 堆仍未单列。Realm 的 `guest_memfd` 描述符返回容量，Proxy 与 Client 的完整私有驻留页数未取得。控制池及保护控制区属于 Proxy 配额，PSS、BO、配额与整机可用内存降幅各自独立读数。 [双端 QEMU 映射](../../build/lab-runs/gpu-wide-gemm-bo-virtio-20261125-r1-scale-u2/backend-qemu-memory.jsonl) · [三端 QEMU 映射](../../build/lab-runs/gpu-wide-gemm-bo-virtio-20261125-r1-scale-u3/backend-qemu-memory.jsonl) · RMM 静态结构

四端补测中，共享每端私有 BO 峰值均为 2708 页。virtio 记录 677 次创建、取页和销毁，逐项相等，采集零丢失，退出后跟踪的 BO 回到零。QEMU 映射采样距 Host 低点约 0.03 秒。两种方案在四端都完成 360 个正式结果的数值校验。Virtio 四端的首次尝试在 Pi SSH 认证阶段退出，重新核验连接并重试通过。 [共享四端原始峰值](../../build/lab-runs/gpu-wide-gemm-bo-u4-shared-20261125-r1-scale-u4/realm-4.log) · [virtio 四端 BO](../../build/lab-runs/gpu-wide-gemm-bo-u4-virtio-20261125-r2-scale-u4/bo-accounting-summary.json) · [virtio 四端 QEMU 映射](../../build/lab-runs/gpu-wide-gemm-bo-u4-virtio-20261125-r2-scale-u4/backend-qemu-memory.jsonl) · [virtio 四端首次尝试](../../build/lab-runs/gpu-wide-gemm-bo-u4-virtio-20261125-r1/result.json)

六组子运行均退出 0。恢复后核验启动模式、Host 内核、CPU 集合、挂载集合及 pmthor，板端无活动实验任务及遗留 loop。 [共享双端和三端命令及退出码](../../build/lab-runs/gpu-wide-gemm-bo-shared-20261125-r1/parameter-cohort.json) · [virtio 双端和三端命令及退出码](../../build/lab-runs/gpu-wide-gemm-bo-virtio-20261125-r1/parameter-cohort.json) · [共享四端运行与恢复](../../build/lab-runs/gpu-wide-gemm-bo-u4-shared-20261125-r1/result.json) · [virtio 四端运行与恢复](../../build/lab-runs/gpu-wide-gemm-bo-u4-virtio-20261125-r2/result.json)
