"""Инструменты постановки для сценариев Blender 5.x. Импортировать внутри Blender."""
from fractions import Fraction
from math import radians
from pathlib import Path

import bpy
from mathutils import Vector


def profile_name(profile):
    name = (profile or "").lower().replace("_", "-").replace(" ", "-")
    return "action-previs" if name == "action-preview" else name


def frame_rate(fps=None, profile=None):
    if fps is None:
        return 60 if profile_name(profile) == "action-previs" else 30
    rate = Fraction(str(fps))
    if rate < 24:
        raise ValueError("Минимальная частота видео — 24 кадра/с")
    return float(rate)


def setup(seconds, size=(1920, 1080), fps=None, engine="CYCLES", samples=64, profile=None):
    """Задаёт хронометраж и расчёт текущей сцены, не удаляя её объекты."""
    explicit = fps is not None
    fps = frame_rate(fps, profile)
    if seconds <= 0 or min(size) < 1:
        raise ValueError("Проверьте длительность, частоту и размер кадра")
    scene = bpy.context.scene
    scene["bd_explicit_fps"] = explicit
    scene["bd_seconds"] = float(seconds)
    r = scene.render
    r.resolution_x, r.resolution_y = size
    r.resolution_percentage = 100
    r.fps = round(fps)
    r.fps_base = r.fps / fps
    scene.frame_start = 1
    scene.frame_end = max(1, round(seconds * fps))
    scene.frame_step = 1
    r.engine = engine
    if engine == "CYCLES":
        scene.cycles.samples = samples
        scene.cycles.use_denoising = True
    return scene


def material(name, color, roughness=.36, metallic=0., **inputs):
    """Линейный RGB. Дополнительные параметры — имена входов Principled BSDF."""
    mat = bpy.data.materials.new(name)
    if not mat.use_nodes:
        mat.use_nodes = True
    principled = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    rgba = (*color[:3], 1.) if len(color) == 3 else color
    mat.diffuse_color = rgba
    for key, value in {"Base Color": rgba, "Roughness": roughness,
                       "Metallic": metallic, **inputs}.items():
        principled.inputs[key].default_value = value
    return mat


def surface(obj, mat):
    obj.data.materials.append(mat)
    return obj


def block(name, center, size, mat=None, bevel=0., segments=5):
    """Параллелепипед заданного размера, локальный масштаб 1."""
    bpy.ops.mesh.primitive_cube_add(size=1, location=center)
    obj = bpy.context.object
    obj.name = name
    for v in obj.data.vertices:
        v.co = Vector(a * b for a, b in zip(v.co, size))
    obj.data.update()
    if bevel:
        mod = obj.modifiers.new("Скругление", "BEVEL")
        mod.width = bevel
        mod.segments = segments
        mod.harden_normals = True
        obj.modifiers.new("Нормали", "WEIGHTED_NORMAL")
    return surface(obj, mat) if mat else obj


def anchor(name, pos=(0, 0, 0)):
    obj = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(obj)
    obj.location = pos
    return obj


def aim(obj, target):
    """Точка — фиксированное направление. Объект — слежение при движении."""
    if isinstance(target, bpy.types.Object):
        track = obj.constraints.new("TRACK_TO")
        track.target = target
        track.track_axis = "TRACK_NEGATIVE_Z"
        track.up_axis = "UP_Y"
    else:
        direction = Vector(target) - obj.location
        if direction.length < .000001:
            raise ValueError("Камера или свет находятся в точке прицеливания")
        obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    return obj


def camera(pos, target, lens=50., aperture=None, name="Камера"):
    data = bpy.data.cameras.new(name)
    data.lens = lens
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    obj.location = pos
    aim(obj, target)
    if aperture:
        data.dof.use_dof = True
        data.dof.aperture_fstop = aperture
        if isinstance(target, bpy.types.Object):
            data.dof.focus_object = target
        else:
            data.dof.focus_distance = (Vector(target) - obj.location).length
    bpy.context.scene.camera = obj
    return obj


def area(name, pos, target, power, size, color=(1., 1., 1.)):
    data = bpy.data.lights.new(name, "AREA")
    data.energy, data.color = power, color
    if isinstance(size, (tuple, list)):
        data.shape = "RECTANGLE"
        data.size, data.size_y = size
    else:
        data.shape = "DISK"
        data.size = size
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    obj.location = pos
    return aim(obj, target)


def key(owner, frame, **properties):
    """Записывает свойства объекта, кости в позе, света, камеры или входа узла."""
    for path, value in properties.items():
        setattr(owner, path, value)
        if not owner.keyframe_insert(data_path=path, frame=frame):
            raise RuntimeError(f"Ошибка установки ключа {path}, кадр {frame}")
    return owner


def degrees(x=0, y=0, z=0):
    return tuple(map(radians, (x, y, z)))


def import_model(file, **options):
    """Возвращает только новые объекты. Сохраняет исходную иерархию и риг."""
    path = Path(file).resolve(strict=True)
    extension = path.suffix.lower()
    ops = {".gltf": bpy.ops.import_scene.gltf, ".glb": bpy.ops.import_scene.gltf,
           ".fbx": bpy.ops.import_scene.fbx, ".obj": bpy.ops.wm.obj_import,
           ".stl": bpy.ops.wm.stl_import, ".usd": bpy.ops.wm.usd_import,
           ".usda": bpy.ops.wm.usd_import, ".usdc": bpy.ops.wm.usd_import,
           ".abc": bpy.ops.wm.alembic_import, ".ply": bpy.ops.wm.ply_import}
    if extension not in ops:
        raise ValueError(f"Нужен отдельный импортёр для {extension}")
    before = {obj.as_pointer() for obj in bpy.data.objects}
    status = ops[extension](filepath=str(path), **options)
    new = [obj for obj in bpy.data.objects if obj.as_pointer() not in before]
    if "FINISHED" not in status or not new:
        raise RuntimeError(f"Не удалось импортировать модель {path}")
    return new
