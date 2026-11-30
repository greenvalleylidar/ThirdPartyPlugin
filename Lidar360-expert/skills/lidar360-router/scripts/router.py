"""列出 Windows 上正在运行的 LiDAR360 实例并读取其状态。"""
import argparse
import ipaddress
import json
from pathlib import Path
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

PACKAGE = Path(__file__).resolve().parents[3]
BUNDLED = PACKAGE / "skills/lidar360"
CLI = BUNDLED / "scripts/mcp-tool.exe"


def version_parts(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){2,3}", value):
        return None
    parts = tuple(map(int, value.split(".")))
    return parts + (0,) * (4 - len(parts))


def load_compatibility(path=PACKAGE / "compatibility.json"):
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig"))
        target = version_parts(config["target_software_version"])
        minimum = version_parts(config["minimum_software_version"])
        if not target or not minimum or minimum > target:
            raise ValueError("请检查目标版本和最低版本")
        return target, minimum
    except FileNotFoundError:
        raise
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise ValueError(f"无法读取版本配置 {path}：{exc}") from exc


def run(argv, timeout=10):
    result = subprocess.run(argv, capture_output=True, timeout=timeout, check=True)
    try:
        return result.stdout.decode("utf-8-sig")
    except UnicodeDecodeError:
        return result.stdout.decode("gb18030")


def processes():
    command = """
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$items = @(Get-Process -Name LiDAR360 -ErrorAction SilentlyContinue | ForEach-Object {
 [pscustomobject]@{pid=$_.Id; started=$_.StartTime.ToUniversalTime().Ticks.ToString();
 path=$_.Path; version=$_.MainModule.FileVersionInfo.ProductVersion}
}); ConvertTo-Json -Compress -InputObject $items
"""
    return json.loads(run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command]))


def candidates(rows, sockets):
    owners = {str(row["pid"]): row for row in rows}
    for line in sockets.splitlines():
        fields = line.split()
        if len(fields) != 5 or fields[0] != "TCP" or fields[3] != "LISTENING" or fields[4] not in owners:
            continue
        host, port = fields[1].rsplit(":", 1)
        address = ipaddress.ip_address(host.strip("[]"))
        if address.is_loopback or address.is_unspecified:
            if address.is_unspecified:
                host = "[::1]" if address.version == 6 else "127.0.0.1"
            yield owners[fields[4]], f"http://{host}:{port}/mcp"


def data(url, tool):
    reply = json.loads(run([CLI, "-url", url, "call_tool", tool, "{}"]))
    body = reply.get("structuredContent")
    if body is None and reply.get("content"):
        body = json.loads(reply["content"][0]["text"])
    if reply.get("isError") or not isinstance(body, dict) or body.get("code") != 0:
        raise ValueError("MCP 业务查询失败")
    return body.get("data") or {}


def resolve(version, install, compatibility):
    target, minimum = compatibility
    numbers = version_parts(version)
    if numbers is None:
        return "unknown_version", None, None
    if numbers < minimum:
        return "unsupported_version", None, "请更新 LiDAR360 软件"
    notice = None
    if numbers == target:
        root = BUNDLED
    else:
        notice = "请检查插件更新" if numbers > target else "建议更新 LiDAR360 软件"
        if not install or not Path(install).is_absolute():
            return "missing_install_dir", None, notice
        root = Path(install) / "Agent/skills/lidar360"
    entry = root / "SKILL.md"
    if not entry.is_file() or not (root / "scripts/mcp-tool.exe").is_file():
        return "missing_skill_or_cli", str(entry), notice
    return "ready", str(entry), notice


def inspect(candidate, compatibility):
    proc, url = candidate
    errors = (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError)
    try:
        info = data(url, "platform-lidar360_software_information")
    except errors:
        try:
            if not re.search(r"\bplatform-[\w-]+", run([CLI, "-url", url, "list_tools"])):
                # 工具列表的顺序可能变化，按 LiDAR360 工具标识判断。
                raise ValueError("未识别到 LiDAR360 MCP 工具")
        except errors:
            return None
        info = {}
    version = str(info.get("version") or proc.get("version") or "").strip()
    install = info.get("install_dir") or (str(Path(proc["path"]).parent) if proc.get("path") else None)
    status, entry, notice = resolve(version, install, compatibility)
    try:
        layer = data(url, "platform-get_project_context").get("selected_layer_id") or {}
    except errors:
        layer = {}
    if not isinstance(layer, dict):
        layer = {}
    return dict(instance_id=f'{proc["pid"]}-{proc["started"]}-{url}', pid=proc["pid"],
                mcp_url=url, software_version=version, version_source="mcp" if info.get("version") else "executable" if version else None,
                install_dir=install, status=status, skill_entry=entry, update_notice=notice,
                layer_name=layer.get("Name"), layer_path=layer.get("filePath"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["instances"])
    parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        try:
            compatibility = load_compatibility()
            if not CLI.is_file():
                raise FileNotFoundError(2, "找不到工具文件", str(CLI))
        except FileNotFoundError as exc:
            message = (
                "当前脚本缺少完整插件环境。请查找完整插件包中的 lidar360-router Skill，"
                "再运行其中的 scripts/router.py instances。"
                f" 当前脚本路径：{Path(__file__).resolve()}；缺失文件路径：{exc.filename}"
            )
            print(json.dumps({"error": message}, ensure_ascii=False))
            return 1
        endpoints = candidates(processes(), run(["netstat.exe", "-ano", "-p", "tcp"]))
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = [row for row in pool.map(lambda item: inspect(item, compatibility), endpoints) if row]
        print(json.dumps({"instances": rows}, ensure_ascii=False))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
