# 机密共享 1170 Opt1+2

[组件 SHA](components.json) · [原始构建清单](manifest.json) · [编译回执](build-receipt.json) · [固件回执](firmware-receipt.json)。Gitlink 已包含补丁；从冻结组件重建差分时，先应用 `patches/Linux-Guest-GPU.patch` 到 Guest，再应用 `patches/tf-rmm.patch` 到 RMM，各用 `git apply --index`，按 manifest 核对补丁与源码前后 SHA。不要对设计 gitlink 重复打补丁。

以 `configs/client.config` 构建 ARM64 Guest Client，配置独立 `O=` 目录：`make -C Linux-Guest-GPU O=<绝对输出路径> ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- LOCALVERSION=-struct-opt12 Image`。RMM 用 RK3588 defconfig (`-DRMM_CONFIG=rk3588_defcfg`，Debug)，冻结 TF-A 和 `configs/u-boot.config` 重新打包；固件布局和 FIT 命令见回执。Host、Proxy 与 VMM 仍按冻结栈。不要用 Opt3 工作区替代。

`1170-struct-opt12` 的 `run-stage2.py` 和配套 runner 在 `../retained-text/`，按登记路径复原后才可使用。已有 compute、720p、C03 和 C09 各一轮；最终 63 项/C01/G01 未执行。本次未运行所列命令。
