# 普通 VM 共享迁移 1170 优化 1+2：单轮对照结果（2026-12-03）

## 结论

在独立目录 `build/gpu-normal-kvm-opt12-20261203/` 完成 `1170-struct-opt12` 优化 1+2 向普通 KVM VM 的迁移。最终候选 `r5` 功能全 PASS，`clear_reused_bo=1`、`profile=0` 保持不变：

| 负载 | 原普通 VM v3 | 本轮 r5（单轮） | 变化 | 1170 优化 1+2 | 冻结 1170 | Host Native |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 单 Client 720p glmark2 | 1192 | **1186** | -0.5% | 1212 | 1170 | 无同口径值 |
| 双 Client C03 ResNet50/224 | 13.435 s | **10.387 s** | **-22.7%** | 11.699 s | 54.407 s | 19.210 s |
| 双 Client C09 ResNet20/32 | 61.692 s | **64.098 s** | +3.9% | 78.412 s | 128.413 s | 207.188 s |
| 双 Client C01 MobileNetV2/224 | 16.022 s | **16.062 s** | +0.3% | NOT_RUN | 16.568 s | 16.029 s |
| 双 Client G01 1080p glmark2 | 587.5（591/584） | **586.5（586/587）** | -0.2% | NOT_RUN | 515.5 | 597.5 |

P95（C0 / C1，ms）：

| 负载 | 原普通 VM v3 | 本轮 r5 | 1170 优化 1+2 | 冻结 1170 | Host Native |
| --- | ---: | ---: | ---: | ---: | ---: |
| C03 | 669.519 / 672.256 | **526.799 / 527.984** | 607.527 / 624.185 | 2747.975 / 2779.848 | 963.554 / 957.164 |
| C09 | 61.831 / 61.889 | **65.109 / 65.171** | 80.187 / 80.424 | 132.300 / 132.409 | 209.724 / 209.599 |
| C01 | 80.707 / 80.672 | **80.932 / 80.924** | NOT_RUN | 111.305 / 111.079 | 81.258 / 80.853 |

结论：C03 提升明确；720p、C01、G01 基本持平；C09 仍比原普通 VM 慢约 3.9%，未达到“回到 61 s 或更快”的目标。C09-qual 从 r3 的 0.307 s 降到 r5 的 0.159 s，说明 extent 切片修复生效，但完整 1000 次热批仍有小幅回退。

## 最终代码改动

Guest：

- `guest/include/linux/vmshm_comm.h`：新增 `struct vmshm_gpa_extent` 与 65536-extent/512-page 窗口常量。
- `guest/include/linux/panthor_vmshm.h`：`VM_BIND_GPA_REQ` 增加 `extent_count/reserved`，旧逐页格式保留为回退。
- `guest/include/linux/opencca_hvc.h`：新增 HVC68 `opencca_client_gpa_to_hpa_extents()`。
- `guest/drivers/char/realm_gpu.c`：Client 多槽 LRU BO 复用（16 槽/256 MiB 上限、精确尺寸、仅 `NO_MMAP`）、持久 WC `vmap` + `memset_io` + `wmb()` 清零、shrinker、close 释放；GPA 连续页合并为 extent。
- `guest/drivers/gpu/drm/panthor-proxy/panthor_proxy_drv.c`：Proxy 多槽 LRU HPA 翻译缓存（按 `vm/allocation/offset/size` 精确匹配，BO_DESTROY 不删缓存，VM_DESTROY/session close 删除）；HVC68 多窗口翻译与 HVC67 回退。

Host：

- `host/Linux-Host-GPU/arch/arm64/include/asm/kvm_opencca.h`：新增 HVC68 function ID 与 extent 描述符。
- `host/Linux-Host-GPU/arch/arm64/kvm/hypercalls.c`：HVC68 单次 SRCU、按 memslot/VMA 分块批量 GUP、每 chunk 一次 `gpu_session_lock` 批量 `pmthor_gpu_track_pfn`、失败页索引独立保存。

未改动冻结 `1170`、`1170-struct-opt12` 或原 `normal-vm-kvm` 归档。Host 配置 SHA 与原基线一致（`87f30afa...`），仅新增 HVC68 ABI；Guest/Proxy/Host 均重新编译。

最终镜像：

