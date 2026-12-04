# 普通 VM Opt1+2

[组件 SHA](components.json) · [r5 部署哈希](r5-deploy-sha256.json) · [配置](configs/)。Host/Guest 是精确 v3 源档 `build/gpu-1170-normal-kvm-20261202/run-inputs/final-source.tar.gz`（SHA-256 `bdace670534affeb2482e0f16565f66ea7b0b58eeaf8a3fe362151353511c9ce`）按 `reference/r5-final/` 的七份源文件覆盖后的文本变更。Host 变更来自源文件比对，不来自复制树中的无效 `.git` 指针。Client/Proxy 配置从实测 r5 镜像提取。

将 `configs/host.config` 放入独立 Host 输出树的 `.config` 后，沿用 ARM64 GCC 工具链和 `LOCALVERSION=-opencca-pmthor-opp3`：`make -C Linux-Host-GPU O=<绝对输出路径> ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- LOCALVERSION=-opencca-pmthor-opp3 Image`。用 `configs/{client,proxy}.config` 分别置入独立 Guest 输出树，运行 `make -C Linux-Guest-GPU O=<绝对输出路径> ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- CONFIG_EXTRA_FIRMWARE_DIR=<经校验的固件目录> Image`；校验固件、配置、实测 Image 和 release。Firecracker 和固件仍使用登记的固定组件和冻结 FIT，不能加载 Opt1+2 机密 FIT。

`normal-vm-kvm-opt12` 登记 r5 Image 和 `r8-r5final` harness，仅覆盖 Proxy 启动、720p、C03/C09 的入口口径。旧 `normal-vm-kvm/formal-final-v3` 保留。`r11-3c`、`r13-burst` 文本在 `../retained-text/`，仅为各自历史入口，不代表这两次中断批次完成。已准备目标 Host 后先执行 `python3 scripts/check/resolve-test-artifacts.py --stack normal-vm-kvm-opt12 --workload C03 --check-board`。历史 `formal-cycle.sh` 会部署 Host，不是只读命令。
