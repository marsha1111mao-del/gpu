# Realm GPU 分时直通与四种 GPU 路径的性能对比

2026-11-19，RK3588 Mali-G610。实验将单 Realm 直通中已验证的独占缓冲区缓存策略接入多 Realm GPU 交接路径。各 Realm 常驻，并在完整任务边界轮流独占 GPU。对照使用已验收的共享和 virtio-gpu 数据，以及历史同频 Host Native 成绩。

## 1. 从静态直通到分时直通

静态方案在 Realm 创建后授予 GPU，此后原生 Panthor 驱动始终在同一个 Realm 内工作。分时方案复用已验证的运行期设备交接机制。多个 Realm 完成启动后保持 CPU 实例、内存和端点存活，由控制器在每组任务到达时选出下一位 Client。当前实验的粒度是一次完整 glmark2、一次算子 probe 或一次模型推理批次。对每组齐发请求逐 Client 服务，每个租约处理一笔。下一组算子轮换首位 Client。

| 顺序 | 发生的操作 | 与性能的关系 |
| --- | --- | --- |
| 1. 启动并等待 | Firecracker 提供 GPU 的设备描述，Realm 注册端点并加载 DRM 依赖模块。GPU 仍未授予等候者 | Realm 保持常驻，交接时复用其 CPU 实例和内存。等候的 vCPU 仍可能占用 Host 调度份额 |
| 2. 申请 GPU | 控制器通过 `GpuAcquire` 请求 VMM 附加。KVM 和 RMM 处理 Realm MMIO 映射与 owner，VMM 建立设备 FD 和中断路由 | 单 Client 同样走一次申请。后续 Client 先等待前一笔租约归还 |
| 3. 加载并执行 | Guest 加载 `panthor.ko native_realm_wc=1`，初始化驱动，应用创建 GPU 上下文和缓冲区，直接通过本 Realm 驱动提交和等候完成 | 独占用户 BO 在建立映射时转换为 Normal Non-cacheable，并使用 write-combine 的 CPU 映射。只有完成转换的 BO 跳过提交与完成路径的逐页缓存维护。顺序屏障和 fence 继续生效 |
| 4. 完成并卸载 | 应用输出结果并结束，Guest 卸载 Panthor，关闭这一轮的驱动上下文和缓冲区 | 释放时恢复缓存属性再解除 pin。可导出 BO 和内部控制 BO 沿用原有缓存路径 |
| 5. 撤销并转交 | `GpuRelease` 经 VMM 解绑旧 IRQ、关闭设备 FD，经 KVM 和 RMM 撤销旧 MMIO、执行可信 reset、核对 DMA 租约后归还 owner | 当前实现重新初始化 GPU 上下文。上一笔成功归还后，控制器才开始下一笔设备申请 |

此实现采用协作式整设备租约，粒度由应用请求定义。测试比较的是当前原型在 RK3588 上的性能与正常交接行为，物理 DMA 隔离和任意指令位置抢占超出本轮验收范围。[原有交接原型及接口](../archive/20261124/GPU_TIMESLICE_PASSTHROUGH_RESEARCH_20261114.md) · [静态直通缓存策略](../archive/20261018/passthrough/GPU_HOST_VS_PASSTHROUGH_PERF_TEST_GUIDE.md) · [本轮构建适配器](../../scripts/run/prepare-gpu-parameter-extension.py) · [批次执行器](../../scripts/run/run-gpu-parameter-cohort.py)

## 2. 1–3 Client 四方案对比

| 工作负载 | 并发 | Host Native（历史） | 共享 | 优化后分时直通 | virtio-gpu |
| --- | ---: | ---: | ---: | ---: | ---: |
| glmark2 720p（分） | 1 | 1561 | 1168 | 1065 | 79 |
| glmark2 720p（分） | 2 | 812 / 810 | 668 / 682 | 1060 / 1052 | 73 / 73 |
| glmark2 720p（分） | 3 | 407 / 783 / 416 | 334 / 687 / 331 | 529 / 1058 / 532 | 65 / 64 / 64 |
| GLES GEMM128（ms／输出） | 1 | 缺同口径记录 | 0.624 | 0.680 | 12.285 |
| GLES GEMM128（ms／输出） | 2 | 缺同口径记录 | 0.728 | 0.690 | 15.152 |
| GLES GEMM128（ms／输出） | 3 | 缺同口径记录 | 1.825 | 1.179 | 21.403 |
| GLES Conv64C8（ms／输出） | 1 | 缺同口径记录 | 0.764 | 0.807 | 13.175 |
| GLES Conv64C8（ms／输出） | 2 | 缺同口径记录 | 1.101 | 0.810 | 17.264 |
| GLES Conv64C8（ms／输出） | 3 | 缺同口径记录 | 2.381 | 1.282 | 26.163 |
| GLES 1080p Copy（ms／输出） | 1 | 缺同口径记录 | 2.695 | 2.819 | 19.955 |
| GLES 1080p Copy（ms／输出） | 2 | 缺同口径记录 | 3.079 | 2.793 | 57.915 |
| GLES 1080p Copy（ms／输出） | 3 | 缺同口径记录 | 5.014 | 5.477 | 188.016 |
| MobileNetV2，200 次（ms／推理） | 1 | 42.036（单进程补测） | 46.318 | 47.578 | 49.891 |
| MobileNetV2，200 次（ms／推理） | 2 | 80.042（本次补测） | 79.935 | 47.571 | 94.381 |
| MobileNetV2，200 次（ms／推理） | 3 | 缺同口径记录 | 105.229 | 52.169 | 114.577 |

glmark2 为完整 1280×720、33 场景的逐 Client 得分，按 Client 编号列出。Native 行中的并发数是同一 Host 上的进程数。分时列的各 Client 在不重叠的设备窗口内完成同一套场景，得分排除取得设备前的等待。各分数保留各自的计分窗口。

GLES 三个探针各做 5 次预热、30 次计时。表中每个值是各 Client 的提交至 `glFinish()` 返回平均耗时的算术平均，单位 ms／输出。应用初始化、读回和 CPU 数值验证分别计时。MobileNetV2 使用官方 FP32 权重、单应用工作线程和 5 次预热加 200 次推理，每个值取各 Client 平均推理耗时的算术平均，单位 ms／推理。模型准备与租约等待计入后面的整批时间。virtio-gpu 的 OpenGL 路径为 virgl，Vulkan 推理路径为 Venus，均通过真实 Mali 渲染设备验收。[共享与 virtio-gpu 同任务记录](../archive/20261124/GPU_THREE_WAY_PARAMETER_RESULTS_20261119.md)

