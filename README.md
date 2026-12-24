# gemini-proxy-bridge

给 Windows 版 Gemini 桌面客户端用的本地代理桥接工具。不开全局 TUN 模式，只把 Gemini 底层认证模块直连失败的几个域名转发给现有的本地代理（Clash Verge / v2rayN / sing-box 等）。

## 背景

Windows 版 Gemini 桌面端（Electron + 原生 `gemini_native.node`）在登录和每 ~50 分钟自动刷新 Token / Cookie 时，底层会通过 `libcurl` 请求 `www.googleapis.com` 和 `accounts.google.com`。

当服务端下发的 `enableProxyResolver` 开关未开启时，底层 `curl_api` 会显式设置 `CURLOPT_NOPROXY = "*"`，既不读 Windows 系统代理，也忽略 `HTTP_PROXY` / `HTTPS_PROXY` 环境变量，导致浏览器授权完回调后，客户端卡 6 秒超时（`curl code 28`）退回登录页。

开全局 TUN 模式虽然能解决，但容易影响电脑上的其他软件（游戏、内网工具、其它虚拟网卡等）。这个小工具只接管这几个域名，不碰系统网卡，也不解密 HTTPS 流量：

1. 通过 `hosts` 将 4 个目标域名指向独立回环地址 `127.0.24.1`。
2. 本工具在 `127.0.24.1:443` 监听，解析 TLS 握手的 SNI 域名，核对白名单后原样通过 `HTTP CONNECT` 或 `SOCKS5` 透传给上游代理。
3. 上游代理默认直接读取当前 Windows 系统代理（端口变更会自动跟随），不需要手动同步端口。

## 环境要求

- Windows 10 / 11
- Python 3.10+（无任何第三方依赖，全部使用标准库）
- 已运行的本地代理客户端（开启系统代理，或手动在 `config.json` 中指定兜底代理）

## 使用

1. 双击 `start.vbs`（无黑框，图标出现在系统托盘），或者在终端直接运行：

   ```powershell
   python bridge.py
   ```

2. 右键托盘图标，点 **写入 hosts 规则（管理员）**，在弹出的 UAC 窗口点确认。
3. 关掉 Clash / 代理软件的 TUN 模式，只保留普通系统代理即可。
4. 如需随系统启动，在托盘菜单勾选 **开机自启**；如需验证链路，点 **检测代理连通性**。

停止使用时，先右键托盘点 **清理 hosts 规则（管理员）**，再点 **退出**。只清除带 `# >>> GeminiProxyBridge >>>` 标记的区块，不会影响原有 `hosts` 内容。

## 配置

编辑根目录下的 `config.json`（改完后可在托盘菜单点 **重载 config.json**）：

```json
{
  "listen_host": "127.0.24.1",
  "listen_port": 443,
  "follow_system_proxy": true,
  "fallback_proxy": "http://127.0.0.1:7897",
  "domains": [
    "www.googleapis.com",
    "accounts.google.com",
    "robinfrontend-pa.googleapis.com",
    "oauth2.googleapis.com"
  ]
}
```

- `follow_system_proxy`：为 `true` 时每次建连实时读取 Windows 系统代理；系统代理未开启时回退到 `fallback_proxy`。
- `fallback_proxy`：支持 `http://host:port`、`host:port` 以及 `socks5://host:port`。
- `domains`：允许转发的 SNI 白名单，不在列表里的连接会直接断开。

## 命令行

```powershell
python bridge.py --headless         # 无托盘模式在前台运行
python bridge.py --check            # 检查 hosts 状态并测试桥接 TLS 握手
python bridge.py --hosts status     # 查看 hosts 是否已写入
python bridge.py --hosts install    # 写入 hosts（需管理员终端）
python bridge.py --hosts uninstall  # 清理 hosts（需管理员终端）
```

## 打包为单文件 EXE（可选）

如果想在没装 Python 的机器上直接运行，可以用 PyInstaller 打包：

```powershell
pip install pyinstaller
.\scripts\build_exe.ps1
```

产物在 `dist\GeminiProxyBridge.exe`，连同 `dist\config.json` 放在同一目录即可使用。

## 常见问题

**为什么监听 `127.0.24.1` 而不是 `127.0.0.1`？**
Windows 默认支持整个 `127.0.0.0/8` 回环段，用独立地址可以避免和本机 `127.0.0.1:443` 上的开发服务（Nginx / IIS / Docker 等）冲突。

**改了 `hosts` 会影响 Chrome 或其他走系统代理的软件吗？**
不会。走系统代理的浏览器是直接把域名发给代理软件解析的，不会走本机 `hosts`；如果本机有其他不走代理的 CLI 工具访问这几个域名，只要桥接在运行也能顺带连通。

**如果代理软件关了，或者这个工具退出了会怎样？**
如果不再运行桥接工具，记得点一次 **清理 hosts 规则**；否则本机直连这几个域名会立刻被拒绝（不过本身不开代理也连不上 Google，不影响浏览器走系统代理）。

## 测试

```powershell
python -m unittest discover -s tests -v
```

## License

MIT
