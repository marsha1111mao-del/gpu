# GPU 测试框架

先读[环境手册](../docs/start/AGENT_ENVIRONMENT_AND_TEST_RUNBOOK.md)和[产物管理规范](../docs/start/DEVELOPMENT_AND_ARTIFACT_HYGIENE.md)。以[制品登记](../baselines/artifact-registry.json)选择栈和负载，不能按目录名推断当前运行包。五套设计的受控源码入口见[设计索引](../baselines/designs/README.md)。

| 目录 | 职责 |
| --- | --- |
| `run/` | 启动负载、板端 runner 与多 Client 编排。System Realm 旧 runner 仍被扩展流程调用。 |
| `check/` | 制品及板端只读检查、配置与证据校验；入口为 `resolve-test-artifacts.py`。 |
| `build/` | 内核、用户态以及运行载荷的构建或准备，不等于测试或部署。 |
| `deploy/` | 受控同步、内核部署入口；历史兼容部署脚本也在 `run/`。 |
| `analysis/` | 离线解析、统计和对比，例如 `summarize-fair-glmark.py`；不启动负载。 |
| `maintenance/` | `lab-resources.py` 资源预检、`lab-run.py` 独占执行、退出回执和已确认资源回收。 |
| `setup/` | 控制机或开发环境初始化。 |
| `lib/` | 共享布局和辅助函数。 |
| `artifacts/` | 获取、校验或恢复已登记的制品。 |
| `net/` | 实验室主机发现。 |
| `archive/` | 按日期保存已退役分析入口；只用于读取历史证据。 |

开始硬件试次前依次运行 registry 只读预检、资源检查、独占 runner。源码发布副本不替换登记的运行输入，也不授权启动硬件试次。历史动态 Native glmark 分析见 [2026-10-22 归档](archive/20261022/summarize-dynamic-native-glmark.py)。
