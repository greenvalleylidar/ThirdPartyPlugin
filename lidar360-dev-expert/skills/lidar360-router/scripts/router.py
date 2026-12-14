"""Discover LiDAR360 windows and run session-bound MCP gateway calls on Windows."""
import argparse
import ctypes
from contextlib import redirect_stderr
import ipaddress
import json
import os
import queue
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from ctypes import wintypes
from multiprocessing.connection import Client, PipeConnection
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[3]
ERRORS = (OSError, ValueError, KeyError, TypeError, IndexError, subprocess.SubprocessError)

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


def data(cli, url, tool):
    reply = json.loads(run([cli, "-url", url, "call_tool", tool, "{}"]))
    body = reply.get("structuredContent")
    if body is None and reply.get("content"):
        body = json.loads(reply["content"][0]["text"])
    if reply.get("isError") or not isinstance(body, dict) or body.get("code") != 0:
        raise ValueError("MCP 业务查询失败")
    return body.get("data") or {}


def instances():
    config = json.loads((PACKAGE / "compatibility.json").read_text(encoding="utf-8-sig"))
    minimum = tuple(map(int, config["minimum_software_version"].split(".")))
    rows = processes()
    endpoints = list(candidates(rows, run(["netstat.exe", "-ano", "-p", "tcp"])))
    result = []
    for proc in rows:
        pid = proc["pid"]
        base = dict(pid=pid, software_version=proc.get("version"), status="missing_install_dir")
        if not proc.get("path"):
            result.append(base)
            continue
        install = Path(proc["path"]).parent
        skill = install / "Agent/skills/lidar360"
        base.update(install_dir=str(install), skill_entry=str(skill / "SKILL.md"),
                    cli=str(skill / "scripts/mcp-tool.exe"),
                    gateway=str(install / "Agent/gvagent/bundled/gvagent-runtime.exe"))
        version = proc.get("version") or ""
        if not re.fullmatch(r"\d+(\.\d+){2,3}", version):
            result.append(dict(base, status="unknown_version"))
            continue
        if tuple((list(map(int, version.split("."))) + [0])[:4]) < minimum:
            result.append(dict(base, status="unsupported_version"))
            continue
        missing = [base[k] for k in ("skill_entry", "cli", "gateway") if not Path(base[k]).is_file()]
        if missing:
            result.append(dict(base, status="missing_files", missing=missing))
            continue
        found = False
        for owner, url in endpoints:
            if owner["pid"] != pid:
                continue
            try:
                data(base["cli"], url, "platform-lidar360_software_information")
            except ERRORS:
                try:
                    if not re.search(r"\bplatform-[\w-]+", run([base["cli"], "-url", url, "list_tools"])):
                        continue
                except ERRORS:
                    continue
            try:
                layer = data(base["cli"], url, "platform-get_project_context").get("selected_layer_id")
            except ERRORS:
                layer = None
            layer = layer if isinstance(layer, dict) else {}
            result.append(dict(base, status="ready", mcp_url=url, layer_name=layer.get("Name"),
                               layer_path=layer.get("filePath"), instance_id=f'{pid}-{proc["started"]}-{url}'))
            found = True
        if not found:
            result.append(dict(base, status="unavailable"))
    return result


def address(session):
    if not re.fullmatch("[0-9a-f]{32}", session):
        raise ValueError("Invalid session ID")
    return r"\\.\pipe\lidar360-router-" + session


def listen(session):
    # Explicit user SID, protected DACL, local clients only.
    import csv
    sid = next(csv.reader([run(["whoami.exe", "/user", "/fo", "csv", "/nh"]).strip()]))[-1]
    if not re.fullmatch(r"S-\d+(?:-\d+)+", sid):
        raise ValueError("Cannot identify Windows user")
    class Attributes(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("descriptor", ctypes.c_void_p),
                    ("inherit", wintypes.BOOL)]
    descriptor = ctypes.c_void_p()
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    if not advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            f"D:P(A;;GA;;;{sid})", 1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    attr = Attributes(ctypes.sizeof(Attributes), descriptor, False)
    kernel.CreateNamedPipeW.restype = wintypes.HANDLE
    try:
        handle = kernel.CreateNamedPipeW(address(session), 0x40000003, 0x0e, 1,
                                          65536, 65536, 1000, ctypes.byref(attr))
    finally:
        kernel.LocalFree(descriptor)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return PipeConnection(handle)


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False), flush=True)


def log_path(session):
    address(session)
    return Path(tempfile.gettempdir()) / f"lidar360-router-{session}.log"


def run_worker(row, session):
    path = log_path(session)
    with path.open("a", encoding="utf-8", buffering=1) as log, redirect_stderr(log):
        try:
            worker(row, session, log)
        except Exception as exc:
            traceback.print_exc()
            emit(dict(error=str(exc) or type(exc).__name__, session_id=session, log_path=str(path)))
            return 1
        except KeyboardInterrupt:
            traceback.print_exc()
            return 130
    return 0


