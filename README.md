# 恋爱日志

一款只属于两个人的情侣纪念桌面软件（Windows）：在可以 360° 旋转的三维地球仪上点亮一起去过的城市，记录回忆、照片与故事；打开软件先看到「今天」概览——在一起第几天、纪念日倒数、每日一问和那年今日。

当前版本 **v1.9.0**，完整功能说明见 [使用说明.md](使用说明.md)。

## 主要功能

- **三维地球仪足迹**：离线全球国家边界 + 中国省 / 地级 / 区县边界，四档视野，点亮城市、愿望城市与足迹航线
- **回忆与相册**：城市回忆卡、故事、回忆碎片、照片（自动压缩、去除 EXIF / GPS）、回收站
- **纪念日与计划**：公历 / 农历纪念日、里程碑倒数、约会计划月历与提醒
- **每日一问与互动**：问答档案馆、问答盲盒、互相出题、情话墙与悄悄话回信、心愿认领
- **年度回顾与回忆书**：年度报告长图、四种模板的足迹海报、可打印的回忆书（HTML / PDF，三种版式）
- **桌面悬浮窗**：置顶显示在一起天数、纪念日倒数与今日一问，三种样式可自定义
- **双人同步**：同步文件夹或 WebDAV 直连，端到端加密（AES-256-GCM），三方自动合并、冲突留痕、云端自动备份
- **手机访问**：同一 Wi-Fi 下手机浏览器访问，支持二维码、添加到主屏幕与离线查看

所有数据默认保存在本机 `%APPDATA%\OurLittleUniverse`，不联网、不上传。

## 下载安装

- **安装包**：到 [Releases](https://github.com/Smile919270/our-little-universe/releases/latest) 下载 `OurLittleUniverse-Setup-v1.9.0.exe`（约 41 MB，也可在仓库 `release/` 目录直接下载），双击按向导安装即可
- **系统要求**：64 位 Windows 10 及以上
- **初始密码**：`0427`（4 位数字锁屏），进入后可在「设置 → 密码锁」修改或关闭
- **卸载**：Windows「设置 → 应用」或开始菜单「卸载恋爱日志」，卸载时可选择是否同时删除个人数据（默认保留）

## 运行

发布版：直接运行 `恋爱日志.exe`（无需安装 Python，Windows 10 及以上 64 位）。

从源码运行：

```bash
cd app
pip install -r requirements.txt
python main.py
```

常用参数：`--data <目录>` 指定数据目录、`--port <端口>`、`--lan` 开启局域网访问、`--selftest` 自检。

## 构建

```bash
cd app
pyinstaller 恋爱日志.spec        # 生成 dist/恋爱日志.exe
```

安装包（需安装 Inno Setup 6）：

```bash
ISCC.exe installer\setup.iss     # 生成 release/OurLittleUniverse-Setup-v1.9.0.exe
```

## 目录结构

| 路径 | 说明 |
| --- | --- |
| `app/main.py` | 程序入口（服务启动、单实例、托盘、悬浮窗、窗口） |
| `app/server.py` | 本地 HTTP 服务与全部接口 |
| `app/store.py` | 数据层（SQLite、示例数据、设置） |
| `app/sync.py` | 双人同步、WebDAV、端到端加密、云端备份 |
| `app/book.py` / `app/poster.py` | 回忆书与海报生成 |
| `app/launcher.py` | 窗口承载（Edge / Chrome 应用窗口、WebView2 回退） |
| `app/widget.py` / `app/notifier.py` | 桌面悬浮窗与系统通知 |
| `app/lunar.py` / `app/e2ee.py` / `app/questions.py` | 农历换算、端到端加密、题库 |
| `app/web/` | 前端页面与离线地图数据（省 / 地级 / 区县 / 世界边界） |
| `installer/` | Inno Setup 安装包脚本与简体中文语言包 |
| `使用说明.md` | 完整使用文档 |

## 第三方依赖

运行时：Pillow、pillow-heif、pycryptodome、pystray、winotify、qrcode、pywebview（WebView2 回退）。详见 `app/requirements.txt`。

构建：PyInstaller；安装包：Inno Setup 6；界面自动化测试（可选）：Playwright。

## 许可证

[MIT License](LICENSE)
