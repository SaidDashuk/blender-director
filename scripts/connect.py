"""В Blender запустить один раз для начала сеанса, повторно для остановки."""
import os
from pathlib import Path
import sys
import time

import bpy


def connect():
    current = getattr(bpy, "_director_bridge", None)
    if current is not None:
        current["stop"] = True
        print("Blender Director: завершение соединения")
        return
    if not bpy.app.online_access:
        raise RuntimeError("В этом сеансе отключён сетевой доступ. Используйте фоновый режим или разрешённый сеанс Blender.")
    home = Path(os.environ.get("BLENDER_DIRECTOR_HOME",
                              Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "BlenderDirector"))
    addon = (home / "blender_mcp" / "addon").resolve(strict=True)
    sys.path.insert(0, str(addon))
    try:
        from blender_mcp_addon import mcp_to_blender_server as server
    finally:
        sys.path.remove(str(addon))
    if not Path(server.__file__).resolve().is_relative_to(addon):
        raise RuntimeError("Загружена другая версия дополнения Blender Lab")
    port = int(os.environ.get("BLENDER_MCP_PORT", 9876))
    if not 1024 <= port <= 65535:
        raise ValueError("Укажите порт от 1024 до 65535")
    state = {"port": port, "stop": False, "end": time.monotonic() + 600}
    server.timer_internal_vars_calc()
    server.start("127.0.0.1", port)
    bpy._director_bridge = state
    print(f"Blender Director: 127.0.0.1:{port}, до 10 минут", flush=True)

    def stop():
        server.stop()
        if getattr(bpy, "_director_bridge", None) is state:
            del bpy._director_bridge
        print("Blender Director: порт закрыт", flush=True)

    def tick():
        try:
            if not state["stop"] and time.monotonic() < state["end"]:
                server.poll()
                return .15
        except Exception:
            stop()
            raise
        stop()
        return None

    if bpy.app.background:
        try:
            while not state["stop"] and time.monotonic() < state["end"]:
                server.poll_blocking(timeout=.3)
        finally:
            stop()
    else:
        try:
            bpy.app.timers.register(tick, first_interval=.15, persistent=True)
        except Exception:
            stop()
            raise


connect()
