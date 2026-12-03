# Tabbit 接管 · 浏览器自动化统一入口（9100 用的就是这里）
> **先接管，再自动化**：本页所有 CDP 操作都连 9333（Tabbit），连不上时按「二、启动」处理。

## 一、为什么是 9333（不是 9222）

- 9222 被 **Trae CN** 占用（实测 `User-Agent: TraeCN/1.107.1`），连它等于连到 Trae。
- Tabbit 主人的常用浏览器，**抖音/豆包登录态都在里面**（cookie 库 `F:\Users\Administrator\AppData\Local\Tabbit\User Data\Default\Network\Cookies`）。
- 主人指令（2026-10-09）：「你这边浏览器不要去搞什么默认的浏览器，直接对接 Tab 浏览器」。

## 二、启动（Tabbit 没带调试端口时）

```powershell
# 1) 全关 Tabbit（必须全关 —— Chromium 单例，第二实例会被并入旧实例，参数丢弃）
Get-Process Tabbit -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 2

# 2) 带调试端口起（9333，避开 Trae 的 9222）
$tabbit = "D:\Users\Administrator\AppData\Local\Tabbit\Application\Tabbit.exe"
Start-Process $tabbit -ArgumentList "--remote-debugging-port=9333"

# 3) 验证
Invoke-RestMethod http://127.0.0.1:9333/json/version
```

⚠️ **重启 Tabbit 会关掉所有已开的标签页**（含拆书看板窗口）；标签页可恢复，正在填的表单可能丢。需要主人点头才动手 —— 已声明「坐吧，别问了」的会话里，涉及关主人正在用的浏览器仍应提示一次。

## 三、接上之后的操作

- CDP 端口统一走 9333：`DOUYIN_CDP_PORT=9333`
- 取收藏夹/收藏视频清单：`F:\pyenvs\douyin\Scripts\python.exe 视频知识库\取收藏链接.py --list-folders`
- 下载视频：`抖音挂机下载.py`（内部默认 `os.environ.setdefault("DOUYIN_CDP_PORT", "9222")` → 需改 9333）
- 登录态：Tabbit 里登录过抖音 → cookie 自动带上，不用扫码

## 四、常见坑

| 坑 | 说明 |
|:--|:--|
| `window.open` 开了但 `/json` 里没有 | 新标签可能在别的窗口；轮询 `/json` 5 次再下结论 |
| `/json/new` 405/500 | 该 Chromium 版本禁了 HTTP new-tab 接口；用 browser-level ws `Target.createTarget`（Trae 的返回 Not supported，Tabbit 正常） |
| playwright connect_over_cdp | 用 `connect_over_cdp("http://127.0.0.1:9333")`；`launch_persistent_context` 会开全新 profile，登录态带不过去 —— 禁用 |
