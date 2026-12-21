"""Код внутри Blender Lab. Параметры формирует локальный клиент live.py."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import runpy

import bpy


def status():
    ctx = bpy.context
    s = ctx.scene
    active = ctx.view_layer.objects.active
    state = {
        "pid": os.getpid(), "background": bpy.app.background, "version": bpy.app.version_string,
        "file": bpy.data.filepath, "scene": s.name, "scene_uid": s.session_uid,
        "window": ctx.window.as_pointer() if ctx.window else None,
        "view_layer": ctx.view_layer.name, "mode": ctx.mode, "dirty": bpy.data.is_dirty,
        "frame": s.frame_current, "frames": [s.frame_start, s.frame_end],
        "active": active.name if active else None,
        "selected": sorted(o.name for o in ctx.selected_objects),
        "camera": s.camera.name if s.camera else None, "object_count": len(s.objects),
        "items": [[o.name, o.type] for o in list(s.objects)[:100]],
        "dirty_images": [i.name for i in bpy.data.images if i.is_dirty],
        "bridge": getattr(bpy, "_director_bridge", {}).get("port"),
    }
    check = hashlib.sha256(json.dumps(state, sort_keys=True).encode())
    for obj in s.objects:
        check.update(repr((obj.session_uid, obj.name, [tuple(row) for row in obj.matrix_world])).encode())
    state["guard"] = check.hexdigest()
    return state


def perform(request):
    current = status()
    if request["action"] == "status":
        return current
    if request["guard"] != current["guard"]:
        raise RuntimeError("Сеанс, кадр, выделение или сцена изменились. Снова вызовите status.")
    if request["action"] == "stop":
        if not current["bridge"]:
            raise ValueError("Подключение запущено вне скилла. Остановите его у владельца сеанса.")
        bpy._director_bridge["stop"] = True
        return {"stopping": current["bridge"]}
    if current["dirty_images"]:
        raise RuntimeError("Внешние изображения изменены. Сначала сохраните их отдельные копии.")
    if current["mode"] != "OBJECT":
        raise RuntimeError("Для надёжной копии нужно завершить редактирование и перейти в Object Mode")
    backup = Path(request["copy"])
    if not backup.is_absolute() or backup.suffix.lower() != ".blend":
        raise ValueError("Нужен новый абсолютный путь .blend")
    if backup.exists() or backup.is_symlink():
        raise FileExistsError("Копия уже существует. Не повторяйте действие без сверки.")
    backup.parent.mkdir(parents=True, exist_ok=True)
    saved = bpy.ops.wm.save_as_mainfile(filepath=str(backup), copy=True, relative_remap=True)
    if "FINISHED" not in saved or not backup.is_file() or bpy.data.filepath != current["file"]:
        raise RuntimeError("Не удалось подтвердить копию. Правка остановлена.")
    if request["action"] == "apply":
        spec = importlib.util.spec_from_file_location("bd_stage", request["stage"])
        stage = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(stage)
        script = Path(request["script"])
        if hashlib.sha256(script.read_bytes()).hexdigest() != request["script_hash"]:
            raise RuntimeError("Сценарий изменился после запуска")
        runpy.run_path(str(script), init_globals={
            "bpy": bpy, "stage": stage, "scene": bpy.context.scene,
            "ROOT": script.parent, "OUT": backup.parent}, run_name="__main__")
        bpy.context.view_layer.update()
    return {"copy": str(backup), "after": status()}


result = perform(director_request)
