---
name: lidar360-dev
description: LiDAR360 二次开发任务路由：工具插件生成、metadata.json、脚本封装为插件、抚育/间伐 Hook 脚本、作业记录导出。
---

## 第一步：连接软件，定位 LiDAR360 skill 本体

按 lidar360-router 的 SKILL.md 连接 LiDAR360：先 instances 检测实例，再对选定实例执行 start（WorkBuddy 下用 serve）。
从返回结果保存并在整轮对话中复用：session_id、mcp_url、cli、skill_entry。
skill_entry 是软件安装目录里 LiDAR360 skill 的主文件，它所在的目录记为 {SKILL_DIR}；后续所有路径都以 {SKILL_DIR} 为基准，不要写死安装路径。
为便于书写，另记 {MCP_URL} = mcp_url、{CLI} = cli、{SESSION_ID} = session_id。
实例非 ready 时展示具体原因并停下，不要猜路径，不要自行拼接安装目录。

## 路由：只走二次开发

工具插件生成、脚本封装为插件、metadata.json → {SKILL_DIR}/recipes/tool_plugin_generator.md
抚育/间伐 Hook 脚本、作业记录导出 → {SKILL_DIR}/recipes/forest_tending_script.md

## 需要读取的二次开发文件

{SKILL_DIR}/recipes/tool_plugin_generator.md
{SKILL_DIR}/references/recipes/tool_plugin_generator/json_schema_spec.md
{SKILL_DIR}/references/recipes/tool_plugin_generator/examples.md
{SKILL_DIR}/references/recipes/tool_plugin_generator/tool_template.py
{SKILL_DIR}/references/recipes/tool_plugin_generator/validate_metadata.py
{SKILL_DIR}/recipes/forest_tending_script.md
{SKILL_DIR}/references/recipes/forest_tending_script/（按 recipe 指引读取）
{SKILL_DIR}/references/profiles/error_message_handle.md（execute 返回状态码）
{SKILL_DIR}/references/profiles/tool_call_conventions.md（手写批量调用脚本时的约定）

## 定位

安装根目录为 {SKILL_DIR} 向上三级；pylidar360 存根在 <安装根>/python310/Lib/site-packages/pylidar360/**/*.pyi。API 与参数名一律以 .pyi 实际导出为准，禁止凭记忆编写。
custom tools 目录用 platform-lidar360_software_information 获取，不要拼路径；写入前先列出目录做命名查重。
本地试跑需将 LIDAR360_HOME 设为含 python310 的父目录。

## 执行

按 recipe 收集需求 → 读规范与示例 → 生成 metadata.json 与 {plugin_name}.py → 运行 {SKILL_DIR}/references/recipes/tool_plugin_generator/validate_metadata.py，不过就按报错改到过 → 展示完整内容等用户确认 → 写入 custom tools 目录 → 调用 platform-reload_user_addons → 调用 platform-list_toolbox_tools（category: user_addon）确认注册。
实时参数用 {CLI} -url {MCP_URL} get_tool_schema <工具名> 获取。业务调用通过 lidar360-router 的 call 命令转发，传入 {SESSION_ID}。
全程复用同一会话，不为每一步重启网关。

## 失败处理

校验脚本路径解析失败：说明当前软件版本的 skill 缺少校验脚本，不跳过校验，不伪造通过结果。
reload 失败：读 message 与 results 如实报告。toolbox 未注册：回头排查 metadata.json 与代码。
结果未知时不自动重发，先核对输出与日志。

## 离线降级

软件未启动或连接失败时：生成文件 + 静态校验 + 告知应放入的目录与手动重载方法，并明确声明未在软件中验证注册。
未连接时不要猜 custom tools 目录，让用户提供或说明需要先打开软件。

## 交付

报告两个文件路径、校验结果、reload 结果、toolbox 注册确认，并说明是否已实机试跑。
