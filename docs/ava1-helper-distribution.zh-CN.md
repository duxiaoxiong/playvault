# 上游 PS5Upload 主机助手：产物核查、许可边界与首次连接指南

本文档用于第一阶段（独立首装与 AVA1 直连状态链路）的可复核记录与用户首次配置引导。

> **适用范围与声明：** 本方案仅面向**已具备兼容自制程序运行环境**的 PS5 主机。**不承诺原厂未改动系统支持**（原厂系统不提供 AVA1 助手服务）。PlayVault 不实现越狱、漏洞复现、权限提升、自动发送 ELF 或通用远程执行；用户须通过主机上本来就有的受支持管理方式手动启动上游助手。没有助手时，PlayVault 的 FTP 模式仍可独立工作。

---

## 1. 上游助手产物与版本核查

以下信息核查自 GitHub 仓库 [`phantomptr/ps5upload`](https://github.com/phantomptr/ps5upload)（核查时间：2026-12-01）：

| 项目 | 基线对照版本（已用于协议对接） | 观测到的最新上游 Release（未实机验收） |
|---|---|---|
| 上游版本 / Tag | `v12.6.21` | `v13.0.16` |
| 对应源码 Commit | [`1bd941f8f284733b7cfbc41a17fefd2c16f74af0`](https://github.com/phantomptr/ps5upload/tree/1bd941f8f284733b7cfbc41a17fefd2c16f74af0) | `tag/v13.0.16`（tag 对象 `23c64dea90162b8b6667996da94b0e2a6ff9ac58`） |
| Tag 对象与签名 | `0e6bbcd20cd259d091f582cda39791757cb3e6c8`（GitHub API：`verified: false, unsigned`） | `23c64dea90162b8b6667996da94b0e2a6ff9ac58`（未签名） |
| 发布时间（UTC） | `2026-11-22T07:06:37Z` | `2026-12-01T04:42:45Z` |
| 官方产物文件名 | `ps5upload-12.6.21.elf`（`12,182,512` 字节） | `ps5upload-13.0.16.elf`（`13,387,960` 字节） |
| GitHub Release API SHA-256 | `a6766a847adcf9b60011b95fa775ec35b58fd32a2fa5c0259019074366de1aae` | `c3c02d7333969781eacd3415d4e404ed37048c32818f54fd4dbef690f752bd60` |
| 官方下载地址 | `https://github.com/phantomptr/ps5upload/releases/download/v12.6.21/ps5upload-12.6.21.elf` | `https://github.com/phantomptr/ps5upload/releases/download/v13.0.16/ps5upload-13.0.16.elf` |
| 同步发布的 `LICENSE` | `35,149` 字节（GPL-3.0），SHA-256 `3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986` | 同左 |
| PlayVault 验证状态 | 隔离环境实机验证过状态 API；空白冷启动与首次配对仍待实机验收 | 尚未实机验收，不作为当前默认推荐版本 |

PlayVault 电脑端/容器侧使用的 AVA1 客户端库固定为 [`ava1 = 1.0.11`](https://crates.io/crates/ava1/1.0.11)（许可：`MIT OR Apache-2.0`，协议版本 `1`，默认 TCP 端口 `9120`）。

---

## 2. GPL-3.0 与第三方许可核查

依据上游 [`1bd941f/LICENSES/README.md`](https://github.com/phantomptr/ps5upload/blob/1bd941f8f284733b7cfbc41a17fefd2c16f74af0/LICENSES/README.md) 与 [`1bd941f/payload/Makefile`](https://github.com/phantomptr/ps5upload/blob/1bd941f8f284733b7cfbc41a17fefd2c16f74af0/payload/Makefile)：

### 2.1 编入主机端产物（`ps5upload.elf`）的许可清单

| 组件 / 路径 | 许可 | 说明 |
|---|---|---|
| `ps5upload` 主体（`LICENSE`） | `GPL-3.0-or-later` | 主项目许可 |
| `payload/src/vpad.c`（ProsperoSunshine `/dev/hid` 移植） | **`GPL-3.0-only`**（Darkatek7） | **关键约束**：组合后的 `ps5upload.elf` 整体须按 GPL-3.0 履行分发义务，不得按仅 GPLv2 或更高版本单独声明 |
| `payload/third_party/sdk-crt`、`third_party/elfldr` | `GPL-3.0-or-later`（John Törnblom） | PS5 payload 启动与运行时支持 |
| `ps5-app-dumper`、`PS5 Dump Forge`、`ampr_emu`、`elf-arsenal` 移植件 | `GPL-3.0-or-later` / `GPL-3.0` | 见上游源文件头 |
| `payload/third_party/libsmb2` | `LGPL-2.1-or-later` | SMB 支持 |
| `payload/third_party/7zip` | `LGPL-2.1-or-later`，部分 `BSD-3-Clause` / `BSD-2-Clause` | 压缩支持 |
| `payload/third_party/libarchive` | `BSD-2-Clause` | 归档支持 |
| `payload/third_party/sqlite3`、`payload/third_party/tiny_aes` | Public domain / Unlicense | 静态编入 `ps5upload.elf` |
| `third_party/ava1`（含 `monocypher`、`blake3`） | `MIT OR Apache-2.0`；`CC0-1.0 OR BSD-2-Clause`；`CC0-1.0 OR Apache-2.0` | AVA1 协议栈 |
| `tailnet/`（`libtailnet`、`liblwip`、`libbearssl`、`tailnet/NOTICE`） | `BSD-3-Clause`（Tailscale、Go `x/crypto`、`x/net`）+ `MIT`（BearSSL、`wireguard-go`）+ FreeBSD `newfs` 部分 `BSD-3-Clause` | 主机端组网组件 |

### 2.2 仅属桌面端/引擎的组件（未编入 `ps5upload.elf`）

`AGPL-3.0`（`engine/crates/ps5upload-core/src/rp_stream/`）、`playactor-ISC`、`UnRAR`（单独的 `ps5upload-unrar` 进程）、`Noto-OFL-1.1` 与 `FidelityFX-FSR-MIT` 均位于上游 `engine/` 或 `client/`。PlayVault 不打包或运行上游桌面端/引擎。

---

## 3. 随 PlayVault 公开发布分发的前置条件与当前缺口

在 PlayVault Release **直接打包再分发** `ps5upload-*.elf` 之前，必须先补齐以下三项缺口；**补齐前仅提供上游官方链接与校验值，不直接内置再分发 ELF**：

1. **产物完整性与来源复核缺口**：上游 Git tag `v12.6.21` 未做 GPG/SSH 签名；本轮仅核对了 GitHub Release API 公布的 SHA-256 摘要，尚未执行本地下载独立哈希复验及基于 `1bd941f` 的可复现源码构建比对。
2. **GPLv3 §6 合规打包缺口**：因 `ps5upload.elf` 包含 `GPL-3.0-or-later` 及 `GPL-3.0-only`（`vpad.c`）代码，再分发二进制时不能仅给上游外链，须同步提供：
   - 对应版本 `1bd941f` 的完整对应源码归档（含 `third_party/ava1` 等全部子模块与构建脚本，或符合 GPLv3 §6(b)/(d) 的托管承诺）；
   - 完整 `LICENSE`（GPL-3.0）、`LICENSES/README.md`、`tailnet/NOTICE` 与所有 BSD/MIT/LGPL 版权及许可声明；
   - 将 `ps5upload.elf` 与 PlayVault 容器镜像作为独立分发产物（aggregate）隔离，不进行链接混合。
3. **空白环境实机冷启动缺口**：尚未在空白 `/data`、无 PS5Upload 桌面端/引擎、FTP 关闭的兼容自制主机上，完成从手动启动助手到首次配对、重连、休眠唤醒及公钥变化的实机端到端验收。

---

## 4. 用户手动启动助手后的首次连接与配对步骤

### 前置准备（由用户在主机端完成）
1. 确认 PS5 运行在兼容自制程序环境，并与运行 PlayVault 的电脑或 NAS 处于同一可互通局域网。
2. 从上游官方 Release 获取对应版本的 `ps5upload-12.6.21.elf` 并核对 SHA-256：
   ```sh
   shasum -a 256 ps5upload-12.6.21.elf
   # 预期：a6766a847adcf9b60011b95fa775ec35b58fd32a2fa5c0259019074366de1aae
   ```
3. 通过主机上**本来就有的受支持管理方式**手动启动助手（默认监听 AVA1 端口 `9120`）。

### 方式 A：通过 PlayVault 网页界面配置与配对（推荐）
1. 打开 PlayVault 网页 → 点击右上角状态胶囊或存储抽屉中的 **「配置连接与测试」**。
2. 填写 **PS5 IP 地址**。
3. 在下方 **「PS5Upload 主机助手（AVA1 · 可选）」** 区域，将 **AVA1 端口** 设为 `9120`（或实际端口），点击 **「检测助手」**：
   - **助手未启动或端口未监听**（`connection_refused`）：请确认已在主机手动启动助手；若不使用助手，可将端口保持 `0`，继续单独使用 FTP。
   - **连接超时**（`timeout`）：主机可能离线、休眠或跨网段不通（超时不代表助手未安装）。
   - **需要配对**（`pairing_required`）：点击 **「开始配对」**，PlayVault 将自动生成独立私钥（保存在 `/data/ava1/playvault-identity`，权限 `0600`），PS5 屏幕会显示 6 位配对码；在网页输入 6 位码并点击 **「确认配对」**（配对码直接通过管道送往当前 AVA1 会话，不进入日志、URL 或数据库）。注意：AVA1 协议对同一 IP+身份的屏幕提示有约 10 秒防刷冷却，若刚点完「检测助手」后立即点「开始配对」未弹出新码，等待 10 秒后重试即可。
   - **配对窗口关闭**（`pairing_closed`）：请先在主机端或已有受信设备中开启「允许配对」，再重新点击「开始配对」。
   - **主机未要求验证码**（`console_did_not_request_code`）：按[上游设备审批说明](https://github.com/phantomptr/ps5upload/blob/1bd941f8f284733b7cfbc41a17fefd2c16f74af0/FAQ.md#q-how-do-i-approve-a-new-device-and-what-happens-when-approval-is-off)，在主机助手的「设置 → 设备」里开启「Ask before a new device can connect」，再从 PlayVault 开始配对。如果首轮仍无验证码，按主机实际提示检查配对窗口。已经通过可信渠道核实主机公钥的用户，也可展开「高级」并填写 64 位十六进制公钥；不要使用尚未核实的网络响应里给出的公钥。
   - **身份不匹配**（`identity_mismatch`）：该 IP 返回的主机公钥与已保存记录不一致，连接已被拒绝。若确属更换主机或重装助手，先点击 **「忘记旧主机公钥」** 二次确认后再重新配对。
   - **协议不兼容**（`protocol_incompatible`）：网页会报告具体不兼容原因；PlayVault 不会自动替换主机上的助手。
4. 若要通过助手同步，在 **「资料同步方式」** 选择 **「AVA1 · PS5 主机助手」**，测试连接后保存。该方式同步用户档案、游戏、游玩时长、奖杯和截图／录像，无需 FTP。也可保留 FTP 同步，仅用助手读取状态。助手状态始终在顶栏状态弹窗单独展示。存档支持范围见 [GTA VI 存档刷新说明](../README.md#gta-vi-automatic-refresh-over-ava1)。

### 方式 B：通过命令行（私有终端）配对
若需在容器终端手动操作（把示例 IP 替换为自己的主机地址）：
```sh
docker compose -f docker-compose.example.yml exec playvault playvault-ava1-probe check 192.0.2.10:9120 /data/ava1
docker compose -f docker-compose.example.yml exec playvault playvault-ava1-probe pair 192.0.2.10:9120 /data/ava1
docker compose -f docker-compose.example.yml exec playvault playvault-ava1-probe status 192.0.2.10:9120 /data/ava1
```
