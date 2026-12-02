# PlayVault AVA1 验证工具

这个工具直接访问已经运行的 AVA1 主机助手。PlayVault 有自己的客户端身份；首次确认主机公钥后，后续查询会拒绝公钥不同的主机。配对码只在交互终端输入。状态目录请放在仓库之外，并为每台主机使用不同的目录。

## 构建和验证

```sh
cargo build --locked --manifest-path tools/ava1-probe/Cargo.toml
cargo test --locked --manifest-path tools/ava1-probe/Cargo.toml
```

在能直接访问主机助手的机器上运行以下命令。若 PS5 位于独立网段，优先在已经能访问该网段的 PlayVault 部署主机上运行。把示例地址替换为自己的主机地址。

```sh
tools/ava1-probe/target/debug/playvault-ava1-probe check 192.0.2.10:9120 /path/to/private-state
tools/ava1-probe/target/debug/playvault-ava1-probe pair 192.0.2.10:9120 /path/to/private-state
tools/ava1-probe/target/debug/playvault-ava1-probe status 192.0.2.10:9120 /path/to/private-state
tools/ava1-probe/target/debug/playvault-ava1-probe identity /path/to/private-state
tools/ava1-probe/target/debug/playvault-ava1-probe fs-list 192.0.2.10:9120 /path/to/private-state /user/av_contents/photo
tools/ava1-probe/target/debug/playvault-ava1-probe fs-read 192.0.2.10:9120 /path/to/private-state /user/home/00000001/trophy2/nobackup/data/NPWR00000_00/TRPTITLE.DAT
```

- 任意子命令追加 `--json` 会输出机器可读的结构化错误（区分 `unreachable`、`pairing_required`、`identity_mismatch`、`protocol_incompatible` 等状态）。
- `check` 执行连接和身份协商，报告 `pairing_closed`、`pairing_required`、`console_did_not_request_code` 或 `paired`。它不会在本地保存新主机的公钥。主机助手可能显示配对请求，或根据它自己的准入设置登记此设备。
- `pair` 在主机请求验证码时，请在自己的终端输入 PS5 屏幕显示的六位码；网页后端使用 `--stdin-session` 通过标准输入管道在同一活跃会话内完成确认，配对码和私钥均不会出现在命令行参数、日志或错误输出中。已有受信设备时，可从该设备发起「允许配对」。
- 有些主机允许局域网新设备直接加入，或在所有者批准后加入，且不会显示验证码。这时可以执行 `pair <IP:port> <state-directory> --console-key <hex>`，提供从已信任来源取得的主机公钥（64 个十六进制字符）。可使用现有受信客户端已固定的该主机公钥。不要把待确认连接临时报出的公钥当作来源。此方式仍须通过主机准入策略。
- `status` 查询助手版本、实例和游戏活动/焦点。两种游戏观测单独输出；`unknown` 表示该来源没有给出可信答案，`no_reported_title` 只表示活动接口明确返回空标题，不能据此判定游戏已退出。
- `identity` 仅在本地只读检查状态目录，返回自身公钥指纹与已固定主机公钥指纹，不读取或输出私钥内容。
- `fs-list` / `fs-read` 调用上游只读接口（`fs.list` method `33`、`fs.read` method `38`）。录像使用 `fs-read --stream --max-bytes <N>` 分块读取；单次传输上限为 16 GiB。

连接建立前返回的拒绝、超时和断开属于传输错误；只有助手明确返回 AVA1 配对关闭时才会显示 `pairing_closed`。FTP 是另一项服务，它的端口拒绝连接不影响 AVA1 握手。

此工具用于验证摆脱 NAS 端的 Upload HTTP 引擎。主机侧助手仍须已启动。存档导出和主机助手的独立安装另做验证。

协议客户端固定为 [ava1 1.0.11](https://crates.io/crates/ava1/1.0.11)（MIT 或 Apache 2.0），复用握手、加密、配对和 RPC。三项查询按[现网引擎提交公开的 AVA1 接口表](https://github.com/phantomptr/ps5upload/blob/1bd941f8f284733b7cfbc41a17fefd2c16f74af0/protocol/ps5upload-ava1/MGMT_METHODS.md)实现。
