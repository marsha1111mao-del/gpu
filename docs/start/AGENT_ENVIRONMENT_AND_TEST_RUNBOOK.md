# GPU虚拟化：环境部署与测试手册

默认使用 [GPU 1170 主版本](../performance/00_ARCHITECTURE_AND_BASELINE.md)开展开发、测试和回归。GPU 1200 作为性能实验版本保留，专项复验时使用其匹配的冻结载荷。所有控制机命令默认在仓库根目录执行。早期阶段见[历史手册](../archive/20261114/AGENT_RUNBOOK_HISTORY_BEFORE_NORMALIZATION_20261114.md)。

三方扩展实验（174批）历史记录已归档至[2026-11-14归档](../archive/20261124/GPU_COMPREHENSIVE_EXPERIMENT_RESULTS_20261114.md)；最新四方案 140 轮正式评估、System Q 扫频与内存总表见[性能当前结果](../performance/04_CURRENT_RESULTS_AND_MEMORY.md)。这不提升MEM05或物理隔离的未验证范围。

优化与回归不再运行Native性能基准，使用注明条件的历史分数。virtio-gpu对照的Host硬件后端须先核对独立nVHE前提和恢复方案，项目默认保持protected hVHE；两种模式信任边界不同。硬件操作仍走独占入口。

## 1. 目标、阅读顺序与证据边界

本手册面向只拿到 Git 仓库的新 Agent，按“识别环境 → 恢复固定载荷 → 连接硬件 → 必要时部署 → 执行测试 → 保存证据”的顺序操作。不要依赖原开发机的绝对路径、已编译缓存、SSH 私钥或聊天上下文。

先读本文第 2–5 节，确认自己属于哪种场景，再选择对应部署分支：

| 现场状态 | 应执行的路径 | 完成条件 |
| --- | --- | --- |
| 新控制机，现有 RK 板运行正确 Host | clone/bootstrap → 网络发现 → 只读检查 → 第 8 节测试 | 不需要重刷 SD |
| RK 可登录，但 Host 内核或模块不匹配 | 第 6 节准备 Image/模块 → 第 7.2 节更新 SD kernel 分区 | 串口、SSH、GPU 驱动和模块一致 |
| Pi 是新装系统 | 第 5 节准备刷机工具及硬件控制 | 能识别 UART、Maskrom、SD |
| RK 是空白 SD 或无法启动 | 第 7.3 节准备完整 Host 系统和固件 | 先恢复 Host，再运行 Guest 测试 |
| 正常测试失败 | 第 10 节保存证据、按层排查 | 定位失败层，不能只重跑到偶然通过 |

相关文档的职责：

- 本文是环境与执行流程的主入口。
- [开发与产物管理](DEVELOPMENT_AND_ARTIFACT_HYGIENE.md)：资源检查、硬件测试独占入口、snapshot 保留与清理、日志回收。测试命令通过 `scripts/maintenance/lab-run.py --run-id <唯一ID> -- <下文测试命令>` 执行，整套回归只包一层。
- [快速复现](FRESH_CLONE.md)：已有健康板端时的最短路径。
- [Pi 刷机操作手册](RASPBERRY_PI_FLASH_RUNBOOK.md)：Maskrom、串口、SD 刷写流程。
- [硬件清单与接线图](HARDWARE_WIRING_GUIDE.md)：Rock 5B、树莓派、MOSFET 与串口硬件连线。
- [载荷与来源](../../GPU-SFTP/ARTIFACTS.md)：归档、rootfs、NCNN/glmark 来源与重建要求。
- 早期 2026-10-15/18 普通 VM 历史记录已归档至 [docs/archive/20261018/](../archive/20261018/README.md)，不作为当前测试配置依据。

本次没有对空白实体 SD 重新执行整盘刷写。空白板部署章节整合了现有构建、镜像和刷机流程，需要现场完成并记录验证。普通 PC 只承担控制/构建；实际 GPU 测试依赖物理 RK3588 与匹配的 OpenCCA 环境。

## 2. 系统拓扑与各组件职责

```mermaid
flowchart LR
    PC[Linux 控制机 / Git 与构建] -->|SSH / 文件同步| RK[RK3588 Host / KVM / pmthor]
    PC -->|SSH| PI[Raspberry Pi 刷机机]
    PI -->|USB OTG / UART / 电源| RK
    RK --> C[Client Realm / 私有 BO 与本地 DRM]
    RK --> P[Proxy Realm / 功能对象与编排]
    C <-->|控制通道 / RPC| P
    C -->|页面与任务授权| R[RMM / 可信 GPU 后端]
    P -->|受限服务请求| R
    R -->|页表 / 控制 / 完成检查| GPU[Mali GPU / 固件]
    C <-->|获授权的私有数据访问| GPU
```

