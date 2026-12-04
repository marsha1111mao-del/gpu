# GPU 设计源码索引

父仓库及项目组件均位于 GitHub `marsha1111mao-del`。逐个设计的 `components.json` 给出 Host、Guest、OpenCCA、RMM、Firecracker 和 deps 的完整 SHA；OpenCCA 的其它嵌套 gitlink 由其固定提交和 `.gitmodules` 确定。变化组件以与父仓库同名的分支和 annotated tag 固定。

| 设计 | 父分支 / annotated tag | Registry 栈 | 配置、补丁、构建和运行 | 溯源状态 |
| --- | --- | --- | --- | --- |
| 冻结 1170 | `release/gpu-1170-20261114` / `design/1170-frozen` | `1170` | [冻结版本](1170-frozen/README.md) | 唯一默认，不移动原发布分支 |
| 机密 Opt1+2 | `design/1170-struct-opt12` / 同名 | `1170-struct-opt12` | [机密 Opt1+2](1170-struct-opt12/README.md) | 七个变更文件的补丁前后 SHA 匹配，无 Opt3 |
| 普通 VM Opt1+2 | `design/normal-vm-opt12` / 同名 | `normal-vm-kvm-opt12` | [普通 VM r5](normal-vm-opt12/README.md) | v3 精确源档加七份 r5 源文件；不替代 v3 |
| System Realm | `design/system-realm-q50-k1-r1` / 同名 | `system-realm` | [Q50/K1/R1](system-realm-q50-k1-r1/README.md) | 回执覆盖源码和历史 Cargo 兼容差分；未端到端重建 |
| 单 Realm 常驻直通 | `design/single-realm-passthrough` / 同名 | `single-realm-passthrough` | [单 Realm 常驻直通](single-realm-passthrough/README.md) | 复用冻结 Host/FIT；固定 Guest WC 和历史 VMM；独立 1P/2P 评估 |
| virtio-gpu/Venus | `design/virtio-gpu-venus` / 同名 | `virtio-gpu` | [Venus](virtio-gpu-venus/README.md) | Guest 留存差分；历史 Host 构建树未找回，未端到端重建 |

检出示例（从父仓库执行；分支与标签同名，使用完整 ref）：

```sh
git fetch origin refs/tags/design/1170-struct-opt12:refs/tags/design/1170-struct-opt12
git switch --detach 'refs/tags/design/1170-struct-opt12^{commit}'
git submodule update --init --recursive
git submodule status --recursive
```

二进制、rootfs、模型及日志留在实验室制品库。其路径、大小及 SHA-256 以[制品登记](../artifact-registry.json)和各设计的构建回执为准。`retained-text/` 是登记脚本、配置的源码副本；[清单](retained-text-manifest.json)给出对应的原路径与 SHA-256。需要恢复这些文本时，先验证副本哈希，再在独立实验树复制到原相对路径；不要覆盖现有冻结输入。通过 `scripts/check/resolve-test-artifacts.py --stack <id> --workload <id> --check-board` 的核验只证明当前板端与指定记录匹配，不是硬件回归。

本次整理与入库未改冻结运行代码，无新增性能测量。
