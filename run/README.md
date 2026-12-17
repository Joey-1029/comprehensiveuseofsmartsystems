# 一键启动（Windows + WSL）

包里只有两个批处理入口，供本机双击使用。**内容刻意保持纯 ASCII**：本机 cmd 代码页是 65001（UTF-8），批处理里出现中文路径会被解码错乱，导致启动失败。

## 使用前改两行

打开 `启动图书馆.cmd`，把顶部两个变量改成你自己的：

```cmd
set DIST=Ubuntu-2604
set REPO_WSL=/mnt/c/work/comprehensiveuseofsmartsystems
```

- `DIST`：你的 WSL 发行版名，用 `wsl -l -v` 查。
- `REPO_WSL`：本仓库在 WSL 里看到的位置。放在 C 盘就写 `/mnt/c/...`，D 盘写 `/mnt/d/...`。

## 为什么路径要写 WSL 形式

批处理调的是 `wsl.exe ... bash <repo>/run/serve-library.sh`，bash 只认 Linux 路径。写成 `C:\...` 会找不到文件。

## 启动后

- 浏览器打开 <http://localhost:5000>
- 日志在 `~/library-web.log`
- 停止双击 `停止图书馆.cmd`，或 `wsl -d <DIST> -- pkill -f "web.py serve"`

## 不要做的事

- 不要把数据库、`__pycache__`、模型目录提交进仓库。
- 不要把 `serve-library.sh` 放到 `/mnt/<drive>` 之外还指望数据库也在那儿——SeekDB 只能在 Linux 文件系统上开库，跨盘会直接 `seekdb_open code=-1`。
- 不要把服务丢进 `nohup ... &` 后台就断开会话：WSL 空闲会自动关机，进程和 5000 端口转发一起消失。必须让 `wsl.exe` 进程挂着跑脚本。
