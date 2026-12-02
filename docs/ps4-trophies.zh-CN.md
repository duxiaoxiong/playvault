# PS4 奖杯：实现与使用说明

PlayVault 对 PS4 游戏（`CUSA*` / `NPWR*`）的奖杯支持和 PS5 奖杯共用同一套页面、数据表与同步流程：名称、描述、等级、隐藏标记、DLC 分组、图标、解锁状态、解锁时间都会展示。

代码可直接复用。**奖杯密钥已内置，开箱即用**；唯一需要使用者准备的是主机上的 payload 通道（`elfldr`），因为它是每台主机各自运行的进程。

| 组成部分 | 是否需要使用者准备 | 说明 |
| --- | --- | --- |
| PS4 release trophy key（16 字节） | ❌ 已内置 | 全主机、全 PS4 游戏同一个常量，写在 `backend/ps4_trophy_setup.py` 的 `BUILTIN_TROPHY_KEY_HEX`；设置页或 `PS4_TROPHY_KEY` 可覆盖 |
| 主机 payload 通道（elfldr，默认 TCP 9021） | ✅ | 与 AVA1 助手并存；端口可在「PS4 奖杯」设置里改（存 `settings.ps4_trophy_loader_port`，未设置时用 `ELFLOADER_PORT`，默认 9021） |
| `backend/payloads/ps4-trophy-dump.elf` | ❌ 仓库已带 | 与固件无关；改代码后用 `tools/ps4-trophy-dump/build.sh` 重建 |

## 密钥为什么能内置

PS4 的奖杯定义 `TROPHY.TRP` 里，图标是明文 PNG，奖杯文字是 `*.ESFM`（加密 XML）。解密方式是每个游戏独立的密钥：

```
title_key = AES-128-ECB(ReleaseTrophyKey, NP_COMM_ID 零填充到 16 字节)
明文      = AES-128-CBC-decrypt(title_key, iv, ciphertext)
```

`ReleaseTrophyKey` 是索尼给所有 PS4 固件的同一常量（与 shadPS4 `keys.json` 里的 `TrophySet.ReleaseTrophyKey` 相同），只用于解开奖杯包文本，跟主机、账号无关，所以直接内置。它不在固件模块里（实测过 `libSceNpTrophy*.sprx` 等）。

## 为什么还需要 payload

解锁状态和解锁时间在 `/user/home/<uid>/trophy/data/<NPWR>/trophy.img` 里，是被主机硬件密钥封住的 PFS 镜像（配套 96 字节 `sealedkey`）。FTP / AVA1 只能拿到密文，`sceFsMountSaveData` 也不适用于它。PlayVault 的做法是往主机送一个只读小 payload：

1. 通过 `/dev/pfsmgr`（ioctl `0xc0845302`）解封 `sealedkey`，期间临时切换到存档工具 authid，结束前恢复原值；
2. 把 `trophy.img` 复制到 `/data/playvault_trophy/`，用 `sceFsMountTrophyData` 挂载，取出明文 `TRPTITLE.DAT`，卸载并删除副本；
3. 最后原子写入 `manifest.json`（每个 title 带源镜像 mtime/size，用于下次跳过重复挂载）。

`/user/home` 全程只读；同一份镜像没有变化时，后续同步只做一次 `stat`，不会重复挂载。

## 使用步骤

1. 主机上运行 elfldr（默认 9021）。
2. 打开 PlayVault →「奖杯」。若已有 PS4 游戏但还没有 PS4 组，会看到「PS4 奖杯还没有同步」卡片；点「填写密钥 / 查看状态」。
3. 弹窗里能看到两条状态：`密钥可用 · 内置`、`主机载荷通道可连接 · 端口 9021`。点「重新检测」刷新，或直接保存触发验证。
4. 验证会拿你主机上的 `TROPHY.TRP` 试解密：
   - 通过 → 自动触发一次同步，回到奖杯页就能看到 PS4 组；
   - 「主机上还没有 PS4 奖杯包」→ 先在 PS5 上启动一次该 PS4 游戏并打开奖杯页；
   - 「载荷通道不可达」→ 确认主机的 elfldr 在跑、端口一致。