图形和 GLES 的 Guest 为每 Client 1 vCPU 和 476 MiB，模型为 1 vCPU 和 576 MiB。实验 Client 按 CPU2、CPU3、CPU2 绑定，CPU 固定 1.8 GHz，GPU 请求 600 MHz、实际采样 594 MHz。共享和分时直通使用 protected hVHE，virtio-gpu 使用 nVHE 下的 Host 渲染后端。共享有单独的 Proxy Realm。Native 图形取 2026-10-25 的历史固定频率结果，当时为 nVHE、Host Panthor 及 Host 进程。四条路径的执行范围和资源预算各如上述。[历史 Native 图形实测](../archive/20261124/GPU_FIXED_FREQUENCY_GLMARK_20261025.md)

历史 Native ML 有 MobileNetV2 的 1–3 进程耗时 29.87、59.74、50.04 ms／推理。它使用 100 次、2 个线程、随机输入和空权重。以下单、双进程 Host Native 对照使用真实 FP32 权重，三进程仍缺同口径记录。[历史 Native ML 配置和结果](../archive/20261124/GPU_CURRENT_NATIVE_ML_COMPARISON_20261026.md)

### 单、双 Client 相对 Host Native 的性能

每组以相同并发数的 Host Native 为 100%。glmark2 按方案得分除以 Native 得分，模型按 Native 耗时除以方案耗时。双 Client 的 glmark2 得分和单次推理均值均取两端的算术平均。整批从提交或应用放行计至最后一端返回结果，含模型准备、预热和数值校验。

| Client 数 | 指标 | Host Native（100%） | GPU 共享 | 分时直通 | virtio-gpu |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | glmark2 720p 得分 | 1561 | 1168（74.82%） | 1065（68.23%） | 79（5.06%） |
| 1 | MobileNetV2 单次推理均值（ms） | 42.036 | 46.318（90.75%） | 47.578（88.35%） | 49.891（84.25%） |
| 1 | MobileNetV2 每端 200 次整批（s） | 11.346 | 15.018（75.55%） | 17.482（64.90%） | 13.651（83.11%） |
| 1 | ResNet50 单次推理均值（ms） | 906.979 | 1549.757（58.52%） | 1892.217（47.93%） | 952.550（95.22%） |
| 1 | ResNet50 每端 20 次整批（s） | 79.281 | 108.512（73.06%） | 115.887（68.41%） | 84.274（94.08%） |
| 2 | glmark2 720p 得分 | 811 | 675（83.23%） | 1056（130.21%） | 73（9.00%） |
| 2 | MobileNetV2 单次推理均值（ms） | 80.042 | 79.935（100.13%） | 47.571（168.26%） | 94.381（84.81%） |
| 2 | MobileNetV2 每端 200 次整批（s） | 19.265 | 22.427（85.90%） | 30.689（62.77%） | 25.156（76.58%） |
| 2 | ResNet50 单次推理均值（ms） | 942.978 | 2832.196（33.29%） | 1911.889（49.32%） | 1595.605（59.10%） |
| 2 | ResNet50 每端 20 次整批（s） | 81.541 | 144.407（56.47%） | 232.998（35.00%） | 157.703（51.71%） |

Host Native 单进程固定在 CPU2，双进程分别固定在 CPU2、CPU3 并发运行。分时直通在独占 GPU 期间计分和测量单次推理，整批时间计入设备申请、驱动初始化及双 Client 的排队与交接。MobileNetV2 用写合并优化轮，ResNet50 用已有分时轮。virtio-gpu 图形用 virgl，推理用 Venus。

两组 Native 模型条件各测一轮，均使用相同的用户态镜像、真实 FP32 权重、单工作线程和 5 次预热，所有正式样本均通过 1000 项输出校验。CPU 采样 1.8 GHz，GPU 实际采样 594 MHz。Host 使用系统内存，Guest 每端预算为 MobileNetV2 576 MiB、ResNet50 768 MiB。glmark2 和三个虚拟化方案均沿用历史记录，百分比使用舍入前数值。

共享 MobileNetV2 单、双 Client 至最后应用返回分别为 15.018 s 和 22.427 s。下节另列截至正式计时结束的 14.894 s 和 22.307 s，Native 对应为 11.309 s 和 19.226 s。本次仅合并表格，未改运行代码，无新增性能测量。

运行 `host-native-trained-u1-20261119`，命令为 `scripts/maintenance/lab-run.py --run-id host-native-trained-u1-20261119 --allow-rk-reboot -- python3 build/host-native-ml-u1-20261119/mode.py`。两个模型及外层均退出 0，内核健康检查通过，已核对原启动配置、protected 模式、pmthor 和 CPU 集合恢复。[基线命令及退出码](../../build/lab-runs/host-native-trained-u1-20261119/result.json) · [样本均值、整批和频率](../../build/lab-runs/host-native-trained-u1-20261119/measurement.json) · [启动恢复](../../build/lab-runs/host-native-trained-u1-20261119/virtio-mode.json) · [虚拟化模型对照来源](../archive/20261124/GPU_THREE_WAY_PARAMETER_RESULTS_20261119.md)

运行 `host-native-trained-u2-20261119` 由 `scripts/maintenance/lab-run.py --run-id host-native-trained-u2-20261119 --allow-rk-reboot -- python3 build/host-native-ml-u2-20261119/mode.py` 执行，外层及四个模型进程均退出 0。窗口内内核异常检查通过，启动配置、protected 模式、pmthor 和原 CPU 集合均已恢复。[命令与退出码](../../build/lab-runs/host-native-trained-u2-20261119/result.json) · [各端样本汇总与时钟](../../build/lab-runs/host-native-trained-u2-20261119/measurement.json) · [启动恢复](../../build/lab-runs/host-native-trained-u2-20261119/virtio-mode.json)

### glmark2 720p 逐场景性能

按原始日志中的场景名和全部参数匹配 33 项。表中为 FPS，括号内是该实现 FPS 除以同并发数、同场景的 Host Native FPS。双 Client 先取两端 FPS 的算术平均，再计算百分比。三个 buffer 场景均为 200 列、更新比例 0.5、分散度 0.9，只在布局和更新方式上有别。

