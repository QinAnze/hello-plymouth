# hello-plymouth · 液态玻璃 hello 开机动画

把「透明液态玻璃 hello」做成 Plymouth 开机动画，用开机进度驱动——**启动读到哪，字就画到哪**。

> **兼容性说明**：目前只在 **Ubuntu / Debian** 上测试过可用；Arch、Fedora、openSUSE 等其他发行版**尚未测试**（脚本虽已带多包管理器适配，但可能遇到 Plymouth 版本 / 头文件差异），欢迎提 **Issue** 和 **PR**！

- 透明玻璃字形，叠在你选的任意壁纸上
- 进度跳变时自动平滑补间，不跳帧
- 默认冰蓝玻璃色，也可从壁纸自动取色（装了 `matugen` 优先用它，没装自动用内置取色）
- 自带图形界面：选壁纸 → 预览 → 一键部署
- 随时可一键还原

## 预览

默认壁纸上的合成效果：

| 入场（6%） | 绘制中（62%） | 完成（100%） |
|---|---|---|
| ![intro](docs/preview_intro.png) | ![mid](docs/preview_mid.png) | ![final](docs/preview_final.png) |

透明帧样张：[docs/frame_transparent_mid.png](docs/frame_transparent_mid.png)、[docs/frame_transparent.png](docs/frame_transparent.png)

## 使用

```bash
cd hello-plymouth
./install.sh
```

`install.sh` 会检查依赖（缺的会按系统包管理器尝试补装，目前仅在 Debian/Ubuntu 的 apt 上完整验证过）、编译插件、启动本地部署界面并自动打开浏览器（默认 `http://127.0.0.1:8737/`）。

在界面里：

1. **选背景壁纸**：内置示例，或「选择图片…」上传，或填本机图片路径
2. **选玻璃颜色**：保持默认冰蓝，或「从壁纸取色」（未安装 `matugen` 时会自动回退内置取色算法，界面会注明）
3. **调整文字大小**：拖动滑块调整 hello 占屏幕宽度的比例（30%–80%，默认 55%），预览会实时更新
4. **开机音效（可选）**：勾选「播放苹果开机音效（mac-cut.mp3）」后，部署时会安装开机音效服务——Plymouth 画面期间通过 ALSA 播放约 2.7 秒，播完再进入登录界面
5. **看预览**：画到一半 / 启动完成两张合成图
6. 点 **「部署到 Plymouth」**：先在本地生成动画帧并打包，然后弹出管理员密码框（`pkexec`），自动安装主题与插件、设为默认并重建 initramfs
7. 日志出现 `DONE` 后 **重启**，开机就能看到

> 不点「部署」不会改动系统；关闭终端（或 Ctrl+C）即可退出界面。

## 卸载 / 还原

```bash
./uninstall.sh
```

会恢复部署前的 Plymouth 主题、移除本主题与插件并重建 initramfs。

## 环境要求

- **目前仅测试过 Ubuntu / Debian**（Ubuntu 26.04、KDE Plasma 6、Plymouth 24.004.60 实测可用）
- Arch、Fedora、openSUSE、Void、Alpine 等其他发行版**暂未测试**：脚本已内置多包管理器适配（apt / dnf / yum / pacman / zypper / xbps / apk），但可能遇到依赖名、Plymouth 头文件或启动流程差异，欢迎提 Issue 和 PR
- `install.sh` 会自动检测包管理器并补装缺失依赖；遇到未知包管理器会给出各发行版对应的手动安装命令
- 生成动画帧需要可用的 EGL/GLES（普通 Mesa 或 NVIDIA 驱动即可，软件渲染亦可）
- 可选：`matugen`（不装也能用，取色走内置算法）；`pkexec`（polkit，用于部署时提权，桌面环境通常自带）

## 常见问题

**多久生效？** 重启后。Plymouth 只在开机/关机阶段运行，部署不会影响当前桌面。

**会占多少空间？** 默认 181 帧（稀疏差分压缩），`frames.bin` 约 11–12 MB，`/boot/initrd.img-*` 增大约 12 MB；字号调到更大时帧体积会相应增加。

**双屏 / 分辨率不一样？** 按主屏分辨率生成帧；plymouth 在其它分辨率下会自动缩放并在屏幕居中显示。

**界面上的 `matugen 未安装` 是什么？** 只是说取色不能用 matugen；选「从壁纸取色」会改用内置算法。想用 matugen 的话装好后重新打开本工具再部署即可。

**支持开机时的磁盘密码 / 问答提示吗？** 不支持（本主题没有实现文字/密码框）。如果你的系统需要在 Plymouth 阶段输入口令，请不要部署，或部署后用 `./uninstall.sh` 还原。

**部署后想换壁纸 / 换颜色 / 换字号？** 重新 `./install.sh`，改好选项再点一次「部署到 Plymouth」即可。

**开机音效怎么关？** 在界面里取消勾选后重新部署，或运行 `./uninstall.sh`，都会移除音效服务与相关文件。开机音效需要系统有 `aplay`（alsa-utils）和 systemd；想换音效可替换项目里的 `assets/mac-cut.mp3`（或直接替换 `assets/mac-cut.wav`）后重新部署。

## 目录

```
hello-plymouth/
├── install.sh       # 依赖检查 + 编译 + 打开部署界面
├── uninstall.sh     # 还原 Plymouth 主题
├── docs/            # 预览图
├── gui/             # 部署界面（本地网页）
├── renderer/        # 透明动画帧生成
├── plugin/          # Plymouth 插件
├── deploy/          # 部署脚本
└── assets/          # 烘焙贴图与默认壁纸
```
