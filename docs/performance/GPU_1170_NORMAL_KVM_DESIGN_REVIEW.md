# 1170 普通 VM 副本：设计审核稿（2026-12-02）

当前候选从冻结 1170 Guest 源码恢复，代码、镜像和脚本放在
`build/gpu-1170-normal-kvm-20261202/`。旧 `d00c872e4` 目录已清理，历史日志与源码差异
保留在该目录下的 `archives/retired-normal-vm/`。
用户已批准正式矩阵。以下历史数据保留为功能准入与热点诊断；正式主结果及
失败、恢复证据统一见 [安全机制消融结果](GPU_1170_SECURITY_ABLATION_RESULTS.md)。
最终主口径（复用清零=1）已完成：单端 720p **1192**，C09 两区组中位数
**61.692209 s**，C01 **16.021713 s**，C03 **13.434740 s**，双端 1080p
平均 **587.5**。外层 rc=0，离线审计 8/8 PASS，冻结 Host 已恢复。

最新候选完整单 Client 720p **1180 分**，C09 qual 两端 **20.902 / 29.728 ms**，
参考 digest 和全输出比较均通过。两项外层命令 rc=0，恢复已核验。
这组审核时数据使用免清零策略，不能作为正式主口径的安全成本依据。
批准后的主口径恢复 `clear_reused_bo=1`，复用 BO 经持久 WC 映射整块清零，
避免 WB 清零后逐页 cache clean/invalidate；初次分配仍零填充并维护 WB 别名。
`clear_reused_bo=0` 只在附加 C09 对照中使用。

## 分层

| 层 | 当前职责 | 数据与生命周期 |
| --- | --- | --- |
| Host KVM | HVC 65 共享控制页与 vIRQ；HVC 67 翻译指定 Client 的 GPA 页列表 | remote GUP 在 Client 的 mm 中取得页面；pmthor session 固定页面，设备停止后释放 |
| Proxy Guest | 原生 Panthor GPUVM、页表、group/ring、调度、物理 IRQ 转发后的处理、tiler heap | 直接把 HPA 写入 GPU 页表；数据 BO 不分配于 Proxy，也不需要 Proxy CPU 别名 |
| Client Guest | DRM ioctl、本地 drm_syncobj/dma_fence、BO 普通内存分配、本地依赖调度 | 数据页属于 Client RAM；mmap 使用 WC；不发送 SYNCOBJ RPC |

HPA 页表叶项直接建表，表页仍使用 Proxy 本地 GPA 翻译。
曾用于排障的 Proxy IPA 镜像窗口和 Host mirror 表已删除。
KVM 没有 Mali 页表、CSG、ring、doorbell 寄存器或 GPU 完成判定逻辑。

## 请求路径

1. BO_CREATE 在 Client 按需分配普通页面。Proxy 的 BO_IMPORT 只建立功能句柄镜像，
   不切分共享数据池。新分配仍初始化为零。
2. VM_BIND 将实际 GPA 页列表发布到共享控制区，通过一次 RPC 让 Proxy 翻译并
   批量安装叶项。HVC 受一页数组容量限制，内部可分批翻译；不再有 RMM
   RESERVE/APPLY/COMMIT、RTT 校验、事务 journal 或 BO_UNCACHED 转换。
3. GROUP_SUBMIT 先解析本地 syncobj 依赖，再向 Proxy 发命令列表。
   原生 Panthor 调度器执行；各队列 scheduler finished fence 聚合后才发布完成。
4. 完成回调向共享页写入 cookie 与原生 fence 状态，以 release/acquire 顺序发布，
   再通过 xshm NOTIFY 唤醒 Client。Client 文件注册各自的通知回调，本地工作队列
   检查完成记录并 signal 本地 fence，GPU 错误不会变成成功完成。
5. BO 的 VMA 和映射持有引用。最后一个引用释放后，大 BO 可进入同一个 DRM 文件
   的单槽缓存。Proxy 同样只保留一份大分配的 HPA 元数据，按分配 ID、偏移、长度
   匹配，引用由 pmthor session 保持。对象不跨文件复用。

## 已修正的迁移问题

- 稀疏 core mask 取实际设备交集；max cores 裁剪后不再被覆盖。
- GROUP_CREATE 使用输出结构中的 native handle；初始化真实 group pool 和 GPUVM。
- 完成 cookie 不再被 pad 校验拒绝；同步数组不再传 NULL。
- 提交前取得所有队列的 scheduler fence，避免 push 后读已清空的 job 指针。
- 完成回调不重入 fence 锁；共享完成页与 GPA 描述符区不再与 ring 分配区重叠。
- 非连续 Client 页不再被误当作连续 GPA；跨 VM GUP 不再错误使用 Proxy 的 mm。
- 删除全局 session 变量和单个文件覆盖全局唤醒回调的问题。
- tiler heap 使用真实 native backing，替换未映射的固定地址占位实现。
- 旧验证脚本的 CPU reference PASS 误判已撤回；当前验证还要求 GPU 数值比较、
  完整采样与无内核/生命周期错误。

## 性能诊断

所有下列 C09 试次均为每端 5 次预热、2 次计时；CPU 请求 1800 MHz，GPU 请求
600 MHz，Proxy/C0/C1 绑 CPU1/2/3，FP32，单应用线程。

