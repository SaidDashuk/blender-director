"""Изолированный сценарий проверки MCP. Запускать Python из окружения Blender Lab."""
import argparse
import asyncio
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import director
import live


def check(window):
    with tempfile.TemporaryDirectory(prefix="bd mcp ") as tmp:
        root = Path(tmp)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        binary = director.executable("blender", os.getenv("BLENDER_EXE"))
        env = dict(os.environ, BLENDER_MCP_PORT=str(port), BLENDER_USER_CONFIG=str(root / "config"),
                   BLENDER_USER_SCRIPTS=str(root / "scripts"), BLENDER_USER_EXTENSIONS=str(root / "extensions"))
        args = [binary, "--factory-startup", "--disable-autoexec", "--online-mode"]
        flags = {}
        if not window:
            args += ["--background"]
        elif os.name == "nt":
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startup.wShowWindow = 0
            flags["startupinfo"] = startup
        args += ["--python-exit-code", "7", "--python", str(SCRIPTS / "connect.py")]
        with (root / "test.log").open("wb") as log:
            proc = subprocess.Popen(args, env=env, stdout=log, stderr=log, **flags)

        def request(action, *options):
            a = live.parse(["--port", str(port), action, *map(str, options)])
            return asyncio.run(live.invoke(a))

        try:
            limit = time.monotonic() + 40
            while b"Blender Director: 127.0.0.1" not in (root / "test.log").read_bytes():
                if time.monotonic() > limit or proc.poll() is not None:
                    raise RuntimeError((root / "test.log").read_text(encoding="utf-8", errors="replace"))
                time.sleep(.3)
            first = request("status")
            assert first["pid"] == proc.pid and first["background"] != window
            print("Запущен нужный сеанс", proc.pid, "окно", window, flush=True)
            change = root / "правка.py"
            change.write_text('bpy.data.objects["Cube"].location.x += .25\nstage.anchor("Контроль")\n',
                              encoding="utf-8")
            backup = root / "до.blend"
            edit = request("apply", "--guard", first["guard"], "--copy", backup, "--script", change)
            assert backup.is_file() and not edit["after"]["file"]
            print("Сделана копия, внесена правка", flush=True)
            # Имитируем потерю ответа. Старая команда не должна примениться ещё раз.
            try:
                request("apply", "--guard", first["guard"], "--copy", root / "лишняя.blend", "--script", change)
            except Exception as exc:
                while getattr(exc, "exceptions", None):
                    exc = exc.exceptions[0]
                if "изменились" not in str(exc):
                    raise
            else:
                raise AssertionError("Старая команда не отклонена")
            assert not (root / "лишняя.blend").exists()
            now = request("status")
            assert now["object_count"] == first["object_count"] + 1
            final = root / "после.blend"
            request("snapshot", "--guard", now["guard"], "--copy", final)
            print("Повтор отклонён, правка сохранена", flush=True)
            after = request("status")
            assert after["file"] == first["file"]
            request("stop", "--guard", after["guard"])
            limit = time.monotonic() + 10
            while b"Blender Director: " + "порт закрыт".encode() not in (root / "test.log").read_bytes():
                if time.monotonic() > limit:
                    raise RuntimeError("Закрытие соединения не подтверждено")
                time.sleep(.2)
            if not window:
                assert proc.wait(timeout=10) == 0
            before_info = director.inspect(binary, backup, None)
            after_info = director.inspect(binary, final, None)
            assert ["Контроль", "EMPTY"] not in before_info["items"]
            assert ["Контроль", "EMPTY"] in after_info["items"]
            print("Копии повторно открыты и проверены. Соединение закрыто.")
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=15)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--window", action="store_true")
    check(parser.parse_args().window)
