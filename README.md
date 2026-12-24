# hello-plymouth · 透明液态玻璃 hello 开机动画（Plymouth）

把 KDE 版「液态玻璃 hello」移植到 Plymouth：**透明背景的字形动画按启动进度播放**——传统开机是读条，这里是「读条读到哪，字就画到哪」，并带有平滑进度插值，不会因为 Plymouth 进度跳变而跳帧。

```
┌─────────────────────────────────────────────────────────────────────────┐
│  boot progress (跳变)            平滑 (tau=0.22s)          60fps 计时器    │
│  0 → 0.28 → 0.68 → 0.90 → 1.0  ──►  displayed 连续追 target ──► frame 序号 │
│                                                               │          │
│   wallpaper.png (cairo 缩放) + frames.bin (zlib 预乘 ARGB) ◄──┘ 逐像素叠加  │
└─────────────────────────────────────────────────────────────────────────┘
```

## 预览

在默认壁纸上的合成效果（960×600 模拟屏，透明帧由本仓库的离线渲染器生成）：

| 入场（6% 进度） | 绘制中（62%） | 完成（100%） |
|---|---|---|
| ![intro](docs/preview_intro.png) | ![mid](docs/preview_mid.png) | ![final](docs/preview_final.png) |

不带背景的透明帧样张（RGBA）：[docs/frame_transparent_mid.png](docs/frame_transparent_mid.png)、[docs/frame_transparent.png](docs/frame_transparent.png)

## 快速开始

```bash
cd hello-plymouth
./install.sh              # 依赖检查 → 编译 Plymouth 插件 → 打开本地 GUI
```

GUI（浏览器本地页面 `http://127.0.0.1:8737/`）里：
1. 选背景壁纸：内置示例 / 上传图片 / 填本机路径
2. 选玻璃颜色：保持默认冰蓝，或「从壁纸取色」（装了 `matugen` 就用它，否则自动回退到内置取色算法）
3. 查看「画到一半 / 完成」两张合成预览
4. 点「部署到 Plymouth」：先在 GPU 上离屏烘焙 121 帧透明动画 → 打包 `frames.bin` → 壁纸转 PNG → 通过 `pkexec` 请求管理员权限安装主题、插件、设置默认主题并重建 initramfs

重启即可在开机时看到；随时还原：

```bash
./uninstall.sh            # 恢复部署前的 Plymouth 主题并重建 initramfs
```

> `install.sh` 只做依赖检查/编译/开 GUI，不直接改系统；系统写入全部发生在 GUI 点「部署」后（pkexec 提权）。

## 目录结构

```
hello-plymouth/
├── install.sh               依赖检查 + 编译插件 + 渲染冒烟测试 + 启动 GUI
├── uninstall.sh             恢复原 Plymouth 主题（pkexec）
├── assets/                  烘焙贴图 hello_map.png、hello_meta.json、tips.js、默认壁纸
├── renderer/                离线帧烘焙（Python3 + numpy + PIL + ctypes EGL/GLES，无第三方 GL 包）
│   ├── curve.py             启动进度 q∈[0,1] → 动画状态（缩放 / 书写进度 / 笔尖 / 扫光）
│   ├── palette.py           默认冰蓝 / matugen / 内置取色 三套调色板
│   ├── shader/              hello_transparent.vert/.frag（GLES 3.0，输出预乘 RGBA）
│   ├── egl_gl.py            ctypes 封装 EGL surfaceless/pbuffer + GLES3
│   ├── container.py         frames.bin 容器格式（打包/读取）
│   └── render_frames.py     preview（合成预览）/ bake（烘焙帧+容器）
├── plugin/                  Plymouth 自定义插件（C，纯软件渲染，运行时不依赖 GPU）
│   ├── hello-plymouth.c     wallpaper + 帧叠加 + 进度平滑 + become_idle 等待
│   ├── Makefile
│   └── test_harness.c       离线模拟器：伪造跳变进度、测耗时、输出截图（make 后手动编译运行）
├── deploy/
│   ├── build_theme.py       用户侧 staging：取色 + 壁纸转 PNG + 烘焙帧 + 写 .plymouth
│   ├── install_root.sh      管理员：安装主题/插件、设置默认主题、update-initramfs
│   └── uninstall_root.sh    管理员：还原
├── gui/
│   ├── server.py            Python 标准库 HTTP 服务（无 Flask/Electron 依赖）
│   └── static/              index.html / style.css / app.js
└── build/                   生成物（预览图、staging、编译出的 .so 等）
```

## 动画曲线（进度驱动版）

q 为启动进度（0→1，也是帧索引的归一化位置，共 121 帧）：

| q 区间 | 阶段 | 说明 |
|---|---|---|
| `0.00 – 0.10` | 入场放大 | 仅一颗玻璃珠：缩放 `0.12×` 用 easeOutBack 弹性放大到 `1.0×`（过冲约 2.3%），珠子渐显 |
| `0.10 – 0.93` | 非线性绘制 | 本地手写时间 `t=(q-0.10)/0.83×2.90s`，沿用 KDE 版的 9 段关键帧节奏：快写 h 竖 → 停顿 0.08s → 滑入拱 → e 圈放慢 → 两个 l 快甩 → o 尾慢收；笔尖玻璃珠跟随 |
| `0.93 – 1.00` | 收尾 | 字形完成；缩放轻微脉冲 `1→1.022→1`，一道光扫过玻璃 |