同一个入口也在「存储与连接」（存储抽屉里新增的「PS4 奖杯」行）和「连接 PS5」弹窗里。

## 能力矩阵

| 部署方式 | 奖杯名称/描述/图标 | 解锁状态/时间 |
| --- | --- | --- |
| AVA1 助手 + elfldr 9021 | ✅ 开箱可用 | ✅ |
| AVA1 助手，没有 elfldr | ✅ | ❌ 同步给出告警，不写假数据 |
| 仅 FTP | ✅（FTP 服务需能看到 `/user/trophy/conf`） | ❌ |
| 覆盖了错误密钥 | ❌ 该组跳过并提示，不会用「Trophy 01」之类的占位名 | ❌ |

## 覆盖密钥（可选）

一般不需要。若确实要换：

- 网页「PS4 奖杯」→ 高级设置里填 32 位十六进制 → 保存并验证；填 32 个 0 或点「恢复内置」可回到内置密钥。
- 或用环境变量：

```yaml
environment:
  PS4_TROPHY_KEY: "00112233445566778899aabbccddeeff"   # 可选覆盖，网页里填过则以网页为准
  ELFLOADER_PORT: "9021"                                # 可选，网页里改过则以网页为准
```

优先级：网页保存的密钥 > 环境变量 > 内置常量。密钥只存在 `playvault.db` 的 `settings` 表里，API 永不回显，只报告「是否可用 / 来源（内置、本机覆盖、环境变量覆盖）」。

## 常见问题

| 现象 | 原因与处理 |
| --- | --- |
| 有 PS4 游戏但没有 PS4 组 | 主机上没有该游戏的 `TROPHY.TRP`（启动一次游戏即可生成），或上次同步时主机离线 |
| 有组但奖杯名是 NPWR 编号 | 覆盖密钥不正确；点「恢复内置」后重新同步 |
| 有名称但没有解锁标记 | payload 通道不可达：确认主机上 elfldr 在跑、端口一致、`/data` 可写 |
| 同步告警「PS4 payload loader port 9021 is not reachable」 | 同上；已有数据会保留，不会被清空 |
| 换了密钥后仍显示旧文字 | 保存时会自动清掉每个组缓存的 TRP 签名，下一次同步重新解密；也可手动触发同步 |

## 开发者备忘

- 解析器：[`backend/parsers/trp.py`](../backend/parsers/trp.py)（TRP 容器 + ESFM）、[`backend/parsers/esfm.py`](../backend/parsers/esfm.py)（密钥派生与解密）、[`backend/parsers/ps4_trophy.py`](../backend/parsers/ps4_trophy.py)（v1 `TRPTITLE.DAT` 状态表）。
- 主机侧：[`tools/ps4-trophy-dump/`](../tools/ps4-trophy-dump/README.md)，产物 `backend/payloads/ps4-trophy-dump.elf`，用 `./build.sh` 重建（Docker + ps5-payload-sdk）。
- 同步：[`backend/sync.py`](../backend/sync.py) 的 `_sync_ps4_trophies`；解锁状态缓存目录 `data/ps4_trophies/`，按镜像 `mtime+size` 做键。
- 设置与验证：[`backend/ps4_trophy_setup.py`](../backend/ps4_trophy_setup.py)；接口 `GET /api/trophies/ps4/setup`、`PUT|DELETE /api/trophies/ps4/key`、`POST /api/trophies/ps4/verify`（写操作遵循全局 `ADMIN_PIN`）。
- PS4 存档不做索引/解析：目前只有《GTA VI》有存档解析与刷新（`backend/save_sync.py`、`backend/save_import.py`），其他游戏的存档不在本项目范围内。