- Host Image：`bbbabf5008ba17fa5f8a39658099fa63f1a7ffd925cc3603fda4c145f8cd616b`
- Client Image：`d9aff8fcc4d7904995a0989ed0ce26c8f1237cc54a87bef6347e904750d019b0`
- Proxy Image：`1162c152eed7533493e62bae5b42d9878878280e3df7df5d42a528ef019ad31b`

## 关键修复与失败记录

1. `r1`：runner 使用已不存在的 `/root/gpu-normal-vm-shared/...` 模板路径，未进入 VM 测试即失败；改为板端现存 `/root/GPU-SFTP` 与已哈希核对的历史资产。
2. `r2`：HVC68 在 `pmthor_gpu_track_pfn()` 返回 `-EBUSY` 时误释放当前 chunk 剩余 GUP 页，触发 Host Oops；改为仅释放当前重复引用。
3. `r3`：功能 PASS，但 `BO_DESTROY` 删除 Proxy HPA 缓存，C09 退化到 122.968 s；保留该失败记录。
4. `r4`：大 BO 的 HVC68 extent 切片 `done - page_offset` 无符号下溢，导致 GPA 偏移 `-PAGE_SIZE`、GPU `CS_BUS_FAULT/CS_INSTR_INVALID`；未放行。
5. 最终修复：`panthor_proxy_expand_extents()` 与 `panthor_proxy_translate_hvc68()` 改用 `cur = done + produced` 游标；恢复多槽 HPA 缓存与 512 页窗口；Host 错误清理改用 `err_idx`，避免 `j == chunk` 越界。

## 命中统计核对

`r5-stats` 的 C09-qual（2 次）短测：Client `BO_CACHE hits=6 misses=2`，Proxy `HPA_CACHE hits=6 misses=64`，两侧命中数一致；`clear_ns=161 ms`、`reused_bytes=956 MB`、`peak_pages=38912`。该短测仅用于统计核对，正式对照仍为 `bo_stats=0/rpc_stats=0`。

## Run-ID 与退出码

| Run-ID | 状态/RC | 说明 |
| --- | --- | --- |
| `gpu-normal-kvm-opt12-20261203-r1` | FAILED / 1 | 模板路径错误，未进入 VM |
| `gpu-normal-kvm-opt12-20261203-r2` | FAILED / 90 | HVC68 `-EBUSY` 引用释放 Oops；自动恢复失败后手动恢复 |
| `gpu-normal-kvm-opt12-20261203-r3` | COMPLETED / 0 | 功能 PASS，但 C09 122.968 s 退化 |
| `gpu-normal-kvm-opt12-20261203-r4` | FAILED / 1 | extent 切片下溢，C09-qual 失败 |
| `gpu-normal-kvm-opt12-20261203-diag1..diag9` | FAILED / 1 | 根因诊断；均保留日志 |
| `gpu-normal-kvm-opt12-20261203-r5` | COMPLETED / 0 | 最终单轮：C09-qual/720p/C03/C09 全 PASS |
| `gpu-normal-kvm-opt12-20261203-r5-extra` | COMPLETED / 0 | C01/G01 补测全 PASS |
| `gpu-normal-kvm-opt12-20261203-r5-stats` | COMPLETED / 0 | BO/HPA cache 命中统计核对 |
| `gpu-normal-kvm-opt12-final-restore-20261203` | COMPLETED / 0 | 恢复冻结 1170 |

日志根目录：`build/gpu-normal-kvm-opt12-20261203/logs/`；板端证据：`logs/board-evidence/`；独占运行记录：`build/lab-runs/`。

## 恢复与边界

- 最终已将 RK `/dev/mmcblk1p3` 恢复为冻结 1170：SHA256 `f79105ad2809859801a39a1dd3f9db9768c41e6b8e8f4d129e78e60f8d90fbb1`。
- `resolve-test-artifacts.py --stack 1170 --workload G01 --check-board`：PASS，无失配。
- `lab-resources.py --check`：无残留 VM/进程/loop/挂载，磁盘余量约 7.4 GiB。
- 本轮为单轮候选对照，不是 5 区组中位数；C09 未达到原普通 VM 水平，后续若继续优化应优先 profile 完整 1000 次 C09 的每请求 3–4 ms 差值，而不是重复跑 720p。
