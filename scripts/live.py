"""Клиент локального Blender Lab по MCP stdio. Не включает сервер в Blender."""
import argparse
import asyncio
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HOME = Path(os.environ.get("BLENDER_DIRECTOR_HOME",
                           Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "BlenderDirector"))
SERVER = HOME / "venv" / ("Scripts/blender-mcp.exe" if os.name == "nt" else "bin/blender-mcp")


def parse(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=int(os.getenv("BLENDER_MCP_PORT", 9876)))
    parser.add_argument("--server", type=Path, default=SERVER)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("status", help="Узнать состояние и получить guard для проверки сеанса")
    for action in ("snapshot", "apply", "stop"):
        p = sub.add_parser(action)
        p.add_argument("--guard", required=True)
        if action != "stop":
            p.add_argument("--copy", type=Path, required=True)
        if action == "apply":
            p.add_argument("--script", type=Path, required=True)
    a = parser.parse_args(argv)
    if not 1024 <= a.port <= 65535:
        parser.error("Нужен порт от 1024 до 65535")
    return a


async def invoke(a):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    request = {"action": a.action, "guard": getattr(a, "guard", None)}
    if getattr(a, "copy", None):
        if a.copy.exists() or a.copy.is_symlink():
            raise FileExistsError("Копия уже есть. Сверьте предыдущий результат.")
        request["copy"] = str(a.copy.resolve())
    if a.action == "apply":
        script = a.script.resolve(strict=True)
        if script.suffix.lower() != ".py":
            raise ValueError("Для правки нужен проверенный сценарий .py")
        request.update(stage=str(HERE / "stage.py"), script=str(script),
                       script_hash=hashlib.sha256(script.read_bytes()).hexdigest())
    code = "director_request = " + repr(request) + "\n" + (HERE / "session.py").read_text(encoding="utf-8")
    params = StdioServerParameters(command=str(a.server.resolve(strict=True)), args=["--transport", "stdio"],
                                   env={"BLENDER_MCP_HOST": "127.0.0.1", "BLENDER_MCP_PORT": str(a.port),
                                        "PYTHONUTF8": "1"})
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            response = await session.call_tool("execute_blender_code", {"code": code},
                                               read_timeout_seconds=timedelta(seconds=90))
    message = "\n".join(item.text for item in response.content if item.type == "text")
    if response.isError:
        raise RuntimeError(message)
    reply = response.structuredContent or json.loads(message)
    if reply.get("status") != "ok":
        raise RuntimeError(reply.get("message", "Нет подтверждения от Blender"))
    return reply["result"]


def main():
    a = parse()
    try:
        response = asyncio.run(invoke(a))
        print(json.dumps(response, ensure_ascii=False, indent=2))
    except Exception as error:
        while getattr(error, "exceptions", None):
            error = error.exceptions[0]
        sys.exit(f"MCP: {error}\nПеред повтором проверьте status и наличие копии.")


if __name__ == "__main__":
    main()