| Client 数 | 场景与参数 | Host Native（100%） | GPU 共享 | 分时直通 | virtio-gpu virgl |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | build · 不使用 VBO | 1147 | 1047（91.3%） | 816（71.1%） | 84（7.3%） |
| 1 | build · 使用 VBO | 2442 | 1763（72.2%） | 1592（65.2%） | 88（3.6%） |
| 1 | texture · 最近邻过滤 | 2480 | 1726（69.6%） | 1602（64.6%） | 89（3.6%） |
| 1 | texture · 线性过滤 | 2488 | 1726（69.4%） | 1602（64.4%） | 89（3.6%） |
| 1 | texture · mipmap 过滤 | 2446 | 1725（70.5%） | 1597（65.3%） | 86（3.5%） |
| 1 | shading · Gouraud | 2087 | 1590（76.2%） | 1432（68.6%） | 88（4.2%） |
| 1 | shading · Blinn–Phong（inf） | 2052 | 1565（76.3%） | 1414（68.9%） | 88（4.3%） |
| 1 | shading · Phong | 1886 | 1468（77.8%） | 1327（70.4%） | 88（4.7%） |
| 1 | shading · cel | 1872 | 1464（78.2%） | 1318（70.4%） | 88（4.7%） |
| 1 | bump · 高多边形 | 1303 | 1083（83.1%） | 1008（77.4%） | 89（6.8%） |
| 1 | bump · 法线贴图 | 2762 | 1801（65.2%） | 1714（62.1%） | 88（3.2%） |
| 1 | bump · 高度贴图 | 2620 | 1749（66.8%） | 1648（62.9%） | 88（3.4%） |
| 1 | effect2d · 3×3 边缘检测核 | 1954 | 1496（76.6%） | 1363（69.8%） | 88（4.5%） |
| 1 | effect2d · 全 1 卷积核（每行 5 项，共 3 行） | 978 | 852（87.1%） | 804（82.2%） | 88（9.0%） |
| 1 | pulsar · 5 个四边形，无光照、无纹理 | 1832 | 1397（76.3%） | 1295（70.7%） | 87（4.7%） |
| 1 | desktop · 四窗口可分离模糊，半径 5、一次 pass | 391 | 220（56.3%） | 219（56.0%） | 74（18.9%） |
| 1 | desktop · 四窗口阴影 | 941 | 708（75.2%） | 663（70.5%） | 79（8.4%） |
| 1 | buffer · 非交错，map 更新 | 47 | 46（97.9%） | 45（95.7%） | 35（74.5%） |
| 1 | buffer · 非交错，subdata 更新 | 47 | 46（97.9%） | 45（95.7%） | 27（57.4%） |
| 1 | buffer · 交错，map 更新 | 66 | 65（98.5%） | 62（93.9%） | 45（68.2%） |
| 1 | ideas · speed=duration | 479 | 420（87.7%） | 391（81.6%） | 69（14.4%） |
| 1 | jellyfish · 默认 | 1395 | 1146（82.2%） | 1059（75.9%） | 88（6.3%） |
| 1 | terrain · 默认 | 79 | 38（48.1%） | 45（57.0%） | 48（60.8%） |
| 1 | shadow · 默认 | 1068 | 807（75.6%） | 722（67.6%） | 84（7.9%） |
| 1 | refract · 默认 | 208 | 139（66.8%） | 140（67.3%） | 74（35.6%） |
| 1 | conditionals · 片元 0 步、顶点 0 步 | 2142 | 1595（74.5%） | 1442（67.3%） | 89（4.2%） |
| 1 | conditionals · 片元 5 步、顶点 0 步 | 2023 | 1534（75.8%） | 1390（68.7%） | 87（4.3%） |
| 1 | conditionals · 片元 0 步、顶点 5 步 | 2140 | 1603（74.9%） | 1447（67.6%） | 88（4.1%） |
| 1 | function · 片元低复杂度，5 步 | 2137 | 1607（75.2%） | 1451（67.9%） | 89（4.2%） |
| 1 | function · 片元中复杂度，5 步 | 1899 | 1479（77.9%） | 1332（70.1%） | 88（4.6%） |
| 1 | loop · 关闭片元循环，片元和顶点各 5 步 | 2132 | 1601（75.1%） | 1448（67.9%） | 87（4.1%） |
| 1 | loop · 片元非 uniform，片元和顶点各 5 步 | 2133 | 1603（75.2%） | 1446（67.8%） | 89（4.2%） |
| 1 | loop · 片元 uniform，片元和顶点各 5 步 | 1898 | 1474（77.7%） | 1328（70.0%） | 88（4.6%） |

### 双 Client 图形场景分组与模型耗时（GPU 共享 1200 版）

每行以同指标的双进程 Host Native 为 100%。terrain 和 refract 分别列出两端平均 FPS；其余 31 个场景先各自取两端平均，再按场景等权计算平均 FPS，括号内为方案平均 FPS 除以该组 Native 平均 FPS。推理百分比为 Native 耗时除以方案耗时。分时直通在每端独占 GPU 时计 FPS 和单次推理，整批计至最后一端返回，含排队和交接。

| 场景组或模型指标 | 单位 | Host Native（历史，100%） | GPU 共享 1200 版（2026-11-22） | 分时直通（历史） | virtio-gpu（历史） |
| --- | --- | ---: | ---: | ---: | ---: |
| glmark2 720p · terrain | FPS | 31 | 19.5（62.9%） | 44.5（143.5%） | 22（71.0%） |
| glmark2 720p · refract | FPS | 90 | 66（73.3%） | 140（155.6%） | 60.5（67.2%） |
| glmark2 720p · 其余 31 个场景 | 平均 FPS | 860.84 | 722.58（83.94%） | 1119.37（130.03%） | 76.65（8.90%） |
| **MobileNetV2 单次推理均值** | ms | 80.042 | 81.408（98.32%） | 47.571（168.26%） | 94.381（84.81%） |
| **MobileNetV2 每端 200 次整批** | s | 19.265 | 24.190（79.64%） | 30.689（62.77%） | 25.156（76.58%） |
| **ResNet50 单次推理均值** | ms | 942.978 | 7077.220（13.32%） | 1911.889（49.32%） | 1595.605（59.10%） |
| **ResNet50 每端 20 次整批** | s | 81.541 | 261.519（31.18%） | 232.998（35.00%） | 157.703（51.71%） |

共享列采用 2026-11-22 实测记录，Client、Proxy 内核和 RMM FIT 匹配 1200 冻结版，使用对应图形或模型的 runner、initrd 和 rootfs。每端 1 vCPU，CPU 1.8 GHz、GPU 实测 594 MHz。图形、MobileNetV2 和 ResNet50 的每端内存分别为 476、576 和 768 MiB。相对旧共享，完整 33 场景两端平均得分从 675 升到 680（+5 分，+0.74%）。ResNet50 单次推理均值约为旧共享的 2.50 倍。Host 构建、Proxy 和 RMM 随版本组合变化。其余方案沿用原表的历史记录及启动模式。 [1200 冻结版与条件](../../baselines/gpu-1200-20261122/README.md) · [三方案实测与版本差异](../archive/20261122/GPU_1200_THREE_WAY_COMPARISON_20261122.md)

