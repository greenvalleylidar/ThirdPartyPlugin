# WorkBuddy 小土 1.0.0

启动 LiDAR360 并开启 MCP。在 Windows 的 WorkBuddy 专家会话中允许本地命令执行，提供 Python 3.10 或更高版本。启动小土后，入口 Skill 调用 `python skills/lidar360-router/scripts/router.py instances`。命令输出 UTF-8 JSON，列出实例、软件版本、图层、可用状态和实际业务 Skill 路径。多窗口可按文件名或路径选择。

插件根目录的 compatibility.json 定义适配的软件版本和支持的最低版本。软件版本匹配时使用插件内的 Skill；低于最低版本时提示升级软件。其余版本使用该软件安装目录里的 Agent/skills/lidar360。软件比适配版本新时提示检查插件更新，比适配版本旧时提醒更新软件。
