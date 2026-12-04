# virtio-gpu Venus

[组件 SHA](components.json) · [配置](configs/) · [构建回执](receipts/) · [历史 Host 证据](history/)。Guest 在 `8460fb93cdfc5f3d51723fa48cf6db45c165d2e5` 基点上应用 `patches/guest-retained.patch`；保留构建时选择的 Guest `.config`。发布的是留存 Guest 源码差分，不能把它当作整个旧工作区逐文件身份的证明。

`receipts/host-build.json` 的 udmabuf Host 历史临时目录已不在；留存 `.config` 与回执匹配，但冻结 Host gitlink 只表示已知历史基点，不表示接受的 udmabuf Image 的完整源树。`configs/host-virgl-reference.config` 是参考别名，不能代替 udmabuf 配置或证明另一个实测 Image 可重建。`history/host-vmm-native-handoff.patch` 是旧候选溯源线索，不应当作 udmabuf Host 的确定补丁集。

按 Host/Guest 回执恢复 ARM64 内核构建参数。服务端按 `receipts/virgl-server-package.json` 核验并提取 Debian `virgl-server` `1.1.0-2` arm64，按 `receipts/venus-server-runtime.json` 确认实际 Host library 和服务端哈希。QEMU、Guest Mesa、设备节点及渲染库以 `virtio-gpu` 负载绑定和对应 runner 为准；没有凭留存证据锁定所有上游全树版本或完成端到端复验。使用 `python3 scripts/check/resolve-test-artifacts.py --stack virtio-gpu --workload C03 --check-board` 只读校验所选 Venus 组合。不能用普通 virgl 的 Host 路径替代，不能以软件渲染当成有效运行。
