---
name: lidar360-router
description: 连接 Windows 上运行的 LiDAR360，选择窗口，加载配套业务 Skill 并调用 MCP 网关。
---
首次连接请从本 Skill 所在目录运行 python scripts/router.py instances。
没有可用实例时展示具体原因，提示打开软件后再次检测。一个 ready 实例直接使用；多个时展示图层名、文件路径及 PID，请用户选择。
如果你是workbuddy，使用serve命令，不要使用start，否则使用默认的start。
运行 python scripts/router.py start <instance_id>。保存返回的 session_id、mcp_url、cli 和 skill_entry，读取 skill_entry。模块、参考文档和业务脚本均从该文件所在目录解析。
执行任务前使用返回的 cli，以 -url <mcp_url> get_tool_schema <工具名> 获取实时参数。遵循软件 Skill 的预检查、数据写入确认和结果核验要求。
软件 Skill 要求调用 mcp_proxy 时，运行 python scripts/router.py call <session_id> <工具名>，从标准输入传入 UTF-8 JSON 参数对象（无参数用 {}）。包含中文时确保宿主向管道写入 UTF-8。每个调用等待实际结果；复用 start 返回的会话，不为每一步重启网关。
检查退出码、JSON-RPC error、result.isError 和业务 code。结果未知时核对输出，禁止自动重发。连接失败时报告原始错误，不换 CLI 执行业务。
切换窗口或结束任务时运行 python scripts/router.py stop <session_id>，切换后对新窗口重新 start。