与 KDE 版的区别：没有 hold 循环与缩小退场（Plymouth 在启动结束时退出）；末尾 `become_idle` 时插件会强制把 `target=1` 并在 ≤0.9s 内播完最后一帧才放行启动流程。

## 进度平滑算法（插件内）

- `on_boot_progress(fraction)` 只更新单调目标 `target = max(target, fraction)`
- 每 `TickMs`（默认 16ms）按 `displayed += (target - displayed) * (1 - exp(-dt/tau))` 逼近，`tau=0.22s`；`become_idle` 时切到 `settle_tau=0.075s` 收尾
- 帧号 = `round(displayed * (count-1))`，帧不变则不重绘；永远不回退
- 实测（test_harness，1920/2560 屏）：解帧 5–7ms、整屏合成 8–9ms，空闲不重绘，2560×1600 下可稳定 ~50fps 过渡

## 透明帧容器 `frames.bin`

- 头部：`HLGP0001` + 宽/高/帧数/设计屏幕宽高/flags，随后每帧压缩长度表 + zlib 流
- 每帧解压后：`frame_w × frame_h` 个 uint32，ARGB8888 小端，**预乘 alpha**，行优先
- 当前默认：设计屏幕 2560×1600 → 叠加层 1528×585，121 帧，约 **24.5 MB**（原始 433 MB）
- 插件按屏幕实际尺寸横向缩放（双线性缓存）并垂直锚定在 `H × 0.492`，与 KDE 版布局一致

### 开发/调参命令

> 生成物默认写到 `build/`（已加入 `.gitignore`）；仓库里 `docs/` 下的预览图是默认配置的示例输出。

```bash
# 合成预览（默认壁纸、默认冰蓝；可加 --extract-color / --tint '#7fb2ff' / --wallpaper 路径）
python3 renderer/render_frames.py preview --outdir build/preview

# 只烘焙容器
python3 renderer/render_frames.py bake --out build/frames.bin --screen 2560x1600 --frames 121 \
    --wallpaper assets/wallpaper_default.jpg [--extract-color]

# 插件离线验证（模拟 0.28/0.68/0.90 跳变 + become_idle，输出截图与耗时）
make -C plugin
gcc -O2 plugin/test_harness.c -o build/test_harness \
    $(pkg-config --cflags --libs ply-splash-core cairo) -lz -lm
./build/test_harness build/testtheme/hello-plymouth.plymouth build/harness

# 仅测试部署链路（不写真实系统）
HELLO_PLYMOUTH_ROOT=/tmp/fakeroot python3 gui/server.py --no-browser
```

## 依赖

- 编译插件：`gcc`、`make`、`pkg-config`、`libplymouth-dev`（`ply-splash-core`）、`libcairo2-dev`、`zlib1g-dev`
- 烘焙帧：`python3` + `python3-numpy` + `python3-pil` + 系统 EGL/GLES 运行库（Mesa 或 NVIDIA 驱动；只想用软件也可，llvmpipe 亦可跑）
- 运行时（initramfs）：Plymouth 自带的 `libply-splash-core`、`libcairo`、`libz`，全部在 Ubuntu 默认 initramfs 内，无需 GPU 驱动
- 可选：`matugen`（不装则「从壁纸取色」自动回退到内置算法并在界面注明）

Ubuntu/Debian 一行安装编译依赖（`install.sh` 会自动检测并调用 apt）：

```bash
sudo apt-get install build-essential pkg-config libplymouth-dev libcairo2-dev zlib1g-dev \
    python3-numpy python3-pil libegl1 libgles2
```

## 部署做了什么

1. `renderer` 在 GPU 上按所选颜色/壁纸渲染 121 帧（~1s 渲染 + ~4s zlib 压缩），壁纸 cover-crop 后存为 `wallpaper.png`（≤2560 宽）
2. `deploy/install_root.sh`（pkexec/sudo/root）：
   - 复制主题到 `/usr/share/plymouth/themes/hello-plymouth/`
   - 复制插件到 `/usr/lib/<multiarch>/plymouth/hello-plymouth.so`
   - 记录原默认主题到 `/var/lib/hello-plymouth/previous-theme`
   - `plymouth-set-default-theme -R hello-plymouth`（Ubuntu 的 initramfs hook 会自动把 `ModuleName` 对应插件与整个主题目录塞进 initramfs）
3. `./uninstall.sh` 还原原主题并清理

## 已知限制 / 注意

- **initramfs 体积**：默认配置 `frames.bin` 约 24.5 MB，`/boot/initrd.img-*` 会增大约 25 MB；想更小可改 `build_theme.py` 的 `--frames`（如 81 帧）或 `render_frames.overlay_size` 的字号比例
- **密码/问题提示**：本插件是极简图形插件，`display_password/display_question` 为空实现；若使用 Plymouth 阶段的全盘加密口令提示或需要图形对话框的场景，请勿部署（或用 `uninstall.sh` 还原）
- **无法热切换**：Plymouth 只在开机/关机时运行，部署后需重启才能看到；当前桌面会话不受影响
- 仅在 Ubuntu 26.04 / Plymouth 24.004.60 环境验证；其他发行版需要 `libplymouth-dev` 头文件位置与 `plymouth-set-default-theme` 行为兼容（脚本已尽量做通用回退）
- `matugen` 走 `matugen image <壁纸> -m dark --json` 解析主色；失败/缺失时自动回退内置取色，并在预览与日志注明 `builtin`
- 测试脚本不会替换当前系统的 Plymouth 主题；只有 GUI 里点「部署到 Plymouth」才会真正写入并重建 initramfs