def worker(row, session, log):
    import _winapi
    runtime = Path(row["gateway"])
    env = dict(os.environ, PI_CONFIG_DIR=str(runtime.parent / "config"), MCP_URL=row["mcp_url"])
    with tempfile.TemporaryDirectory(prefix="lidar360-router-") as state:
        proc = subprocess.Popen([runtime, "mcp-gateway", "--software", "lidar360", "--mcp-name",
            "lidar360", "--mcp-url", row["mcp_url"], "--mcp-binding-mode", "disabled",
            "--data-dir", state], cwd=runtime.parent.parent, env=env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW)
        replies = queue.Queue()
        def read():
            try:
                for line in proc.stdout:
                    try:
                        replies.put(json.loads(line))
                    except ValueError:
                        continue
            finally:
                replies.put(None)
        threading.Thread(target=read, daemon=True).start()
        seq = 0
        def send(msg):
            proc.stdin.write((json.dumps(dict(jsonrpc="2.0", **msg)) + "\n").encode())
            proc.stdin.flush()
        def request(method, params, timeout=None):
            nonlocal seq
            seq += 1
            send(dict(id=seq, method=method, params=params))
            while True:
                reply = replies.get(timeout=timeout)
                if reply is None:
                    raise EOFError(f"Gateway disconnected; exit code: {proc.poll()}")
                if reply.get("id") == seq:
                    return reply
        try:
            init = request("initialize", dict(protocolVersion="2025-03-26", capabilities={},
                           clientInfo=dict(name="lidar360-router", version="1")), 15)
            if "result" not in init:
                raise ValueError(init)
            send(dict(method="notifications/initialized"))
            listing = request("tools/list", {}, 15)
            if not any(t["name"] == "mcp_proxy" for t in listing.get("result", {}).get("tools", [])):
                raise ValueError(f"mcp_proxy unavailable: {listing}")
            with listen(session) as pipe:
                emit(dict(row, session_id=session, gateway_pid=proc.pid, log_path=str(log_path(session))))
                while proc.poll() is None:
                    ov = _winapi.ConnectNamedPipe(pipe.fileno(), overlapped=True)
                    while _winapi.WaitForSingleObject(ov.event, 1000) == 258:
                        if proc.poll() is not None:
                            ov.cancel()
                            ov.GetOverlappedResult(True)
                            return
                    ov.GetOverlappedResult(True)
                    try:
                        msg = json.loads(pipe.recv_bytes())
                        if msg["command"] == "stop":
                            pipe.send_bytes(b'{"stopped":true}')
                            return
                        reply = request("tools/call", dict(name="mcp_proxy", arguments=dict(
                            server_name="lidar360", tool_name=msg["tool"], params=msg["params"])))
                        reply["log_path"] = str(log_path(session))
                        pipe.send_bytes(json.dumps(reply).encode())
                    except (EOFError, OSError, ValueError, KeyError) as exc:
                        traceback.print_exc()
                        try:
                            pipe.send_bytes(json.dumps(dict(error=str(exc), outcome="unknown",
                                                            log_path=str(log_path(session)))).encode())
                        except OSError:
                            pass
                    finally:
                        ctypes.windll.kernel32.FlushFileBuffers(wintypes.HANDLE(pipe.fileno()))
                        ctypes.windll.kernel32.DisconnectNamedPipe(wintypes.HANDLE(pipe.fileno()))
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("instances")
    for name in ("start", "serve"):
        sub.add_parser(name).add_argument("instance")
    for name in ("call", "stop", "_worker"):
        p = sub.add_parser(name)
        p.add_argument("session")
        if name == "call":
            p.add_argument("tool")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if args.command == "_worker":
        return run_worker(json.loads(sys.stdin.buffer.readline()), args.session)
    elif args.command == "instances":
        rows = instances()
        emit(dict(instances=rows, message=None if any(r["status"]=="ready" for r in rows)
                  else "请打开 LiDAR360 或等待启动完成后再次检测，并检查各实例状态"))
    elif args.command in ("start", "serve"):
        row = next((r for r in instances() if r.get("instance_id")==args.instance), None)
        if not row:
            raise ValueError("实例已不可用，请重新选择")
        session = secrets.token_hex(16)
        if args.command == "serve":
            return run_worker(row, session)
        with log_path(session).open("ab") as log:
            child = subprocess.Popen([sys.executable, __file__, "_worker", session],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                creationflags=subprocess.CREATE_NO_WINDOW)
        child.stdin.write((json.dumps(row)+"\n").encode())
        child.stdin.close()
        line = child.stdout.readline()
        child.stdout.close()
        if not line:
            raise RuntimeError(f"网关会话启动失败，日志：{log_path(session)}")
        response = json.loads(line)
        if "error" in response:
            emit(response)
            return 1
        emit(response)
    else:
        params = json.loads(sys.stdin.buffer.read().decode("utf-8-sig")) if args.command=="call" else {}
        if not isinstance(params, dict):
            raise ValueError("参数应为 JSON 对象")
        try:
            connection = Client(address(args.session), family="AF_PIPE")
        except OSError as exc:
            raise RuntimeError(f"会话不可用：{exc}；日志：{log_path(args.session)}") from exc
        with connection as pipe:
            pipe.send_bytes(json.dumps(dict(command=args.command, tool=getattr(args,"tool",None),
                                           params=params)).encode())
            try:
                reply = json.loads(pipe.recv_bytes())
            except (EOFError,OSError):
                raise RuntimeError(f"会话已断开，执行结果未知；日志：{log_path(args.session)}")
            emit(reply)
            result = reply.get("result", {})
            if "error" in reply or result.get("isError"):
                return 1
            if args.command=="call":
                body = result.get("structuredContent")
                if body is None and result.get("content"):
                    body = json.loads(result["content"][0]["text"])
                if not isinstance(body,dict) or body.get("code") != 0:
                    return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        emit(dict(error=str(exc) or type(exc).__name__))
        sys.exit(1)
