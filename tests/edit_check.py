"""Проверки VSE, цветовых меток, фокуса и техвиза без сети и частных материалов."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import wave

from render_check import request


def write(root, name, data):
    path = root / name
    path.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False),
                    encoding="utf-8")
    return path


def rgb(path, width=160, height=90):
    raw = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path),
                                   "-an", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"])
    size = width * height * 3
    assert raw and len(raw) % size == 0
    return [raw[i:i+size] for i in range(0, len(raw), size)]


def edit(root):
    def card(name, rgb, at):
        return dict(id=name, kind="color", rgb=rgb, at=at, length=6, channel=1)

    plan = dict(frames=12, size=[160, 90],
                strips=[card("Красный", [1, 0, 0], 1), card("Синий", [0, 0, 1], 7)])
    src = root / "исходник.mp4"
    original = write(root, "две карточки.json", plan)
    result = request("run", "--edit", original, "--out", src)
    assert result["verify"]["frames"] == 12 and result["verify"]["fps"] == 30
    frames = rgb(src)
    assert frames[5][0] > 230 and frames[6][2] > 230
    with wave.open(str(root / "пауза.wav"), "wb") as silence:
        silence.setparams((1, 2, 48000, 0, "NONE", "NONE"))
        silence.writeframes(bytes(96000))
    plan["frames"] = 8
    plan["strips"] = [
        dict(id="A", kind="movie", file=src.name, at=1, **{"in": 2}, length=5, channel=2),
        dict(id="B", kind="movie", file=src.name, at=4, **{"in": 7}, length=5, channel=3),
        dict(id="AB", kind="cross", inputs=["A", "B"], channel=4),
        dict(id="Титр", kind="text", text="Проверка", font_size=14, channel=5, at=2, length=3),
        dict(id="Звук", kind="sound", file="пауза.wav", channel=1, at=1,
             length=8, fade_in=2, fade_out=2),
    ]
    path = write(root, "решения.json", plan)
    out = root / "версия.blend"
    info = request("run", "--edit", path, "--out", out)
    assert not info["camera"] and not info["missing"] and info["sound"]
    items = {st["id"]: st for st in info["timeline"]}
    assert items["A"]["content_start"] == -1 and items["B"]["content_start"] == -3
    assert items["AB"]["length"] == 2 and items["AB"]["inputs"] == ["A", "B"]
    assert items["Титр"]["text"] == "Проверка"
    prior = hashlib.sha256(out.read_bytes()).digest()
    final = root / "видео.mp4"
    report = request("run", "--source", out, "--out", final)
    assert report["verify"]["audio"] == "aac"
    frames = rgb(final)
    assert len(frames) == 8 and frames[0][0] > 220 and frames[-1][2] > 220
    assert any(g > 120 for g in frames[1][1::3])  # Видимый титр
    assert not any(g > 120 for g in frames[0][1::3])
    change = write(root, "правка.py", """
ed = scene.sequence_editor
ed.strips["Титр"].text = "Ещё дубль"
""")
    next_info = request("run", "--source", out, "--script", change, "--out", root / "v2.blend")
    assert any(t.get("text") == "Ещё дубль" for t in next_info["timeline"])
    assert hashlib.sha256(out.read_bytes()).digest() == prior
    for i, (bad, expected) in enumerate([
        (dict(plan, fps="24000/1001"), "Минимальная"),
        (dict(plan, fps=24), "частота"),
        (dict(plan, frames=9), "Нет изображения"),
        (dict(plan, strips=[dict(plan["strips"][0], length=14)], frames=14), "выход за исходник"),
        (dict(plan, strips=[card("A", [0, 0, 0], 1), card("B", [1, 1, 1], 3)]), "Пересечение"),
    ]):
        assert expected in request("run", "--edit", write(root, f"bad{i}.json", bad),
                                   "--out", root / "отказ.blend", fails=True)
    print("VSE, интервалы, титр, переход, аудиопоток, копия и 5 отказов проверены", flush=True)


SETUP = """
import focus, previz, techvis, math
def appearance():
    r, c, e = scene.render, scene.cycles, scene.eevee
    return (r.engine, r.resolution_x, r.resolution_y, r.resolution_percentage,
            r.use_simplify, r.use_motion_blur, r.use_compositing, c.samples,
            c.max_bounces, c.use_denoising, c.use_adaptive_sampling, e.use_shadows,
            e.use_raytracing, e.taa_render_samples, scene.view_settings.view_transform,
            scene.view_settings.exposure)

for engine in ("CYCLES", "BLENDER_EEVEE"):
    stage.setup(2, (2560,1440), 25, engine=engine, samples=3)
    scene.render.resolution_percentage = 75
    scene.render.use_motion_blur = True
    scene.cycles.max_bounces = 3
    scene.view_settings.exposure = .5
    original = appearance()
    for mode in ("preview", "animatic", "previs", "3d-previs", "Action Preview", "cinematic-previs"):
        previz.configure(scene, mode)
        assert appearance() == original, (mode, engine)
        assert scene.render.fps == 25 and scene.frame_end == 50