| 组件 | 当前负责什么 | 核心源码或配置 |
| --- | --- | --- |
| Host Linux | KVM、设备集成、运行环境和原生/直通测试；不作为私有共享的页面授权依据 | `Linux-Host-GPU/` |
| Client Linux | 私有 BO、本地 DRM/syncobj、映射意图、任务依赖与结果交付 | `Linux-Guest-GPU/` |
| Proxy Linux | RPC、GEM/GPUVM 等功能元数据与已授权任务编排；受限服务启动后由可信后端控制设备 | 同一 Guest 源码的 Proxy 配置 |
| Firecracker | 启动 Realm、绑定运行输入和设备集成 | `firecracker/Firecracker-CCA-MZH/` |
| RMM xshm | 共享控制内存授权、持久事件和控制通知 IRQ | `opencca/tf-rmm/runtime/core/` |
| RMM GPU 后端与平台固件 | 真实 GPU 页表、对象/任务授权、FW/敏感控制、完成与撤权协议 | `opencca/tf-rmm/` 等 |
| 运行树 | 冻结内核、用户态、rootfs、配置与按 run-id 保存的证据 | `GPU-SFTP/` |

私有共享由一个 Proxy 服务一个或多个 Client；GPU 业务 BO 留在各 Client，RPC 池用于控制通信。直通将 GPU 提供给单 VM，Host 原生性能测试临时切换到 panthor，均继续单独保留。共享测试通常要求 Host GPU 绑定 pmthor，结束后核验恢复。OpenCCA 的功能执行不等于目标 CCA 平台的完整 CPU/DMA/MMIO 隔离已经获得实体证明。

## 3. 控制机从零准备

### 3.1 依赖、磁盘和仓库恢复

推荐 Ubuntu 24.04 / Debian，Python ≥ 3.10。仅恢复运行载荷至少预留 10 GiB；构建多个内核、固件及 Host 镜像需要明显更多空间。先运行 `df -h`，避免构建中途耗尽磁盘。

