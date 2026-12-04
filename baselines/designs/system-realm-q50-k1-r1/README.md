# System Realm Q50/K1/R1

[组件 SHA](components.json) · [配置](configs/) · [构建回执](receipts/)。保留 Host、Guest、RMM、Firecracker、固定 firecracker-deps 和 persistent worker。源码身份受回执列出的文件范围约束；本次未端到端重建或运行。

Host/Guest 输出目录先放入相应 `.config`；`host-build.json`、`guest-build.json` 保存 ARM64 Image、模块、release 和构建命令；`rmm-build.json` 保存 RK3588 defconfig 的 CMake 命令；`firmware-package/result.json` 保存固件选项与产物身份。路径按独立检出调整，禁止指向冻结输出。

`cargo/source/` 是源码侧，`cargo/staged/` 是原构建阶段。按 `cargo/aws-lc-provenance.json` 验证 `aws-lc-sys 0.26.0` 原 crate，解包到独立目录，执行 `patch -p1 < <设计目录>/cargo/aws-lc-sys-0.26.0.patch`，核验变更文件的前后哈希。将 staged `Cargo.toml` 的历史绝对路径改指向该目录，保留 staged `Cargo.lock`；使用固定工具链和 `cargo build --offline --locked --release --target aarch64-unknown-linux-gnu --bin firecracker`。路径替换不改变锁定版本。

`worker-build.json` 记录编译命令和外部 NCNN 等依赖摘要。历史组装入口 `scripts/build/prepare-system-realm-native.py` 从已核验的本地产物组装，并依赖旧 `build/gpu-timeslice-20261114/prepare-ml-matrix.py` 中的 cpio 编解码；该旧助手路径未能从留存文件中找回。复验现有已登记载荷时，对 `system-realm` 按负载用 resolver 预检，入口为 `scripts/run/run-gpu-system-native.py`。不能用默认 1170 Host/固件代替 System 栈。
