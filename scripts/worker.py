"""Служебная точка входа Blender. Вызов через director.py."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import sys
import uuid

import bpy

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
import stage
import vse


def gpu(backend, enable=False):
    prefs = bpy.context.preferences.addons["cycles"].preferences
    types = {t[0] for t in prefs.get_device_types(bpy.context)}
    if backend not in types:
        return []
    devices = prefs.get_devices_for_type(backend)
    result = [d.name for d in devices if d.type == backend]
    if result and enable:
        prefs.compute_device_type = backend
        for device in devices:
            device.use = device.type == backend
    return result


def devices():
    return {key: names for key in ("OPTIX", "CUDA", "HIP", "METAL", "ONEAPI")
            if (names := gpu(key))}


def choose_device(scene, device):
    if scene.render.engine != "CYCLES":
        if device not in ("AUTO", "SCENE"):
            raise ValueError("Ручной выбор устройства предусмотрен только для Cycles")
        return scene.render.engine
    if device == "SCENE":
        return scene.cycles.device
    if device != "CPU":
        for backend in (devices() if device == "AUTO" else [device]):
            if gpu(backend, enable=True):
                scene.cycles.device = "GPU"
                return backend
        if device != "AUTO":
            raise ValueError(f"Недоступно устройство {device}")
    scene.cycles.device = "CPU"
    return "CPU"


def describe(scene):
    paths = sorted(set(p for p in bpy.utils.blend_paths(absolute=True, packed=False) if p))
    missing = [p for p in paths if not os.path.exists(p)]
    editor = scene.sequence_editor
    strips = list(editor.strips_all) if editor else []
    r = scene.render
    try:
        cast = json.loads(scene.get("bd_cast", "{}"))
    except (TypeError, ValueError):
        cast = None
    return {
        "blender": bpy.app.version_string, "file": bpy.data.filepath,
        "scene": scene.name, "scenes": [s.name for s in bpy.data.scenes],
        "camera": scene.camera.name if scene.camera else None,
        "objects": len(scene.objects),
        "items": [[o.name, o.type] for o in list(scene.objects)[:120]],
        "actions": len(bpy.data.actions), "frames": [scene.frame_start, scene.frame_end],
        "fps": r.fps / r.fps_base, "engine": r.engine,
        "size": [r.resolution_x, r.resolution_y], "percent": r.resolution_percentage,
        "missing": missing, "external": paths,
        "dirty_images": [i.name for i in bpy.data.images if i.is_dirty],
        "autoexec_blocked": bpy.app.autoexec_fail,
        "sound": vse.has_sound(scene),
        "timeline": vse.describe(scene),
        "sequencer_scene": getattr(getattr(bpy.context, "sequencer_scene", None), "name", None),
        "cast": cast,
        "marked": {o.name: o["bd_actor"] for o in scene.objects if isinstance(o.get("bd_actor"), str)},
        "visual_strips": any(st.type != "SOUND" and not st.mute for st in strips),
    }


def build(job, scene):
    dest = Path(job["dest"])
    if dest.exists() or dest.suffix.lower() != ".blend":
        raise FileExistsError(dest)
    if job.get("edit"):
        vse.build(Path(job["edit"]), separate=bool(job.get("source")))
    if job.get("script"):
        script = Path(job["script"])
        runpy.run_path(str(script), init_globals={
            "bpy": bpy, "stage": stage, "scene": scene, "ROOT": script.parent,
            "OUT": dest.parent}, run_name="__main__")
    scene = bpy.context.scene
    if job.get("pack"):
        bpy.ops.file.pack_all()
    if dest.exists():
        raise FileExistsError(dest)
    scene.frame_set(scene.frame_start)
    result = bpy.ops.wm.save_as_mainfile(filepath=str(dest), relative_remap=True)
    if "FINISHED" not in result or not dest.is_file():
        raise RuntimeError("Blender не сохранил проект")
    return describe(scene)


def render(job, scene):
    r = scene.render
    folder = Path(job["folder"])
    still = job["still"]
    if not still:
        stage.frame_rate(r.fps / r.fps_base)
    if job.get("engine"):
        r.engine = job["engine"]
    if job.get("samples"):
        if r.engine != "CYCLES":
            raise ValueError("--samples применяется к Cycles")
        scene.cycles.samples = job["samples"]
    if job.get("percent"):
        r.resolution_percentage = job["percent"]
    backend = choose_device(scene, job["device"])
    state = describe(scene)
    if state["missing"]:
        raise ValueError("Недоступны зависимости: " + repr(state["missing"][:8]))
    if not scene.camera and not (r.use_sequencer and state["visual_strips"]):
        raise ValueError("Не назначена камера и нет видеоряда в монтажном редакторе")
    if r.use_multiview:
        raise ValueError("Для стереорендера нужен отдельный вывод по видам")
    first = scene.frame_start if job.get("start") is None else job["start"]
    last = scene.frame_end if job.get("end") is None else job["end"]
    if still:
        last = first
    if first > last or (first < 0 and not still):
        raise ValueError("Для видео укажите возрастающий диапазон неотрицательных кадров")
    scene.frame_start, scene.frame_end = first, last
    if (scene.frame_start, scene.frame_end) != (first, last):
        raise ValueError("Границы выходят за диапазон Blender")
    # В проектах с выводом видео Blender 5.3 разрешает PNG только в режиме изображений.
    if hasattr(r.image_settings, "media_type"):
        r.image_settings.media_type = "IMAGE"
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGBA" if still else "RGB"
    r.image_settings.color_depth = "8"
    r.use_file_extension = True
    r.use_overwrite = True
    if hasattr(r, "save_output"):
        r.save_output = True
    if r.use_border and r.use_crop_to_border and not still:
        raise ValueError("Отключите обрезку по области для полноразмерного видео")
    # В копии для рендера не писать побочные выходы узлов по старым путям.
    for tree in bpy.data.node_groups:
        if tree and tree.type == "COMPOSITING":
            for node in tree.nodes:
                if node.type == "OUTPUT_FILE":
                    node.mute = True
    settings = {k: job[k] for k in ("source", "fingerprint", "scene", "engine", "samples", "percent", "device", "still")}
    settings.update({"version": bpy.app.version_string, "start": first, "end": last,
                     "backend": backend, "fps": state["fps"], "dependencies": [
                         [p, os.stat(p).st_size, os.stat(p).st_mtime_ns] for p in state["external"]
                     ]})
    manifest = folder / "render.json"
    if manifest.exists():
        if not job["resume"] or json.loads(manifest.read_text(encoding="utf-8")) != settings:
            raise ValueError("Сцена или параметры изменились. Выберите новое имя вывода.")
    else:
        if any(folder.iterdir()):
            raise ValueError("Рабочая папка не пуста и не содержит описания рендера")
        with manifest.open("x", encoding="utf-8") as stream:
            json.dump(settings, stream, ensure_ascii=False, indent=2)
    scene.frame_step = 1
    rendered = 0
    for index, frame in enumerate(range(first, last + 1), start=1):
        path = folder / f"{index:07d}.png"
        checksum = path.with_suffix(".sha256")
        if job["resume"] and path.is_file() and checksum.is_file():
            if hashlib.sha256(path.read_bytes()).hexdigest() == checksum.read_text(encoding="ascii"):
                continue
        scene.frame_set(frame)
        part = folder / f"_frame_{uuid.uuid4().hex}.png"
        # В Blender 5.x render.filepath разбирает фигурные скобки как шаблон.
        # У save_render путь буквальный, в том числе внутри песочницы Windows.
        status = bpy.ops.render.render(write_still=False, scene=scene.name)
        if "FINISHED" not in status:
            raise RuntimeError(f"Ошибка рендера кадра {frame}")
        bpy.data.images["Render Result"].save_render(filepath=str(part), scene=scene)
        if not part.is_file():
            raise RuntimeError(f"Нет результата для кадра {frame}")
        part.replace(path)
        if checksum.is_symlink():
            raise ValueError("Ссылка вместо контрольной суммы")
        checksum.write_text(hashlib.sha256(path.read_bytes()).hexdigest(), encoding="ascii")
        rendered += 1
        print(f"BD_FRAME {frame}/{last}", flush=True)
    audio = None
    if not still and state["sound"] and job["mix"]:
        audio = str(folder / "mix.wav")
        if "FINISHED" not in bpy.ops.sound.mixdown(filepath=audio, check_existing=False,
                                                   container="WAV", codec="PCM", format="S16"):
            raise RuntimeError("Не удалось свести звук")
    width, height = (int(n * r.resolution_percentage / 100) for n in state["size"])
    return {"frames": last - first + 1, "rendered": rendered, "fps": state["fps"],
            "size": [width, height], "backend": backend, "audio": audio,
            "autoexec_blocked": bpy.app.autoexec_fail}


def main():
    config = Path(sys.argv[sys.argv.index("--") + 1])
    job = json.loads(config.read_text(encoding="utf-8"))
    action = job["action"]
    if action == "doctor":
        return {"blender": bpy.app.version_string, "path": bpy.app.binary_path,
                "python": sys.version.split()[0], "cycles": devices()}
    if job.get("source"):
        if Path(bpy.data.filepath).resolve() != Path(job["source"]).resolve():
            raise ValueError("Открыт неожиданный файл")
    elif action == "build":
        bpy.ops.wm.read_factory_settings(use_empty=True)
    if job.get("scene"):
        bpy.context.window.scene = bpy.data.scenes[job["scene"]]
    scene = bpy.context.scene
    if action == "inspect":
        return describe(scene)
    if action == "build":
        return build(job, scene)
    if action == "render":
        return render(job, scene)
    raise ValueError(action)


if __name__ == "__main__":
    print("BD_RESULT " + json.dumps(main(), ensure_ascii=True), flush=True)
