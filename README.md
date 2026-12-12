# 山猫 S10 SDK 编译优化复现

对应云深处开源悬赏第 2 题，申请在同一台 S10 上复测。公开讨论及联系方式沿用原申请帖。  
[官方题目](https://developer.deeprobotics.cn/community/t/2-10-000-s10-sdk/337) · [协测申请帖](https://developer.deeprobotics.cn/community/t/2-s10-sdk/382)

## 四轮同机对照

Linux ARM64、ROS 2 Humble、GCC 11.4.0、CMake 3.22.1、Ninja 1.10.1、4 个并行工作位。各方案均使用 Release `-O3`，关闭编译缓存，轮换执行顺序。全量计时包含 `colcon` 配置、编译和安装，从干净目录开始。增量保留构建目录，将前三项 `kp` 从 80 改为 81，前三项 `kd` 从 2.0 改为 2.1，然后运行相同的 Ninja SDK 目标。

| 四轮中位数 | 干净全量 | 原版比例 | 同命令增量 | 原版比例 |
| --- | ---: | ---: | ---: | ---: |
| 上游原版 | 19.967 s | 100% | 13.049 s | 100% |
| 本仓库机载配置 | 2.173 s | **10.88%** | 0.00570 s | **0.044%** |
| 之之提交，统一 `-O3` 复测 | 3.277 s | 16.41% | 0.04617 s | 0.354% |
| qbr 提交 | 2.847 s | 14.26% | 0.01454 s | 0.111% |

单独用安装目标把新增益库装入 SDK 的中位耗时为 0.01055 s，占原版同命令增量的 0.081%。独立验收轮使用两边相同的完整 `colcon build` 流程，改参增量从 12.986 s 降为 0.161 s，占原版的 1.24%。以上为容器实测，S10 机载构建、运行与协测结果待官方确认。  
[逐轮原始结果](results.json) · [原始日志](build-evidence.tar.gz)

## 改动与验证

- 机载配置显式启用 `DRDDS_S10_C_PROFILE` 和 `DRDDS_S10_RUNTIME_TOPICS_ONLY`。生成 SDK 实际使用的 5 个话题对应消息及其传递依赖，总共 13 个消息。66 个生成 C 文件与原版逐字节一致，已核对 C 类型支持导出、接口改动传播和缺失生成文件恢复。
- 批处理复用已生成且仍有效的 ROSIDL 输出，必要时运行原生成命令。SDK 按并行数分配编译单元。
- ARM64 机载构建将增益数据编进独立共享库。只改 `run_policy/s10_policy_gains.s` 后，`update_s10_policy_gains` 编译并原子替换安装目录中的库。离线调用生产策略代码与仓库自带 ONNX 模型，验证 16 轴增益、恢复默认值和无改动重建。
- 需要全套 C、C++ 和 Python 接口时，使用默认完整配置。需要保留所有 20 个消息和 1 个服务的 C 绑定时，只启用 `DRDDS_S10_C_PROFILE`。

## 复现

在 ARM64 Linux 或提供 ARM64 Linux 虚拟机的 Docker 主机运行。脚本固定 SDK 提交、ROS 镜像和 Ninja/ccache 软件包校验值。准备阶段下载公开源码和工具包，编译与计时阶段使用无网容器。

```bash
bash reproduce.sh benchmark
bash reproduce.sh verify
```

测试输出位置由脚本打印。准备报错时，核对 GitHub 和 Ubuntu 软件源能否访问。

## 源码版本

- [上游原版 aebe93a](https://github.com/DeepRoboticsLab/sdk_deploy/commit/aebe93a7db39ecfec01af40ba269b8456b733d94)
- [Qinxing Du 的公开 PR #19](https://github.com/DeepRoboticsLab/sdk_deploy/pull/19)，本仓库基于固定提交 `b566bc2b86de89cd932e765e49beff3617256005`。轻量 SDK、初版 ROSIDL 批处理、CMake 编译分组和增益隔离源于该版本。
- [此前公开的 C 绑定配方](https://github.com/qinfendebingshuo/s10-sdk-bounty-repro/tree/4db3ec508548b5b4f67756533460f6f4f3f079dc) 与 [本轮新增补丁](s10-c-build-and-gains.patch)
- [之之 PR #23](https://github.com/DeepRoboticsLab/sdk_deploy/pull/23) 和 [公开申请帖](https://developer.deeprobotics.cn/community/t/2-s10-sdk-15-43-kp-kd-0-159/386)。复测基于 `b5b96e52d775f0976a956118e27127723b05c027`，用 [两行对照补丁](zhizhi-o3-control.patch) 将 SDK 快编模式的 `-O0` 调整为统一的 `-O3`。保留其公开的机载接口范围。
- [qbr PR #20](https://github.com/DeepRoboticsLab/sdk_deploy/pull/20) 和 [公开申请帖](https://developer.deeprobotics.cn/community/t/2-s10-sdk-kp-kd/371)。复测固定在 `39e4e5f310e8f09e0ec5949734cdfc7f115688f6`，使用其公开提交。

上游许可见 [LICENSE](LICENSE)。

