"""Короткий сквозной тест без сети и пользовательских сцен."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import wave

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import director


def request(*args, fails=False):
    result = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPTS / "director.py"),
                             *map(str, args)], capture_output=True, encoding="utf-8")
    if fails:
        if not result.returncode:
            raise AssertionError("Ожидался отказ")
        return result.stderr
    if result.returncode:
        raise RuntimeError(result.stderr)
    return json.loads(result.stdout)


def check(root):
    assert director.arguments(["run", "--script", "a.py"]).out.name == "video.mp4"
    assert director.arguments(["run", "--source", "a.blend", "--out", "x.png"]).out.name == "x.png"
    assert director.arguments(["run", "--script", "a.py", "--out", "x.blend"]).out.name == "x.blend"
    assert request("doctor")["encoders"]["libx264"]
    (root / "mesh.obj").write_text("o Triangle\nv 0 0 0\nv 1 0 0\nv 1 0 1\nf 1 2 3\n", encoding="ascii")
    with wave.open(str(root / "tone.wav"), "wb") as audio:
        audio.setparams((1, 2, 48000, 0, "NONE", "NONE"))
        audio.writeframes((b"\x00\x01" * 48 + b"\x00\xff" * 48) * 250)
    script = root / "постановка.py"
    script.write_text("""
stage.setup(.25, (160, 96), 24, samples=2)
if hasattr(scene.render.image_settings, "media_type"):
    scene.render.image_settings.media_type = "VIDEO"
mesh = stage.import_model(ROOT / "mesh.obj")[0]
mesh.hide_render = True
obj = stage.block("Метка", (0,0,0), (1,1,1), stage.material("Материал", (.1,.5,.2)), .06)
stage.key(obj, 1, location=(-.5,0,0))
stage.key(obj, 6, location=(.5,0,0), rotation_euler=stage.degrees(z=60))
stage.camera((0,-5,1), stage.anchor("Цель"))
stage.area("Проверка", (-1,-2,3), (0,0,0), 500, (3,4))
""", encoding="utf-8")
    scene = root / "вход.blend"
    info = request("run", "--script", script, "--out", scene)
    assert info["camera"] and info["actions"] and not info["missing"]
    prior = hashlib.sha256(scene.read_bytes()).digest()
    request("run", "--source", scene, "--out", scene, fails=True)
    request("run", "--source", scene, "--out", root / "ошибка.txt", fails=True)
    print("Проект, импорт OBJ и защита оригинала проверены", flush=True)
    movie = root / "ролик.mp4"
    args = ["run", "--source", scene, "--out", movie, "--device", "CPU"]
    report = request(*args, "--audio", root / "tone.wav")
    assert report["verify"]["frames"] == 6 and report["verify"]["audio"] == "aac"
    request("verify", movie, "--frames", "9", fails=True)
    request("verify", movie, "--size", "160", "96", "--sound", "--frames", 6, "--fps", 24)
    frames = root / (movie.name + ".work") / "frames"
    start, end = frames / "0000001.png", frames / "0000006.png"
    assert start.read_bytes() != end.read_bytes()
    previous = start.stat().st_mtime_ns
    movie.rename(root / "исходная сборка.mp4")
    end.write_bytes(b"broken")
    request(*args, "--resume", "--percent", "50", fails=True)
    report = request(*args, "--resume", "--silent")
    assert report["render"]["rendered"] == 1 and not report["verify"]["audio"]
    assert start.stat().st_mtime_ns == previous
    print("Видео, звуковая дорожка и досчёт повреждённого кадра проверены", flush=True)
    image = root / "кадр.png"
    still = request("run", "--source", scene, "--out", image, "--start", 1, "--device", "CPU")
    assert still["render"]["frames"] == 1 and image.read_bytes().startswith(b"\x89PNG")
    change = root / "изменение.py"
    change.write_text("scene.render.fps = 12", encoding="utf-8")
    low = root / "низкая.mp4"
    assert "Минимальная" in request("run", "--source", scene, "--script", change,
                                    "--out", low, fails=True)
    assert not low.exists()
    change.write_text('stage.anchor("Правка")\n', encoding="utf-8")
    version = root / "версия.blend"
    info = request("run", "--source", scene, "--script", change, "--out", version, "--pack")
    assert ["Правка", "EMPTY"] in info["items"]
    assert hashlib.sha256(scene.read_bytes()).digest() == prior
    change.write_text('raise RuntimeError("контроль исключения")\n', encoding="utf-8")
    failed = root / "сбой.blend"
    assert "RuntimeError" in request("run", "--script", change, "--out", failed, fails=True)
    assert not failed.exists()
    print("PNG, копия с правками и обработка ошибок проверены")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="Проверка Blender ") as directory:
        check(Path(directory))