使用 WSL 2 时，一并核对虚拟磁盘文件所在 Windows 卷的余量。构建前的容量估算和收尾记录按[控制机产物管理](DEVELOPMENT_AND_ARTIFACT_HYGIENE.md#控制机构建与产物生命周期)执行。

```bash
sudo apt-get update
sudo apt-get install -y git curl ca-certificates python3 openssh-client \
    sshpass rsync file xz-utils

git clone https://github.com/marsha1111mao-del/gpu.git
cd gpu
export WORKSPACE="$PWD"
./scripts/setup/bootstrap.sh
python3 scripts/check/check-checkout.py
```

bootstrap 初始化固定提交的第一层子模块，按manifest恢复固定运行文件，下载并校验两个 Guest rootfs。公开 clone 和下载不需要开发者 GitHub 身份。

```bash
git rev-parse HEAD
git submodule status
python3 scripts/artifacts/restore-runtime.py --check
```

子模块状态中的 `-` 表示未初始化，`+` 表示提交与父仓库指针不同。不要把未初始化或任意最新分支当成已验证版本。仅在无需下载镜像时使用 `bootstrap.sh --no-rootfs`；这不代表已经具备运行环境。

归档恢复默认拒绝覆盖不同内容的本地文件。如果此前自行构建了载荷，先备份，确实需要恢复基线时再执行：

```bash
python3 scripts/artifacts/restore-runtime.py --force
```

`--force` 会替换运行目标，不会把自行构建的文件自动归档。`check-checkout.py` 是固定基线检查；自行重建后哈希不同可能是预期结果，必须明确记录“源码构建组合”，不能继续称其为原二进制基线。

### 3.2 两类 rootfs 必须区分

| 文件/位置 | 用途 | 获取方式 |
| --- | --- | --- |
| `GPU-SFTP` 中 manifest 指定的 `rootfs.ext2` | 精简 Guest 基础系统 | bootstrap 固定 Release |
| `rootfs-panfrost.ext4` | 带 Mesa/Panfrost 用户态的 Guest 基础系统 | 同上 |
| `opencca/rootfs/opencca-image-rockchip-rock5b-rk3588.img` | 物理 RK 的完整 Host SD 系统 | 单独准备或 Debos 构建 |

前两个 Guest 镜像不能作为整盘 Host 镜像刷入 SD。Release `rootfs-20260603` 的两个文件合计约 1.75 GiB；大小和 SHA-256 以 `GPU-SFTP/rootfs-manifest.json` 为准。运行脚本制作测试副本并注入载荷，不依赖旧开发机曾手工修改的镜像副本。

## 4. 发现设备、设置变量并检查板端

### 4.1 找到机器，先验证角色

现有实验室地址如下，迁移网络时必须重新确认：

| 角色 | 地址 | 识别方式 |
| --- | --- | --- |
| Pi 有线首选 | `mzh@192.168.31.189` | `/home/mzh/opencca-flash/flash.sh` |
| 同一 Pi 无线备用 | `mzh@192.168.31.52` | 同一设备，不是第二台 Pi |
| RK3588 | `root@192.168.31.18` | GPU platform 设备、pmthor、OpenCCA 内核 |

```bash
ip -br addr
ip route
scripts/net/discover-opencca-hosts.sh --cidr 192.168.31.0/24
```

脚本仅支持指定的 `/24` 扫描；自定义用户与凭据可用 `PI_USER/PI_PASS/RK_USER/RK_PASS` 环境变量。全新 Pi 尚未安装 `flash.sh` 时，自动角色识别可能找不到它，需要从路由器租约或现场终端获得地址，再完成第 5 节。不要仅凭端口 22 开放认定角色。

扫描失败时先判断控制机能否创建 socket；`Operation not permitted` 可能来自执行环境权限，并不能证明板子离线。不要因为临时 DHCP 变化直接使用 `--update-docs` 替换全部文档地址。

### 4.2 设置统一会话变量

以下凭据交互读取，不保存到仓库。换成自己的地址与账号；已有实验室的初始密码应从设备管理者获取。

```bash
export PI_HOST=mzh@192.168.31.189
export RK_HOST=root@192.168.31.18
read -rsp 'Pi SSH password: ' PI_PASSWORD; echo
read -rsp 'Pi sudo password: ' PI_SUDO_PASSWORD; echo
read -rsp 'RK SSH password: ' RK_PASSWORD; echo
export PI_PASSWORD PI_SUDO_PASSWORD RK_PASSWORD

export REMOTE_HOST="${RK_HOST#*@}"
export REMOTE_USER="${RK_HOST%@*}"
export REMOTE_PASS="$RK_PASSWORD"
export REMOTE_ROOT=/root/GPU-SFTP

export OPENCCA_RPI_HOST="$PI_HOST"
export OPENCCA_RPI_PASSWORD="$PI_PASSWORD"
export OPENCCA_RPI_SUDO_PASSWORD="$PI_SUDO_PASSWORD"
export OPENCCA_RK_HOST="$RK_HOST"
export OPENCCA_RK_PASSWORD="$RK_PASSWORD"
export OPENCCA_FIRMWARE_STORAGE_ID=2
export OPENCCA_KERNEL_STORAGE_ID=2
export OPENCCA_ROOTFS_STORAGE_ID=2
```

测试脚本使用 `REMOTE_*`；刷机脚本使用 `OPENCCA_*`。只设置其中一组不会自动配置另一组。变量应保留在同一 shell，避免凭据进入提交、终端截图和交接报告。

### 4.3 只读检查 Host

```bash
SSHPASS="$RK_PASSWORD" sshpass -e ssh -o StrictHostKeyChecking=accept-new "$RK_HOST" 'bash -s' <<'RK'
uname -a
ip -br addr
findmnt /
lsblk -o NAME,SIZE,FSTYPE,PARTLABEL,MOUNTPOINTS
cat /proc/cmdline
cat /sys/devices/system/cpu/online
ls -l /dev/kvm /dev/pmthor
readlink -f /sys/bus/platform/devices/fb000000.gpu/driver
lsmod | grep -E 'pmthor|panthor' || true
modinfo pmthor_drv 2>/dev/null | head -n 12
modinfo panthor 2>/dev/null | head -n 12
pgrep -af 'firecracker|vmshm-broker' || true
df -h / /root
RK
```

基线应满足：Host 为匹配的 OpenCCA pmthor 内核；`/dev/kvm`、`/dev/pmthor` 存在；GPU driver 链接尾部为 `pmthor`；没有其他测试的 VM/broker；CPU 通常在线 `0-1`。直通对比还要求同一内核版本下有可加载的 `panthor.ko` 与 `pmthor_drv.ko`。

如果已有他人的 VM，先确认归属，不要直接 `pkill firecracker`。普通测试需要独占当前 GPU 环境，禁止并行启动两套回归。

板端基础依赖为 bash、tar、mount、losetup、timeout、dmesg、taskset、modprobe、Python 3、SSH 和足够工作空间。缺失时在 RK 上安装：

```bash
apt-get update
apt-get install -y rsync python3 util-linux kmod coreutils tar
```

当前板端 rsync 已安装为 3.5.0，无需再专门测 rsync。单 Client 的 tar 兼容路径也已修复首次 rootfs 同步。部署过程本身应通过 SHA 校验文件，不额外建立 rsync 性能测试。

现有固定网络由 Pi NetworkManager 与 RK systemd-networkd 管理。Pi 有线 `.189` 优先，无线 `.52` 备用；RK 配置在 `/etc/systemd/network/10-opencca-lan.network`，当前接口 `enP4p65s0`。换网时先确认真实接口、网段、网关和 DNS。路由器应对静态 IP 做 reservation 或排除，避免地址冲突；不要远程直接覆盖网络配置而没有 UART 恢复路径。

## 5. 全新 Pi 与硬件控制准备

已有健康 RK 时可以先完成测试，不必为了新控制机重新配置 Pi 或进入 Maskrom。

### 5.1 接线与设备枚举

- Pi 与 RK 接入控制机可达的局域网。
- Pi USB 连接 RK 的 OTG/Maskrom 口；普通 USB 外设口不能替代。
- 独立 USB-TTL 接 RK UART：TX→RX、RX→TX、GND→GND，使用 3.3V TTL。
- UART 默认 `/dev/ttyUSB0`、1500000 波特、8N1、无流控；设备名变化时先查 `/dev/serial/by-id/`。
- Maskrom USB 常见标识 `2207:350b`；正常启动不要求始终出现在 Maskrom。
- GPIO/继电器接 Maskrom 按键与电源的方式必须核对真实接线。插座命令成功并不证明板子断电；USB 可能反向供电。

### 5.2 恢复 Pi 工具目录

控制机先恢复固件相关源码和上游补丁：

```bash
./scripts/setup/bootstrap.sh --firmware
python3 opencca/scripts/setup/apply-local-patches.py --check
```

Pi 上安装依赖：

```bash
sudo apt-get update
sudo apt-get install -y git rsync python3 python3-venv python3-dev \
    build-essential minicom usbutils libusb-1.0-0 uhubctl
mkdir -p /home/mzh/opencca-flash
```

如果 Pi 账号不是 `mzh`，调整目标路径，并设置 `OPENCCA_RPI_FLASH_ROOT`。控制机复制已打补丁的工具和 loader：

```bash
SSHPASS="$PI_PASSWORD" sshpass -e rsync -a \
    --exclude=.git --exclude=.env \
    opencca/opencca-flash/ "$PI_HOST:/home/mzh/opencca-flash/"
SSHPASS="$PI_PASSWORD" sshpass -e rsync -a \
    opencca/opencca-assets/rk3588/rk3588_spl_loader_v1.16.113.bin \
    "$PI_HOST:/home/mzh/opencca-flash/tools/rk3588/"
```

Pi 上选择与 `uname -m` 对应的工具。下例适用于 64 位 ARM Pi：

```bash
cd /home/mzh/opencca-flash
uname -m
ln -sfn rkdeveloptool-arm64 tools/rkdeveloptool
chmod +x tools/rkdeveloptool-arm64
cp -n .env.template .env
mkdir -p snapshot
python3 -m venv board/maskrom/venv
board/maskrom/venv/bin/pip install -r board/maskrom/requirements.txt
./flash.sh help
```

`board/maskrom/maskrom.sh` 使用的环境就是 `board/maskrom/venv`。这里显式安装依赖并检查退出码，避免旧 setup 脚本中的 `|| true` 隐藏安装失败。

编辑本地 `.env`，逐项核对 `OPENCCA_SPL_LOADER`、`OPENCCA_RKDEVELOP_TOOL`、`OPENCCA_TTYUSB`、GPIO 引脚、电源脚本、USB hub/端口。模板的 GPIO 11、Tasmota 地址和 USB 端口只是默认示例，不能证明新接线可用。保留 SPL v1.16.113；不要将含设备 token 的 `.env` 提交。

### 5.3 手动恢复链路

在 Pi 上用 `lsusb`、`sudo ./tools/rkdeveloptool ld` 检查 Maskrom；用 `./flash.sh minicom` 查看串口。自动控制未配置好时可手动按住 Maskrom 键后上电，确认工具列出 Maskrom 再松开。具体操作参见 Pi 手册。没有确认目标存储与分区前，不运行写入命令。

## 6. 从源码构建：按目标选择

复现已有结果优先使用固定载荷；只有修改代码或必须更换系统时才重建。构建成功只证明可编译，新组合仍需硬件回归。

开始前按[控制机产物管理](DEVELOPMENT_AND_ARTIFACT_HYGIENE.md#控制机构建与产物生命周期)选择兼容的增量构建目录，明确本轮需要冻结的载荷和测试证据，并在任务结束后按原路径回收暂存文件。

### 6.1 内核、模块与探针

```bash
sudo apt-get install -y build-essential gcc-aarch64-linux-gnu \
    g++-aarch64-linux-gnu flex bison bc libssl-dev libelf-dev \
    device-tree-compiler libdrm-dev pkg-config cmake ninja-build clang lld meson
JOBS=8 ./scripts/build/build-verified-kernels.sh
./scripts/build/build-panthor-ioctl-smoke.sh
./scripts/build/build-pfn-lifetime.sh
```

四种配置位于 `configs/verified-20261015/`，分别为 Host、Client、Proxy、passthrough。可只构建一个角色：`build-verified-kernels.sh host`。此入口要求源码目录没有 in-tree `.config/include/config`，输出在 `build/verified-kernels/`，再复制 Image 到运行树。不要为了满足此条件删除有价值的开发目录；另建干净 clone 即可。

IOCTL 探针默认从目标 Guest 内核执行 `headers_install` 导出 DRM UAPI，不能直接替换为控制机的较新头文件。当前私有同步对象由 Client 的本地 DRM 核心处理；探针仍应与目标内核的结构大小、功能和返回语义匹配。显式覆盖 `DRM_UAPI` 时记录来源，不能继承旧代理同步对象路径的测试结论。

| 角色 | 运行 Image 目标 |
| --- | --- |
| Host | `GPU-SFTP/linux-host-kernel/Image` |
| Client | `GPU-SFTP/firecracker-bins/kernels/realm-xshm/Image` |
| Proxy | `GPU-SFTP/firecracker-bins/kernels/realm-xshm/proxy/Image` |
| passthrough | `GPU-SFTP/firecracker-bins/kernels/passthrough/Image` |

需要完整 Host 模块时使用单独的 in-tree 构建入口：

```bash
INSTALL_MODULES=1 JOBS=8 ./scripts/build/build-host-kernel-payload.sh
```

它在缺少 `.config` 时初始化固定配置，默认 release 后缀为 `-opencca-pmthor`。模块暂存至 `GPU-SFTP/linux-host-kernel/modules-staging/lib/modules/<kernelrelease>/`。部署 Image、模块、initrd 时必须使用同一 kernelrelease，目标端执行 `depmod`。只更换 Image 可能导致直通切换时 `invalid module format`。

### 6.2 Firecracker

按 rustup 的安装方式准备 Rust，再使用真正的 ARM64 musl 工具链：

```bash
rustup toolchain install 1.83.0 --profile minimal
rustup target add --toolchain 1.83.0 aarch64-unknown-linux-musl
LINKER=/path/to/aarch64-linux-musl-gcc ./scripts/build/build-firecracker-runtime.sh
```

`/path/to/...` 必须换成已安装且 `--version` 可执行的真实路径。glibc 的 `aarch64-linux-gnu-gcc` 不能充当 musl linker。组件使用 Cargo.lock；不要用依赖升级解决构建问题。`firecracker-deps` 的 rust-vmm-ci 子模块映射已补齐，必要时在该仓库执行 `git submodule update --init --recursive`。

### 6.3 OpenCCA 固件与上游补丁

```bash
./scripts/setup/bootstrap.sh --firmware
python3 opencca/scripts/setup/apply-local-patches.py --check
mkdir -p opencca/snapshot
```

`opencca/patches/manifest.json` 固定上游提交、六组补丁及 loader 来源。补丁应用后上游子仓库有 tracked diff 是预期状态，校验器还会检查 diff 与清单是否一致。不要 reset 掉补丁，或在已有补丁上随意继续应用旧 mail patch。

固件构建入口为：

```bash
make -C opencca/opencca-build/buildconf -f firmware_opencca.mk NPROC=8 build
```

先读 `env_aarch64.mk`，准备它要求的 `aarch64-none-linux-gnu-` 工具链，或显式配置兼容前缀。原开发机工具链绝对路径不能直接复制到新机器。检查 compiler、CMake、Python、交叉 binutils 后再开始；不要盲目执行旧工具链下载脚本。输出检查 `opencca/snapshot/` 下的 `idbloader.img`、`u-boot.itb`、`tf-rmm.elf`、`bl31.elf`。本次 RMM 源码构建通过，但没有重新证明新控制机完整 TF-A/U-Boot 编译和实体刷写。

### 6.4 GLES、ML、NCNN 与 glmark2

RK 上源码编译 GLES/ML 需 gcc、pkg-config、`libegl1-mesa-dev`、`libgles2-mesa-dev`、`libgbm-dev`、`libdrm-dev`。单项测试省略 `--skip-gles-remote-build` 即从仓库当前 C 源码编译；复现固定载荷则保留该选项。

NCNN 和 glmark 的实际使用源码随 `GPU-SFTP/runtime/` 归档提供，先解压到新目录再构建：

- NCNN 为 `20260526`，含 glslang。CMake Release，`NCNN_VULKAN=ON`、`NCNN_BUILD_BENCHMARK=ON`，关闭不需要的 tools/examples/tests/python。保留 Vulkan probe、三个完整 param 和依赖库。静态链接关系以实际 `benchmark/CMakeFiles/benchncnn.dir/link.txt` 为准。
- glmark2 使用定制 null swap 源码，Meson flavor 为 `null-glesv2`；安装后按运行布局提供 `glmark2-es2-null-noop`、data 和动态依赖。最终测试明确使用 `frame-end finish`。不能用未经修改的 null 二进制替代后仍沿用原结果。

本次验证了既有 NCNN/glmark 载荷运行，没有重新完成所有第三方源码的独立干净构建。来源、许可证与哈希参见 ARTIFACTS。

## 7. 部署分支

### 7.1 健康 Host：只部署测试运行树

完成第 4 节检查后，准备匹配的 Realm 冻结包（Client/Proxy Image、initrd、runner 及 SHA 清单），确认板端只读 Panfrost rootfs、Firecracker 和 Host/RMM。ABI 6 清理候选必须成套构建，不得把新 runner 或工具放入旧基线包后沿用旧成绩。按第 8 节在租约中运行；健康 Host 不需要刷写。`run-realm-xshm.py` 只同步变化的冻结文件，不部署 Host/RMM/rootfs。

### 7.2 只更新 Host SD kernel 分区

当前布局为 p3 `PARTLABEL=kernel`，128 MiB ext4/extlinux，起始 LBA `0x8000`；p4 `PARTLABEL=root`，起始 LBA `0x48000`，挂载 `/`。旧布局 root 从 `0x8000` 开始时绝不能直接写 kernel。

先从实际启动分区的 extlinux 配置确认 Image/initrd/DTB 路径、root 参数与 cmdline，再备份旧启动文件和匹配模块。下面所有 `/path/to/` 均为需要自行确认的输入：

```bash
./opencca/scripts/image/build-raw-kernel-image.sh \
    --image "$WORKSPACE/GPU-SFTP/linux-host-kernel/Image" \
    --initrd /path/to/matching/initrd.img \
    --dtb /path/to/rk3588-rock-5b.dtb \
    --root PARTLABEL=root \
    --version 6.12.0-opencca-pmthor \
    --cmdline 'rootwait isolcpus=1,2,3 maxcpus=2 nohlt cpuidle.off=1 rcupdate.rcu_cpu_st ignore_loglevel initcall_debug' \
    --output "$WORKSPACE/opencca/snapshot/kernel-pmthor-extlinux.img"

./opencca/scripts/firmware/flash-rk3588-via-pi.sh \
    --kernel-image "$WORKSPACE/opencca/snapshot/kernel-pmthor-extlinux.img" \
    --flash-kernel --wait-rk --dry-run
```

脚本名保留 `raw-kernel`，当前输出实际为 ext4/extlinux 镜像，不是旧 raw FIT。将匹配模块部署到 Host rootfs，确认 dry-run 目标、Pi 目录、storage ID 与输入文件后，去掉 `--dry-run` 执行更新。wrapper 先检查在线 RK 分区，再由 Pi 读取 GPT 校验。布局检查失败应查清原因，不要直接禁用检查强写。

默认启动策略在 rootfs 配置 `blacklist panthor`，并显式加载 `pmthor_drv`；不要在 kernel cmdline 永久 blacklist panthor，否则 Host 原生对比不能手动加载它。旧 `deploy-host-kernel-and-test.sh` 的 `/boot/vmlinuz-...` 默认路径不能代替当前 p3/extlinux 的真实启动配置。

### 7.3 空白 SD：准备完整 Host 系统

这是与 Guest 镜像恢复不同的流程。必须具备 OpenCCA 固件、完整 Host OS、匹配 Host Image/模块/initrd/DTB，以及串口恢复手段。仓库没有随 Guest Release 发布完整 Host 整盘快照。

可使用经过来源和哈希确认的已有 Host 镜像；若从源码构建，使用 `opencca/debian-image-recipes/`：

1. 安装 Debos、QEMU user/binfmt、bmap-tools、pigz 及 Debian 打包依赖。x86 控制机需要确认虚拟化/交叉执行能力；不要为解决权限问题全局 `chmod 777 /dev/kvm`。
2. 准备自己的 arm64 Linux `.deb` 到 recipes 的 `prebuilt/linux/`，并将匹配 `idbloader.img`、`u-boot.itb` 放到 `prebuilt/u-boot-rock5b-rk3588/`。可在初始化 Host 配置后使用内核 `bindeb-pkg` 目标打包，并检查实际生成的包名、release 和架构。
3. 在 recipes 目录参考以下入口生成 ospack 与整盘镜像：

```bash
mkdir -p out
debos --artifactdir=out -t architecture:arm64 opencca-ospack-debian.yaml
debos --artifactdir=out -t architecture:arm64 -t platform:rock5b-rk3588 \
    opencca-image-rockchip-rk3588.yaml
```

4. 检查输出 GPT：必须明确区分 p3 kernel 和 p4 root。配方生成分区不等于 p3 已安装本项目 extlinux 启动文件；需要将第 7.2 节构建的匹配 kernel 镜像写入正确分区，或在整盘部署后按检查过的布局单刷 p3。对旧 root-at-0x8000 镜像先研究 `convert-opencca-image-to-raw-kernel-layout.py`，操作本地备份副本，不能覆盖原 root。
5. 在 arm64 环境或正确 binfmt/chroot 下为当前模块生成 initrd，校验 root 参数、DTB 与内核 ABI。使用 `patch-opencca-rootfs-image.sh --help` 检查 root 登录、静态网络、DTB/loader 修补选项。其网络参数来自 `OPENCCA_RK_STATIC_IP/GATEWAY/DNS/ETH_IFACE`。

不要直接运行会下载上游 latest 并删除 prebuilt 的旧 artifacts 下载流程，再称其为固定验证组合。完整构建流程的输出应单独保存 manifest、配置和验证记录。

### 7.4 SD 刷写与首次启动

正常流程固定 `storage ID 2=SD`；`1=eMMC` 禁止使用，`9=SPI` 是独立流程。整盘写入会覆盖 SD 现有数据，只在部署确实需要重装且已保存所需数据时执行。

设置 `OPENCCA_ROOTFS_IMAGE` 指向已检查的完整 Host 镜像；需要镜像登录修补时，交互读取并 export `OPENCCA_RK_ROOT_PASSWORD`，不要写入文档或 Git。先预览：

```bash
export OPENCCA_ROOTFS_IMAGE=/absolute/path/to/verified-host-disk.img
./opencca/scripts/firmware/flash-rk3588-via-pi.sh \
    --sync-rootfs --patch-rootfs-on-pi --flash-rootfs --wait-rk --dry-run
```

核对后去掉 `--dry-run`。固件独立更新入口为 `--flash-sd-firmware --wait-rk`；如完整镜像已经包含匹配固件，先确认版本再决定是否需要。首次启动持续读取 UART，区分 bootloader、TF-A/RMM、Host kernel、root 挂载、网络各阶段。SSH 恢复后重新执行第 4.3 节；不要以刷写命令返回 0 代替 Host 可运行证明。

## 8. 正常测试：入口、原理和通过标准

### 8.1 当前 Realm 入口

先按[架构与基线文档](../performance/00_ARCHITECTURE_AND_BASELINE.md)核对完整冻结组合。当前源码只支持私有业务 BO 路径，Client/Proxy 内部 RPC ABI 为 6；不需要额外 Client 模式开关。wrapper 核验冻结 runner 和 initrd，Proxy 由 `panthor.rmm_service=1` 进入受限服务并完成可信 FW 初始化。

优化每轮先运行完整单 Client 720p；达到 1000 分并通过正确性、内核健康和回收检查后再扩大范围。所有硬件测试通过同一个租约入口，一次只运行一套：

```bash
python3 scripts/maintenance/lab-run.py --run-id <唯一ID> -- \
  python3 scripts/run/run-realm-xshm.py --images <匹配的冻结包> \
  --workload glmark --performance --benchmark-only --suite --profiles glmark-720
```

上述是候选后续验收命令，不代表清理后的 ABI 6 组合已经构建或运行。保留基线包只能作为其自身版本的复验和回退输入。

### 8.2 扩展与判定

| 范围 | 控制机 wrapper 参数 | 通过依据 |
| --- | --- | --- |
| 完整单 Client 720p | 第 8.1 节命令 | 实际 Mali 后端、1280×720、33 场景、validation、分数门槛和健康/清理 |
| 多 Client 图形 | `--workload glmark --performance --benchmark-only --suite --profiles glmark-1080 --clients 4` | 每路完整校验；公共评分窗口至少 90%；支持 1–4 Client，也可单独选 720p |
| 双 Client 功能与计算 | `--workload compute` | 两路私有 DRM/提交探针、真实 GLES binary/timeline eventfd、结果校验和控制 IRQ 检查 |
| 多 Client ML | `--workload glmark --performance --benchmark-only --suite --profiles ml-gemm ml-conv --clients 4` | 逐 profile 同步、CPU reference、真实 GPU 后端、计时与退出/健康 |
| 多 Client ResNet50 | `--workload glmark --performance --benchmark-only --suite --profiles ncnn-resnet50 --clients 4` | 匹配 NCNN 输入、实际 GPU 后端与模型完整执行，无 fence/Mesa 错误 |
| 独立可信事件 | `--workload events` | 三 Realm 的持久 pending/ack、身份拒绝和实际控制通知 IRQ；不启用 GPU |

GPU 路径每 Client 使用 2049 页控制池，业务 BO 由 Client 普通私有内存分配。当前普通负载 Client RAM/CMA 为 476/28 MiB，显式 ResNet50 为 604/28 MiB；Proxy 按 Client 数调整，四路时为 388/52 MiB。启动前另留 256 MiB Host 准入余量。实际以内存计划和日志为准，准入不保证任意负载可运行。

性能模式请求 GPU 600 MHz，目标板已记录实际 594 MHz，每轮仍应核验。默认单路 Proxy CPU1/Client CPU2；多路 Client 共享 CPU2–3，可显式用 `--client-cpu-layout round-robin` 固定 2/3/2/3，条件差异必须列出。图形、ML 分开选择 profile；正式计分默认不启用 RPC/通知诊断。完整参数、打包模板和判据见[Realm 工具说明](../../GPU-SFTP/tests/realm-xshm/README.md)。

独立内存/transport 测试仍由底层冻结 runner 的 `--memory-pages`、`--transport` 和 `--trusted-events` 提供，不设置 `--gpu-flow`。控制机 `--workload events` 默认只选事件；专项 transport 在同一硬件租约内通过经审查的远端启动命令运行，记录参数和输入哈希，不冒充 GPU 工作负载。

每项保留命令、退出码、run-id、日志和输入哈希；未选项目是 NOT_RUN。glmark 为 null-noop / finish 离屏性能，保留基线 validation 26/1/6 的已知例外并拒绝新增异常；分数之和不称 GPU 总吞吐。NCNN 随机输入/权重不证明精度，GPU 错误后的耗时不能算有效性能。控制通道 IRQ 不是 GPU 物理完成 IRQ；控制池清理也不证明整设备可信回收，相关 NOT_VERIFIED 状态必须保留。

### 8.3 原生与直通

按用户要求，性能优化轮次直接引用已记录的 Native 720p 分数，不逐轮运行原生测试。历史参考须注明来源和条件差异，不作为同期严格虚拟化开销；共享候选仍执行完整720p、正确性、健康与资源恢复检查，并保留同条件共享版本对照。本条为流程整理，未改运行代码，无新增性能测量。

`run-host-vs-passthrough-gles-perf.sh --help` 给出 Host/单 VM 对比参数，同样通过 `lab-run.py` 运行；先读脚本，确认 Image 内置 release 与匹配模块。测试会切换驱动，结束后检查 pmthor 与 CPU0–1 恢复；不得在 Realm 运行时解绑 GPU。PFN 生命周期源码和 checker 仍有原生/直通验证用途，单独核验退出码及内核日志。它们的 PASS 不替代共享路径验收。

### 8.4 冻结基线与历史证据

最新冻结组合与单 720p 1170 基线以[架构设计与基线](../performance/00_ARCHITECTURE_AND_BASELINE.md)为准。历史普通 VM 共享的 32 项矩阵、P42、连续/分段共享 BO 实验及旧成绩只保留为证据，不作为当前命令或容量配置来源；新组合的构建、单路门槛及扩展结果按[性能当前结果](../performance/04_CURRENT_RESULTS_AND_MEMORY.md)与[安全设计与源码清单](../security/02_SECURITY_DESIGN_AND_CODE.md)独立登记，不用旧 PASS 补齐。

## 9. 故障注入与实验路径

### 9.1 Proxy SIGKILL

这是恢复能力专项，工作负载预期中断。历史普通 VM 报告中以 Proxy sync_file 导入、Host reset/PFN 为依据的结果，不能直接用于当前 RMM 私有路径。当前候选若开展该测试，须单独制定注入点、RMM 任务/引用观察和恢复判据，不能把正常 runner 失败当作已完成故障隔离验证。

只终止本次已确认 PID/命令行归属的 Proxy，保留 Client/Proxy/Host 与可信侧状态，再有序处理对应 Client。通知丢失或 Proxy 退出不证明 GPU 已停止，不得提前释放 backing；必须核验可信停止/撤权及资源引用。恢复运行环境与证明完整可信回收分别记录，最后的正常负载通过也不补齐缺失的撤权证据。

### 9.2 不能并入正常通过清单的实验

- Realm 最小 Compute 的历史成功只证明该实验执行路径；`HOST_READ_SUCCEEDED` 表明没有证明 Host 读取被硬件 GPT/GPC 拒绝。
- `check-opencca-gpt-design-denial.sh` 为源码/设计检查，不是物理硬件拒绝证据。
- 多 Realm 共享仍有隔离与生命周期前提，不能由普通 Client/Proxy 测试推出机密共享成立。
- PRIME 导入导出未支持；预期 errno 用于能力边界检查，不能写成 PRIME 功能通过。
- ONNX Runtime 程序保留用于 CPU/provider 探索，没有已通过 GPU Provider 基线。
- 原始 Vulkan probe 为诊断工具；正常矩阵中的 NCNN Vulkan 应单独按其 GPU probe 和执行结果判断。

## 10. 故障定位、清理与证据保全

### 10.1 按层排查

| 现象 | 先查什么 | 下一步 |
| --- | --- | --- |
| SSH timeout / 无地址 | 控制机路由、网段、Pi 双网卡、UART | 区分系统未启动与地址变化 |
| socket EPERM | 当前执行环境的网络权限 | 不重刷板子 |
| bootstrap 哈希失败 | 下载是否完整、manifest、本地是否自行编译 | 备份差异后重新获取固定输入 |
| OpenCCA patch 检查失败 | 基线提交、补丁哈希、额外 tracked diff | 保存差异，恢复正确来源 |
| 缺 `/dev/pmthor` | 内核、driver 绑定、模块 ABI、启动策略 | 恢复匹配内核/模块 |
| VM 启动失败 | `/dev/kvm`、VMM/Guest Image、内存、配置 | 读 Host 与 VMM 日志 |
| BO mmap / VM_BIND 错误 | Client 私有 BO、RMM 映射事务/版本、引用与 Proxy 元数据同步 | 对照本次日志区分未提交、已提交和同步失败 |
| fence 超时 | Client 本地依赖、RMM 发布/FINISH、队列错误和结果可见性 | Proxy 回复或提交 status=0 不证明完成 |
| GPU renderer 是 llvmpipe | render node、Mesa 库、设备传递 | 软件回退不计 GPU PASS |
| 内存不回收 / EBUSY | 旧 VM fd、device/VM 持有、PFN reset 日志 | 不提前 free，不关闭保护检查 |
| rsync 不存在 | 板端基础包 | 安装即可；不新增专门测试 |
| 刷内核布局检查拒绝 | GPT kernel/root 起点与标签 | 修正镜像布局，不跳过保护 |

### 10.2 历史遗留故障参考

- **Group submit syncpoint 超时**：早期 `fresh-clone-20261015-quick` 曾出现 `SYNCOBJ_WAIT_AFTER_GROUP_SUBMIT ... Timer expired`，原始记录与后续 `opp3` 驱动修复（DRM unplug 临界区保护，SHA `2091b3f718dc...`）均保存在 [2026-10-18 历史归档](../archive/20261018/README.md) 及 [performance 配置说明](../../configs/performance/README.md)。调试类问题需保留原始失败日志与对比证据，不用旧通过结论掩盖新运行失败。

### 10.3 停止与恢复

1. 先保存当前 run 的目录、summary、Host dmesg、进程及 driver/CPU 状态。
2. 优先让当前脚本正常退出并执行其 cleanup。中断后只清理由该 run 启动且已核实身份的进程。
3. 用 `findmnt`/`losetup -a` 确认本次 rootfs 副本挂载，卸载本次对象；不要全局卸载其他任务。
4. 在没有 VM 占用后按直通脚本的恢复流程恢复 pmthor；遇 EBUSY 先查旧 VM/fd，不强行释放 GPU 仍可能访问的页。
5. 检查 `/dev/pmthor`、driver 链接、CPU 在线状态、无残留本次 VM/broker。日志中如有 GPU fault/reset，记录时间范围。
6. 若下一步被授权做复测，先执行最小相关用例，再执行受影响矩阵；区分“恢复成功”与“原问题已经修复”。

## 11. 交付与发布检查

组件代码先在组件仓库提交并推送，再更新父仓库指针，最后推送主仓库；push 可用 `ssh -T git@github.com` 确认身份，多密钥时设置 `GIT_SSH_COMMAND`。

涉及 GPU 安全、checker、映射或矩阵的改动须同步更新 `docs/performance/00_ARCHITECTURE_AND_BASELINE.md` 与 `docs/security/`；离线安全交付至少保留一次全量 `run-gpu-security-offline.py --verify-runtime` 结果。提交前检查 `git diff --check`、组件指针、文档链接和敏感信息（日志、密码、token、编译缓存不入库）。