| 候选变化 | C0 / C1 均值（ms） | 证据 run-id |
| --- | ---: | --- |
| 首次完整功能版 | 536.060 / 535.969 | `normal-kvm-direct-hpa-qual-20261202-r5` |
| 按 L3 批量写 HPA 叶项 | 269.977 / 270.221 | `normal-kvm-c09-hpa-batch-20261202-r1` |
| 恢复 1170 的同文件大 BO 复用 | 200.326 / 198.499 | `normal-kvm-c09-bo-reuse-20261202-r1` |
| 复用已固定页面的 HPA 列表 | 160.233 / 158.910 | `normal-kvm-c09-hpa-reuse-20261202-r1` |
| 同文件复用不做整块清零 | 20.902 / 29.728 | `normal-kvm-c09-reuse-no-clear-20261202-r1` |

所有上述试次的 GPU 全输出比较与两端参考 digest 均通过。
原生 profiling 中 120 次 run_job 累计约 0.293 ms，锁等待累计约 7.9 us；
旧原型的调度锁瓶颈未复现。逐页建表时 VM_BIND_GPA 累计 2.735 s，批量建表后
降到 0.733 s，加入 HPA 列表复用后约 0.208 s。上述累计窗口含加载和预热，
不能直接相加作为单次推理分解。

原始日志：`build/gpu-1170-normal-kvm-20261202/logs/board-evidence/<run-id>/`。
各试次独立验证器：隔离目录 `logs/<run-id>-validation.json`。
实际命令与退出码：`build/lab-runs/<run-id>/result.json`；这些 C09 试次 rc=0。

## 复用清零选项

`realm_gpu.clear_reused_bo=0` 是审核时候选的显式策略：仅同一 DRM 文件
中已无引用的缓存数据 BO 保留内容。新分配、原生硬件控制页与 tiler heap 的
初始化不受影响。设为 1 可恢复复用清零，数值正确性仍以逐负载校验为准。

这项策略对 C09 的性能影响很大，必须在正式消融中单列。不能把采用不同
分配/清零策略的 Native、普通 VM、1170 的差值无条件解释成纯虚拟化或安全成本。

## 审核时条件与批准后的处理

- 审核时内存为 bring-up 配置：Proxy 1536 MiB、控制区 32 MiB/Client；C09 Client
  384 MiB，720p Client 476 MiB。正式候选改为 Proxy 308 MiB、控制区每端 2049 页；
  单端 720p Client 452 MiB、G01 476 MiB、C09/C01 576 MiB、C03 768 MiB。
- Guest 工作负载已走 HVC/原生 GPU 路径，但 Host pmthor 打开/回收仍调用既有
  RMM quiesce。按用户批准保留这一生命周期操作，报告中明确披露；GPU 热路径
  使用普通 KVM 与原生 Panthor，不能宣称设备整个生命周期零 RMM/EL3。
- 已删除 Proxy 遗留的 RMM IRQ observation worker；旧主线及冻结归档保持原样。
- 此文的历史 C09 是 qual 小样本。正式矩阵使用固定输入、双端共同起跑、
  worker 真实退出码和独立样本审计；主结果见消融结果报告。
- 新 BO/HPA 复用候选的单端完整 720p 为 **1180 分**，run-id
  `normal-kvm-trusted-reuse-720p-20261202`，33 个评分场景，validation 26/1/6，
  Mali-G610，BO_CREATE/VM_BIND/OOM 错误为 0，负载与外层 rc=0。
  固定输入清单：隔离目录 `logs/trusted-reuse-final-inputs.sha256`。
  此前 1182 分候选的收尾 rc=2 仍保留；两次来自不同候选，不能合并为中位数。

完整 720p 命令（凭据通过私有环境提供）：

```sh
PROFILE=0 MODE=glmark BO_REUSE_CLEAR=0 \
TASK_INPUTS=/home/mzh/gpu/build/gpu-1170-normal-kvm-20261202/run-inputs/trusted-reuse-720 \
TASK_HOST_IMAGE=/home/mzh/gpu/build/gpu-1170-normal-kvm-20261202/run-inputs/trusted-reuse-720/HostImage \
python3 scripts/maintenance/lab-run.py --allow-rk-reboot \
  --run-id normal-kvm-trusted-reuse-720p-20261202 -- \
  bash build/gpu-1170-normal-kvm-20261202/run-inputs/trusted-reuse-720/run-managed-cycle.sh
```

C09 优化候选命令：同一入口，设 `PROFILE=1 MODE=c09 BO_REUSE_CLEAR=0`，
输入目录为 `run-inputs/c09-reuse-no-clear-r1`，run-id 为
`normal-kvm-c09-reuse-no-clear-20261202-r1`。验证器 rc=0，外层 rc=0。
原始命令完整参数保存在各自 `build/lab-runs/<run-id>/result.json`。

所有硬件运行均在独占锁下进行，阶段性退出恢复冻结 Host Image：
`f79105ad2809859801a39a1dd3f9db9768c41e6b8e8f4d129e78e60f8d90fbb1`。
恢复健康 JSON 核验 `6.12.0-opencca-pmthor-opp3`、pmthor、CPU0-3 与
`rme_capability=1`。TF-A/RMM/U-Boot 固件未刷写。
