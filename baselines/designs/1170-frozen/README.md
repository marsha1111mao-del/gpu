# 冻结 1170

annotated tag `design/1170-frozen` 指向 `dbfd426fa198a05635bf22a52990c7e4d7b87a9f`，即原 `release/gpu-1170-20261114`。本索引位于其它设计分支上，不需更改冻结提交。[组件 SHA](components.json) · [冻结 manifest](../../gpu-1170-20261114/manifest.json) · [源档身份](accepted-source-identity.json) · [源档与载荷校验](SHA256SUMS)。

Git 检出后，对 OpenCCA 应用并校验 `opencca/scripts/setup/apply-local-patches.py` 所绑定的 `opencca/patches/manifest.json`，不能选上游最新版本。Client/Proxy 使用 `baselines/gpu-1170-20261114/{client,proxy}.config`，以 `scripts/build/build-verified-kernels.sh` 为内核构建入口；Host 使用发行内核配置和 `scripts/build/build-host-kernel-payload.sh`，保留板端匹配的 `LOCALVERSION=-opencca-pmthor-opp3`。固件使用本目录 `u-boot.config`、固定 RMM/TF-A/U-Boot 及固件布局校验。VMM 使用固定组件的 `Cargo.lock`，入口 `scripts/build/build-firecracker-runtime.sh`。构建脚本位于仓库根目录；精确已测二进制从冻结 manifest 选择，文档不保证重新生成的镜像逐字节相同。

验收入口：`python3 scripts/check/resolve-test-artifacts.py --stack 1170 --workload G01 --check-board`。无法解析外部制品时停止，不替代既有期望哈希。