共享模型整批从最早的发出事件计到最后一端的 `ML_BENCHMARK_END`。按较早的 `ML_TIMING_END` 计时，对应值是 MobileNetV2 23.387 s 和 ResNet50 251.387 s。 [模型计时对照](../archive/20261122/GPU_1200_THREE_WAY_COMPARISON_20261122.md#真实模型)

图形和两种模型的子运行均退出 0，两端结果和 Host 健康检查通过，已复核各子运行的证据哈希。矩阵在随后的三 Client MobileNetV2 80 次批次中遇到 Pi SSH 租约断开，外层退出 1，该批次另有续跑记录。 [图形命令和结果](../../build/lab-runs/gpu1200-matrix-20261122-graphics-shared-u2/result.json) · [图形逐场景证据](../../build/gpu-1200-threeway-20261122/graphics-scenes.csv) · [MobileNetV2 命令和结果](../../build/lab-runs/gpu1200-matrix-20261122-mobilenetv2-200-shared-u2/result.json) · [MobileNetV2 样本与时间事件](../../build/lab-runs/gpu1200-matrix-20261122-mobilenetv2-200-shared-u2/evidence/summary.json) · [ResNet50 命令和结果](../../build/lab-runs/gpu1200-matrix-20261122-resnet50-20-shared-u2/result.json) · [ResNet50 样本与时间事件](../../build/lab-runs/gpu1200-matrix-20261122-resnet50-20-shared-u2/evidence/summary.json) · [矩阵运行记录](../../build/lab-runs/gpu1200-matrix-20261122/result.json)

本表通过已有实测记录补齐七项。未改运行代码，无新增性能测量。下节保留 2026-11-19 的历史逐场景对照。

### 双 Client 图形与推理性能总表

每行以同一指标的双进程 Host Native 为 100%。得分和 FPS 按方案值除以 Native 值，耗时按 Native 值除以方案值。图形 FPS 和单次推理取两端均值。整批时间计至最后一端输出，含中途等待和交接。MobileNetV2 共 400 次正式推理，ResNet50 共 40 次；模型整批还含加载和每端 5 次预热。virtio-gpu 图形走 virgl，推理走 Venus。glmark2 场景按时长运行，各方案可渲染不同帧数；图形整批的耗时比仅衡量收到两端结果的速度。

| 场景或指标 | 单位 | Host Native（100%） | GPU 共享 | 分时直通 | virtio-gpu |
| --- | --- | ---: | ---: | ---: | ---: |
| **glmark2 720p 总分** | 分 | 811 | 675（83.23%） | 1056（130.21%） | 73（9.00%） |
| build · 不使用 VBO | FPS | 1036.5 | 845.5（81.6%） | 799（77.1%） | 76（7.3%） |
| build · 使用 VBO | FPS | 1218 | 998（81.9%） | 1578.5（129.6%） | 84（6.9%） |
| texture · 最近邻过滤 | FPS | 1233 | 1005（81.5%） | 1595.5（129.4%） | 84（6.8%） |
| texture · 线性过滤 | FPS | 1236.5 | 1008（81.5%） | 1591.5（128.7%） | 84（6.8%） |
| texture · mipmap 过滤 | FPS | 1228 | 999.5（81.4%） | 1589.5（129.4%） | 83（6.8%） |
| shading · Gouraud | FPS | 1026 | 875.5（85.3%） | 1418（138.2%） | 84（8.2%） |
| shading · Blinn–Phong（inf） | FPS | 1011 | 866.5（85.7%） | 1398.5（138.3%） | 83.5（8.3%） |
| shading · Phong | FPS | 932.5 | 821.5（88.1%） | 1312（140.7%） | 83.5（9.0%） |
| shading · cel | FPS | 927.5 | 820.5（88.5%） | 1311.5（141.4%） | 84（9.1%） |
| bump · 高多边形 | FPS | 644.5 | 534.5（82.9%） | 1000（155.2%） | 84（13.0%） |
| bump · 法线贴图 | FPS | 1434.5 | 1118.5（78.0%） | 1687.5（117.6%） | 83（5.8%） |
| bump · 高度贴图 | FPS | 1369 | 1051.5（76.8%） | 1630（119.1%） | 84（6.1%） |
| effect2d · 3×3 边缘检测核 | FPS | 988.5 | 816.5（82.6%） | 1354（137.0%） | 83.5（8.4%） |
| effect2d · 全 1 卷积核（每行 5 项，共 3 行） | FPS | 492.5 | 436.5（88.6%） | 801（162.6%） | 84（17.1%） |
| pulsar · 5 个四边形，无光照、无纹理 | FPS | 1149.5 | 906.5（78.9%） | 1285（111.8%） | 84（7.3%） |
| desktop · 四窗口可分离模糊，半径 5、一次 pass | FPS | 167 | 120.5（72.2%） | 219（131.1%） | 65.5（39.2%） |
| desktop · 四窗口阴影 | FPS | 667 | 542.5（81.3%） | 660（99.0%） | 74（11.1%） |
| buffer · 非交错，map 更新 | FPS | 46 | 43（93.5%） | 44.5（96.7%） | 32（69.6%） |
| buffer · 非交错，subdata 更新 | FPS | 46 | 44（95.7%） | 44.5（96.7%） | 23（50.0%） |
| buffer · 交错，map 更新 | FPS | 65 | 61.5（94.6%） | 62.5（96.2%） | 43（66.2%） |
| ideas · speed=duration | FPS | 457 | 388（84.9%） | 388.5（85.0%） | 61（13.3%） |
| jellyfish · 默认 | FPS | 766.5 | 688（89.8%） | 1042.5（136.0%） | 83（10.8%） |
| terrain · 默认 | FPS | 31 | 18.5（59.7%） | 44.5（143.5%） | 22（71.0%） |
| shadow · 默认 | FPS | 532.5 | 429.5（80.7%） | 715.5（134.4%） | 78.5（14.7%） |
| refract · 默认 | FPS | 90 | 65.5（72.8%） | 140（155.6%） | 60.5（67.2%） |
| conditionals · 片元 0 步、顶点 0 步 | FPS | 1036.5 | 861（83.1%） | 1427.5（137.7%） | 83.5（8.1%） |
| conditionals · 片元 5 步、顶点 0 步 | FPS | 985 | 838.5（85.1%） | 1376.5（139.7%） | 84（8.5%） |
| conditionals · 片元 0 步、顶点 5 步 | FPS | 1036.5 | 874（84.3%） | 1432.5（138.2%） | 83.5（8.1%） |
| function · 片元低复杂度，5 步 | FPS | 1035 | 874（84.4%） | 1434（138.6%） | 84（8.1%） |
| function · 片元中复杂度，5 步 | FPS | 928.5 | 813（87.6%） | 1322.5（142.4%） | 84（9.0%） |
| loop · 关闭片元循环，片元和顶点各 5 步 | FPS | 1033 | 873.5（84.6%） | 1429.5（138.4%） | 84（8.1%） |
| loop · 片元非 uniform，片元和顶点各 5 步 | FPS | 1032.5 | 871.5（84.4%） | 1431.5（138.6%） | 83（8.0%） |
| loop · 片元 uniform，片元和顶点各 5 步 | FPS | 924.5 | 813.5（88.0%） | 1318（142.6%） | 81.5（8.8%） |
| **glmark2 完整 33 场景，两端完成耗时** | s | 338.949 | 374.608（90.48%） | 736.281（46.04%） | 351.980（96.30%） |
| **MobileNetV2 单次推理均值** | ms | 80.042 | 79.935（100.13%） | 47.571（168.26%） | 94.381（84.81%） |
| **MobileNetV2 每端 200 次整批** | s | 19.265 | 22.427（85.90%） | 30.689（62.77%） | 25.156（76.58%） |
| **ResNet50 单次推理均值** | ms | 942.978 | 2832.196（33.29%） | 1911.889（49.32%） | 1595.605（59.10%） |
| **ResNet50 每端 20 次整批** | s | 81.541 | 144.407（56.47%） | 232.998（35.00%） | 157.703（51.71%） |

单 Client 下，GPU 共享在 31 项的 FPS 居首。三种纹理过滤均为 1725–1726 FPS，三个 buffer 更新场景达到 Native 的 97.9%–98.5%。桌面模糊中共享 220、分时直通 219 FPS，折射中分时直通 140、共享 139 FPS。两处都只差 1 FPS。virgl 在 terrain 以 48 FPS 高于直通 45、共享 38；其非交错 map 更新则达到 Native 的 74.5%。virgl 有 25 项落在 84–89 FPS，这一分布最明显地限制了原生能跑上千 FPS 的轻场景。

双 Client 下，分时直通在 32 项的持有期 FPS 居首，唯一例外是不使用 VBO 的 build（共享 845.5、分时直通 799 FPS）。分时直通让两端轮流独占整次测试，共享和 virgl 同时服务两端。完整 33 项从发出请求至最后输出分别为共享 374.608 s、分时直通 736.281 s、virgl 351.980 s。各场景按时间运行，完成墙钟和每帧速度分别报告。

以上比较来自各条件的历史运行，日志按整数报告 FPS。共享和分时直通的 medium fragment function 是已记录的数值验证例外，virgl 的验证成功；terrain、refract、cel、ideas、jellyfish、shadow 均无内置验证判据。本文通过逐场景统计描述渲染速度，未改运行代码，无新增性能测量。

**1 Client 原始日志**　[Native](../../build/fair-glmark-20261021/native/fixed-current-native-batch1-20261025-a/native-720-1p-a/process-0.log) · [共享](../../build/gpu-parameter-extension-20261119-r3/results/param-shared-gfx-r1-graphics-shared-u1/glmark-720-client-1.log) · [分时直通](../../build/lab-runs/gpu-wide-wc-handoff-720-u1/backend-vm-0.log) · [virgl](../../build/lab-runs/gpu-wide-param-1118-195011-virtio-graphics-graphics-virtio-u1/backend-vm-0.log)

**2 Client 原始日志**　[Native 1](../../build/fair-glmark-20261021/native/fixed-current-native-batch1-20261025-a/native-720-2p-a/process-0.log) · [Native 2](../../build/fair-glmark-20261021/native/fixed-current-native-batch1-20261025-a/native-720-2p-a/process-1.log) · [共享 1](../../build/gpu-parameter-extension-20261119-r3/results/param-shared-gfx-r1-graphics-shared-u2/glmark-720-client-1.log) · [共享 2](../../build/gpu-parameter-extension-20261119-r3/results/param-shared-gfx-r1-graphics-shared-u2/glmark-720-client-2.log) · [分时直通 1](../../build/lab-runs/gpu-wide-wc-handoff-matrix-graphics-timeslice-u2/backend-vm-0.log) · [分时直通 2](../../build/lab-runs/gpu-wide-wc-handoff-matrix-graphics-timeslice-u2/backend-vm-1.log) · [virgl 1](../../build/lab-runs/gpu-wide-param-1118-195011-virtio-graphics-graphics-virtio-u2/backend-vm-0.log) · [virgl 2](../../build/lab-runs/gpu-wide-param-1118-195011-virtio-graphics-graphics-virtio-u2/backend-vm-1.log)

## 3. 整批完成时间与分时交接开销

### 从发出请求到整批完成

下表单位为秒。glmark2 的每个 Client 都执行同一套按场景计时的 33 个场景。在同一 Client 数下，整批墙钟回答「多久能收到全部结果」，而逐 Client 分数度量各自计分区间的渲染速度。因为每个场景的渲染帧数会随速度变化，单看墙钟短无法得出渲染速度高的结论。

| 工作负载 | 并发 | Host Native（历史） | 共享 | 分时直通 | virtio-gpu |
| --- | ---: | ---: | ---: | ---: | ---: |
| glmark2 720p | 1 | 338.840 | 369.908 | 367.537 | 350.542 |
| glmark2 720p | 2 | 338.949 | 374.608 | 736.281 | 351.980 |
| glmark2 720p | 3 | 348.003 | 404.426 | 1159.852 | 368.824 |
| GLES GEMM128 | 1 | 缺同口径记录 | 13.731 | 14.207 | 1.095 |
| GLES GEMM128 | 2 | 缺同口径记录 | 13.848 | 29.477 | 1.311 |
| GLES GEMM128 | 3 | 缺同口径记录 | 15.901 | 46.921 | 2.274 |
| GLES Conv64C8 | 1 | 缺同口径记录 | 0.805 | 0.824 | 0.973 |
| GLES Conv64C8 | 2 | 缺同口径记录 | 0.878 | 1.780 | 1.301 |
| GLES Conv64C8 | 3 | 缺同口径记录 | 1.768 | 4.224 | 2.504 |
| GLES 1080p Copy | 1 | 缺同口径记录 | 13.672 | 13.871 | 12.635 |
| GLES 1080p Copy | 2 | 缺同口径记录 | 14.178 | 27.823 | 24.406 |
| GLES 1080p Copy | 3 | 缺同口径记录 | 29.157 | 70.336 | 39.275 |
| MobileNetV2，200 次 | 1 | 11.309（至正式计时结束） | 14.894 | 17.482 | 13.651 |
| MobileNetV2，200 次 | 2 | 19.226（至正式计时结束） | 22.307 | 30.689 | 25.156 |
| MobileNetV2，200 次 | 3 | 缺同口径记录 | 36.314 | 61.368 | 33.647 |

Native 图形从首次放行计分屏障到最后一份输出头。共享图形从首次发出请求到最后一份输出头，含共享路径自身的调度与启动等待。共享 ML 从首次发出请求到最后一个计时结束标志。virtio-gpu 从批次提交到观察到最后一个应用返回。分时直通从本组共同到达到最后一个应用命令返回，包含前序客户端的驱动卸载、归还设备及后续申请。所有方案的相应计时均在运行环境准备完成后开始，历史数据的输出观察点各有差异。

### 分时直通的排队和实际交接

同一工作负载的 Client 从同一 Host 单调时钟时间点开始排队。最长排队计至最后一位 Client 的设备申请开始。整批至最后输出计到最后一笔应用命令返回，其中包含驱动初始化、应用准备、执行和数值校验。整批至归还还包括驱动卸载和 `GpuRelease`。交接总计是各租约四个控制阶段的和，申请和归还两段均使用 API 调用墙钟，涵盖 VMM、KVM、RMM 等层的处理。

| 工作负载 | 并发 | 最长排队（s） | 至最后输出（s） | 至最后归还（s） | 交接总计（ms） |
| --- | ---: | ---: | ---: | ---: | ---: |
| glmark2 720p | 1 | 0.000 | 367.537 | 367.629 | 144.282 |
| glmark2 720p | 2 | 368.453 | 736.281 | 736.354 | 279.472 |
| glmark2 720p | 3 | 764.574 | 1159.852 | 1159.963 | 506.643 |
| GLES GEMM128 | 1 | 0.000 | 14.207 | 14.276 | 142.156 |
| GLES GEMM128 | 2 | 15.032 | 29.477 | 29.544 | 363.141 |
| GLES GEMM128 | 3 | 30.533 | 46.921 | 47.001 | 465.674 |
| GLES Conv64C8 | 1 | 0.000 | 0.824 | 0.873 | 88.930 |
| GLES Conv64C8 | 2 | 0.975 | 1.780 | 1.826 | 168.541 |
| GLES Conv64C8 | 3 | 2.583 | 4.224 | 4.275 | 294.913 |
| GLES 1080p Copy | 1 | 0.000 | 13.871 | 13.920 | 87.113 |
| GLES 1080p Copy | 2 | 13.866 | 27.823 | 27.871 | 148.751 |
| GLES 1080p Copy | 3 | 56.332 | 70.336 | 70.384 | 326.252 |
| MobileNetV2，200 次 | 1 | 0.000 | 17.482 | 17.551 | 134.684 |
| MobileNetV2，200 次 | 2 | 15.451 | 30.689 | 30.759 | 291.585 |
| MobileNetV2，200 次 | 3 | 38.419 | 61.368 | 61.437 | 446.287 |

每次实际切换用上一位 Client 的应用返回与下一位 Client 的应用开始之差衡量，包含上一位卸载与归还、调度器记录，以及下一位申请与驱动加载。累计交接列还计入批次的首次申请、加载和末次卸载、归还。最长排队已经包含前序应用执行和交接，计算整批耗时时无需把它再加一次。

| 图形 Client 数 | 逐 Client 提交到输出（s） | 实际切换间隔（ms） |
| ---: | --- | --- |
| 1 | 367.537 | 无跨 Client 切换 |
| 2 | 368.361 / 736.281 | 150.533 |
| 3 | 395.372 / 764.482 / 1159.852 | 163.742 / 207.199 |

三 Client 的 MobileNetV2 按 Client 顺序为 54.331、47.550、54.625 ms／推理，逐 Client 的 p95 为 58.400、49.715、58.430 ms。CPU2 上的 Client 1、3 同时常驻，CPU3 上只有 Client 2。独占 GPU 时仍存在这个 CPU 布局差异。三 Client 逐次推理均值比共享低约 50.4%，但分时直通串行服务三笔任务，从首次到达到最后输出共 61.368 s，其中最后一位排队 38.419 s。累计设备交接 446.287 ms，约占归还窗口的 0.73%。模型加载、CPU 参考、预热和运行都发生在租约中。

三 Client 共完成 600 次正式推理。按上表各方案的整批观察窗口折算，共享、分时直通、Venus 分别为 16.52、9.78、17.83 次／秒。分时直通将终点延至最后归还时为 9.77 次／秒。折算值涵盖模型准备、预热和方案自身的等待，用于比较完成同一批推理的速度。

三个 GLES 算子在多 Client 下呈现不同趋势。三 Client 直通的 GEMM128、卷积完成区间均值短于共享，1080p Copy 的直通均值为 5.477 ms／输出，共享为 5.014 ms／输出。三 Client 的一次完整 Copy 批次到最后输出为 70.336 s，包含整批串行的上下文、上传、读回、校验与排队。

三 Client 图形从提交到最后输出为 1159.852 s，约为共享 404.426 s 的 2.87 倍。两次实际切换合计 370.941 ms。包括首尾操作在内，三次申请、加载、卸载及归还分别累计 65.473、227.131、163.242、50.797 ms，交接总计约占整批至归还时间的 0.044%。三笔应用调用分别为 395.245、368.946、395.163 s。当前整组等待主要来自完整应用串行占用设备。

三个应用调用窗口内，板端进程 CPU 计数换算结果分别为 Client 1 的 49.84%–49.94%、Client 2 的 99.49%–99.90%、Client 3 的 49.84%–49.94%，百分比以一个逻辑 CPU 为基准。三个 Realm 一直存活，Client 1、3 共享 CPU2，Client 2 独占 CPU3。529 / 1058 / 532 分的分布与观测到的 CPU 份额相符。当前数据只覆盖该绑核布局和每条件一轮。

### 与改动前的图形结果对照

| 直通配置 | 历史分数 | 本轮分数 | 中位分差与变化 |
| --- | ---: | ---: | ---: |
| 一 Client，分时直通 | 206 | 1065 | +859，+416.99% |
| 双 Client，分时直通 | 206 / 209 | 1060 / 1052 | +848.5，+408.92% |
| 三 Client，分时直通 | 103 / 210 / 102 | 529 / 1058 / 532 | +429，+416.50% |
| 一 Client，静态直通开启缓存策略 → 本轮分时直通开启缓存策略 | 1055 | 1065 | +10，+0.95% |

历史分时数据使用此前的 Guest 构建。本轮还采用匹配的 Host、FIT、VMM 与 Guest 组合，表内历史比较体现整套条件的差异。此前静态直通在同镜像仅切换缓存策略时从 205 到 1055 分，单项开关依据来自该实验。本轮单 Client 分时直通相对共享 1168 分低 103 分（8.82%），相对历史 Host Native 1561 分低 496 分（31.77%）。[历史分时三方案数据](../archive/20261124/GPU_THREE_WAY_PARAMETER_RESULTS_20261119.md) · [同镜像缓存策略对照](../archive/20261018/passthrough/GPU_HOST_VS_PASSTHROUGH_PERF_TEST_GUIDE.md)

## 4. 命令、验收和现场恢复

适配器从已测试的 Realm WC Guest 内核构建产物中取 Image 与 DRM 模块，核对 Image release 和模块 vermagic，再替换图形、GLES 和模型 initrd 内的匹配模块。工作负载程序和输入仍来自原有载荷。执行器核对准备清单与板端输入，要求每个 Realm 的内核日志出现独占 BO 的映射模式标记。所有硬件实验经 `lab-run.py` 取得板端独占锁。原始命令、退出码、租约、VM 日志、板端健康及采样放在 `build/lab-runs/<run-id>/`。

| 板端环节 | run-id | 退出码与验收 |
| --- | --- | --- |
| 临时安装匹配 Host 与 FIT | `gpu-wide-wc-handoff-install` | 0，核对实际内核版本、SD2 固件及资源 |
| 单 Client 完整图形 | `gpu-wide-wc-handoff-720-u1` | 0，33 场景及 validation 26 成功、1 已知数值例外、6 无判据 |
| 1–3 Client 的 GLES | `gpu-wide-wc-handoff-matrix-gles-timeslice-u1` 至 `u3` | 均为 0，每个 Client 完成三个探针的全部校验 |
| 1–3 Client 的 MobileNetV2 | `gpu-wide-wc-handoff-matrix-mobilenetv2-200-timeslice-u1` 至 `u3` | 均为 0，核对 PanVK 真实设备、200 次样本和全部 1000 项输出 |
| 双、三 Client 完整图形 | `gpu-wide-wc-handoff-matrix-graphics-timeslice-u2`、`u3` | 均为 0，每 Client 均完成 33 场景及 validation 26/1/6 |
| 主批次及板端资源 | `gpu-wide-wc-handoff-matrix` | 0，八个子项通过 |

对九个负载子项核对共 90 份板端文件的 SHA-256。每个 Realm 的缓存模式激活标记、租约无重叠、Realm 实例身份及共享端点状态、VM 退出码和 Host 内核健康均通过检查。图形、GLES 和模型的三个 initrd 各有 12 个非 DRM 模块条目与对应初始载荷逐内容一致。

现场恢复 `gpu-wide-wc-handoff-restore` 退出 0。原 extlinux 配置和 SD2 的 idbloader、FIT 已核对字节哈希。原 Host 内核、protected hVHE、CPU0–3、pmthor 和 Realm capability 已核对。独立只读检查确认 GPU 已回到 300 MHz，测试 VM、loop 和测试挂载均已退出或释放。命令、退出码和资源快照见 `build/lab-runs/gpu-wide-wc-handoff-restore/`，固件回读记录见 `build/firmware-runs/gpu-wide-wc-handoff-restore/`。

生成配套启动包的命令如下。输出需为新目录。实验所用 `adapters/source-manifest.json` 记录各输入及已准备文件的 SHA-256。

```bash
python3 scripts/run/prepare-gpu-parameter-extension.py \
  --output build/gpu-wc-handoff-20261119/adapters \
  --phases build/gpu-parameter-phases-20261119-r6 \
  --native-wc-kernel build/gpu-static-realm-nc/kernel
```

主批次使用 `GPU_PARAM_ADAPTERS=build/gpu-wc-handoff-20261119/adapters` 和 `GPU_PARAM_COHORT=build/gpu-wc-handoff-20261119/remaining.json`，调用 `python3 scripts/maintenance/lab-run.py --run-id gpu-wide-wc-handoff-matrix -- python3 scripts/run/run-gpu-parameter-cohort.py`。完整的一 Client 图形资格由 `lab-run.py --run-id gpu-wide-wc-handoff-720-u1` 执行同一适配器的 `run-direct-r6.py --scheme native --family graphics --profiles glmark-720 --users 1 --native-wc`。每个子项的 `result.json` 记录完整参数。

| 参考数据 | 成功运行记录 |
| --- | --- |
| 共享完整 720p | `param-shared-gfx-r1-graphics-shared-u1` 至 `u3` |
| virgl 完整 720p | `gpu-wide-param-1118-195011-virtio-graphics-graphics-virtio-u1` 至 `u3` |
| 共享、virgl GLES | `gpu-wide-param-1118-181401-shared-gles-gles-shared-u1` 至 `u3` 与 `gpu-wide-param-1118-181401-virtio-gles-gles-virtio-u1` 至 `u3` |
| 共享 MobileNetV2 | `gpu-wide-param-1118-192627-shared-trained-mobilenetv2-200-shared-u1`，双及三 Client 为 `gpu-wide-param-1118-213702-shared-trained-mobilenetv2-200-shared-u2`、`u3` |
| Venus MobileNetV2 | `gpu-wide-param-1118-213702-virtio-trained-mobilenetv2-200-virtio-u1` 至 `u3` |

参考值取自 `build/gpu-parameter-extension-20261119-r14/analysis/parameter-results.csv`。同一 Client 数下每个共享和 virtio-gpu 参考子项均退出 0。Native 图形取历史批次 `fixed-current-native-batch1-20261025-a` 中验收通过的 720p 条件。该批的整体退出码为 1，失败项是另一个 1080p 四进程配置。[历史批次的逐项状态](../archive/20261124/GPU_FIXED_FREQUENCY_GLMARK_20261025.md)

## 5. 三 Client 分时直通的 CPU 争用对照

保持三台 Realm、原 GPU 交接顺序、相同启动栈及 720p 载荷。三个 vCPU 的租约执行核仍为 CPU2、CPU3、CPU2。在每笔租约开始前，把与持有者共核的等待 vCPU 移到 CPU1。当 Client 2 在 CPU3 执行时，Client 1 和 3 可在 CPU2 共核等待。Host CPU1 在本对照中用作等待核，Realm 持续执行，GPU 仍以一次完整应用为租约。[迁移实现](../../scripts/run/gpu_lease_schedule.py)

首个方案通过 Firecracker 暂停等待中的 Realm。`gpu-wc-pause-720-u3-20261119` 退出 1。Client 1、2 分别完成 1065、1063 分。Client 3 在长时间暂停后恢复并取得 GPU，Guest 紧接着报告 RCU 定时器停滞，Panthor 加载等待退出标记超时。该轮保留为失败证据。原始输出、VM 串口和恢复记录位于 `build/lab-runs/gpu-wc-pause-720-u3-20261119/`。

| Client | glmark2 分数，原方案 → vCPU 迁移 | 分差 | 应用执行（s） | 从共同到达到应用输出（s） | 从共同到达到归还 GPU（s） |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 529 → 1064 | +535（+101.13%） | 395.245 → 367.478 | 395.372 → 367.544 | 395.464 → 367.637 |
| 2 | 1058 → 1067 | +9（+0.85%） | 368.946 → 367.578 | 764.482 → 735.283 | 764.572 → 735.372 |
| 3 | 532 → 1062 | +530（+99.62%） | 395.163 → 367.679 | 1159.852 → 1103.122 | 1159.963 → 1103.264 |

持有 GPU 时，三个 Client 的进程 CPU 占用分别为 99.48%、99.48%、99.48% 单核等效。上一轮分别为 49.86%、99.49%、49.86%。三笔都完成 33 个场景，validation 均为 26 成功、1 已知数值例外、6 无判据。Host、FIT、Firecracker、Guest Image、initrd 和 GPU 用户态 rootfs 与上一轮一致。每个 Realm 为 476 MiB、1 vCPU，CPU 固定 1.8 GHz，GPU 采样为 594 MHz。每个条件各测一批。

| 整批指标 | 原方案 | vCPU 迁移 |
| --- | ---: | ---: |
| 第三位从到达到租约选中（s） | 764.574 | 735.374 |
| 至最后应用输出（s） | 1159.852 | 1103.122 |
| 至最终归还 GPU（s） | 1159.963 | 1103.264 |
| 两次实际切换间隔（ms） | 163.742 / 207.199 | 160.810 / 160.505 |
| 申请、驱动加载、卸载和归还累计（ms） | 506.643 | 455.878 |
| 租约内 vCPU 亲和性调整累计（ms） | 0 | 0.301 |
| 最终归还后恢复 vCPU 亲和性（ms） | 0 | 0.126 |

整批至最终归还缩短 56.699 s（4.89%）。该口径包括前两笔执行、设备切换、第三笔执行及最后归还。三套完整场景仍顺序执行，最后一笔仍需等约 735 s。切换间隔从上一个应用返回到下一个应用开始，含这之间的卸载、归还、vCPU 迁移、申请与驱动加载。

### 三 Client 的共享、分时直通与 virtio-gpu 对比

| 方案 | Client 1 得分 | Client 2 得分 | Client 3 得分 | 整批至最后输出（s） |
| --- | ---: | ---: | ---: | ---: |
| GPU 共享 | 334 | 687 | 331 | 404.426 |
| 分时直通，等待 vCPU 迁移 | 1064 | 1067 | 1062 | 1103.122 |
| virtio-gpu（virgl） | 65 | 64 | 64 | 368.824 |

每个 Client 执行完整 720p glmark2 的 33 个场景。分时直通的整批墙钟为共享的 2.73 倍、virgl 的 2.99 倍。分时直通的三个成绩来自顺序执行的独占租约，等候和交接计入整批墙钟。共享与 virgl 的三个 Client 在重叠的执行窗口内各自计分。glmark2 按场景计时，每个方案在相近时长内渲染的帧数可以不同，因此整批墙钟衡量收到全部结果的时间，渲染速度用逐 Client 得分比较。

共享和 virgl 使用前次实测，分时直通取本节复测。此次对照为文档整理，未改运行代码，无新增性能测量。三者图形 Client 均为 1 vCPU、476 MiB，CPU 固定 1.8 GHz，GPU 实际采样 594 MHz。分时直通额外用 CPU1 承接共核的等待 vCPU，共享另有 Proxy Realm，virgl 由 nVHE 下的 Host 渲染后端访问 Mali-G610。各方案的输出观察点见第 3 节。[共享和 virtio-gpu 参考运行](../archive/20261124/GPU_THREE_WAY_PARAMETER_RESULTS_20261119.md)

| 步骤 | run-id | 验收状态 |
| --- | --- | --- |
| 匹配栈临时安装 | `gpu-wc-pause-install-20261119` | 退出 0，检查 Host、SD2 FIT 和 CPU 集合 |
| 迁移方案完整 720p | `gpu-wc-affinity-720-u3-20261119` | 板端负载退出 0，三个 Realm 退出 0，12 份结果文件核对 SHA-256。外层退出 1，收集后清理脚本拒绝该 run-id 前缀 |
| 暂存文件回收 | `gpu-wide-affinity-reclaim-20261119` | 退出 0，按哈希和占用核验后移除本轮三个暂存副本 |
| 原启动栈恢复 | `gpu-wc-affinity-restore-20261119` | 退出 0，原 Host、SD2 固件、protected hVHE、pmthor、CPU0–3 及 300 MHz 空闲频率复核通过 |

迁移方案通过 `lab-run.py` 执行，完整参数在 `build/lab-runs/gpu-wc-affinity-720-u3-20261119/result.json`。运行入口为 `run-direct-r6.py --scheme native --family graphics --profiles glmark-720 --users 3 --memory 476 --native-wc --waiting-vcpu-cpu 1`。逐笔租约、vCPU 迁移，以及启动包与工作负载哈希分别见同目录的 `backend-result.json`、`backend-inputs.json`。该结果作为独立 CPU 布局对照保留。

## 6. 三 Client 同时提交 ML 请求的历史耗时

现有完整模型记录覆盖 MobileNetV2 和 ResNet50，每批三个 Client 齐发同一种模型。检索板端运行清单和参数矩阵，未找到三 Client 同批运行不同完整模型的对照。历史异构批次覆盖不同算子，结果见本节末尾。本节整理已有记录，未改运行代码，无新增性能测量。

每格前一项为整批至最后应用结果的秒数，后一项为三个 Client 的单次正式推理均值再取算术平均，单位 ms／推理。每个 Client 另有 5 次预热、单工作线程与真实 FP32 权重数值校验。MobileNetV2 使用 576 MiB／Client，ResNet50 使用 768 MiB／Client。

| 模型 | 每 Client 正式推理次数 | GPU 共享，秒／ms | 分时直通，秒／ms | virtio-gpu Venus，秒／ms |
| --- | ---: | ---: | ---: | ---: |
| MobileNetV2 | 20 | 14.162 / 101.505 | 30.221 / 61.330 | 10.656 / 127.401 |
| MobileNetV2 | 80 | 21.801 / 107.618 | 41.527 / 61.281 | 18.580 / 123.446 |
| MobileNetV2 | 200 | 36.555 / 105.229 | 61.368 / 52.169 | 33.647 / 114.577 |
| ResNet50 | 20 | 253.171 / 3767.108 | 584.073 / 3097.390 | 首个正式样本前失败 |

共享的整批时间从首次提交算到最后一个 `ML_BENCHMARK_END`。前文的整批表使用计时结束标记 `ML_TIMING_END`，故 MobileNetV2 200 次一行记为 36.314 s。直通和 Venus 取各自 runner 观察到的最后一个应用返回，直通将已有排队、准备、早先租约归还及交接计入整批。直通的 MobileNetV2 200 次采用 write-combine 缓存策略，其余三行取之前的分时实现；第 5 节的等待 vCPU 迁移实测范围为图形。[模型验证与失败记录](../archive/20261124/GPU_THREE_WAY_PARAMETER_RESULTS_20261119.md)

| MobileNetV2 每端 200 次，从共同提交到应用结果 | Client 1（s） | Client 2（s） | Client 3（s） |
| --- | ---: | ---: | ---: |
| GPU 共享 | 36.555 | 28.611 | 34.890 |
| 分时直通 | 22.881 | 38.326 | 61.368 |
| virtio-gpu Venus | 28.504 | 33.637 | 33.647 |

MobileNetV2 200 次中，分时直通最后一个 Client 排队 38.419 s，整批至最后设备归还 61.437 s。ResNet50 的最后一位等待 349.255 s，整批至最后归还 584.146 s。在本批绑核条件下，ResNet50 两个同核 Client 的模型加载分别约 134 s（共享）和 122 s（分时直通），另一位约 63 s 和 60 s。三 Client 的 Venus ResNet50 批次在正式推理前出现 fence 等待和 Host OOM，退出 1，保留失败状态。

最接近多种工作齐发的历史对照是四 Client 分别执行 GEMM128、Conv64C8、Copy1280 和 Softmax256×256。这个固定分配下，整组耗时为共享 29.282 s、分时直通 72.891 s、virtio-gpu virgl 15.420 s。[混合算子的完整请求表](../archive/evidence/gpu-comprehensive-20261114/complete-workflow-tables.md)