for mode in ["cinematic", *previz.PROFILES, "Action Preview"]:
    stage.setup(2)
    previz.configure(scene, mode)
    expected = 60 if mode in ("action-previs", "Action Preview") else 30
    assert scene.render.fps == expected and scene.frame_end == 2 * expected
stage.setup(1, profile="action-previs")
assert scene.frame_end == 60
stage.setup(.5, (320,180), 24)
scene.unit_settings.system = 'METRIC'
cam = stage.camera((0,-5,0), (0,0,0))
techvis.lens(scene, cam, 40, (36,20.25))
try:
    techvis.lens(scene, cam, 40, (36,24))
except ValueError:
    pass
else:
    raise AssertionError('Неверный кроп не обнаружен')
a = stage.block("Первый",(-1,0,0),(1,1,1.4))
b = stage.block("Второй",(1,0,0),(1,1,1.4))
b.data = a.data
base = stage.anchor("Начало")
stage.key(cam,1,location=(0,-5,0))
stage.key(cam,12,location=(0,-4,0))
for profile in ["cinematic", *previz.PROFILES]:
    previz.configure(scene,profile)
assert scene.frame_end == 12
previz.configure(scene,"previs")
cast={"P":{"role":"Человек","colors":["чёрный","жёлтый"],"pattern":"bands"},
      "D":{"role":"Собака","colors":["белый","синий"],"pattern":"dots","reference":"REF_D"}}
for bad in [{"P":cast["P"],"D":cast["P"]},dict(P=dict(cast["P"],colors=["синий","синий"]))]:
    try:
        previz.validate(bad)
    except ValueError:
        pass
    else:
        raise AssertionError("Не обнаружены одинаковые метки")
report = previz.mark(scene,cast,{"P":[a],"D":[b]})
assert "REF_D" in report and a.active_material != b.active_material
materials = (a.active_material, b.active_material)
previz.mark(scene,cast,{"P":[a],"D":[b]},keep_materials=True)
assert (a.active_material, b.active_material) == materials and a["bd_actor"] == "P"
for pattern in ("checks","vertical","diagonal"):
    previz._material("Контроль",dict(cast["P"],pattern=pattern))
d = focus.pull(scene,cam,[(1,a),(3,a),(10,8.0),(12,8.0)],fstop=4)
assert abs(d[1]-5)<.001 and d[3]<5 and d[10]==8
scene.frame_set(6)
assert d[3]<cam.data.dof.focus_distance<8
over = techvis.view(scene,"top",(0,0,0),10,10)
light = stage.area("Свет", (0,0,3),(0,0,0),0,1)
p = techvis.positions(scene,[over,light],[1,12])
assert len(p)==4 and p[0]["direction"][2] < -.99 and "spread_deg" in p[1]
m = techvis.survey(scene,cam,[a],[b],steps=2,source="Условный тест",base=base,
                   limits={"gap_m":1.1, "speed_m_s":.1})
assert len(m["samples"])==23 and abs(m["samples"][0]["gap_m"]-1)<.001
assert abs(m["samples"][0]["hfov_deg"]-math.degrees(2*math.atan(.45)))<.001
assert m["warnings"] and scene.frame_current==6 and scene.camera==cam
"""

def previz(root):
    project = root / "планы.blend"
    info = request("run", "--script", write(root, "план.py", SETUP), "--out", project)
    assert len(info["cast"]) == len(info["marked"]) == 2
    assert info["cast"]["D"]["reference"] == "REF_D"
    scene_plan = dict(size=[160, 90], fps=24, frames=1,
                      strips=[dict(kind="scene", id="План", scene=info["scene"], at=1, length=1, channel=1)])
    still = root / "панель.png"
    request("run", "--source", project, "--edit", write(root, "вставка.json", scene_plan), "--out", still)
    frame, = rgb(still)
    pixels = list(zip(frame[::3], frame[1::3], frame[2::3]))
    assert sum(r > 150 and g > 110 and b < 90 for r, g, b in pixels) > 40
    assert sum(b > 140 and r < 100 and g < 150 for r, g, b in pixels) > 40
    plates = dict(size=[160, 90], profile="action-previs", frames=4,
                  strips=[dict(kind="image", file=still.name, id="Рисунок", at=1, channel=1, length=4)])
    board = root / "панели.blend"
    request("run", "--edit", write(root, "панели.json", plates), "--out", board)
    blur = write(root, "слой.py", """
import focus
focus.layer(scene, scene.sequence_editor.strips["Рисунок"], 2, [(1,0), (4,20)])
""")
    cut = root / "аниматик.mp4"
    assert request("run", "--source", board, "--script", blur, "--out", cut)["verify"]["fps"] == 60
    frames = rgb(cut)
    assert len(frames) == 4 and sum(abs(a-b) for a,b in zip(frames[0],frames[-1])) > 10000
    print("Оптика, расчёт движения, профили, метки, фокус, Scene Strip и аниматик проверены")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="Монтаж Blender ") as tmp:
        edit(Path(tmp))
        previz(Path(tmp))
