"""Измерения для одного непрерывного плана. Упрощённая прямолинейная оптика."""
from itertools import product
from math import atan, degrees, isclose, isfinite, pi, sqrt

import bpy
from mathutils import Vector


def _aspect(scene):
    r = scene.render
    return r.resolution_x * r.pixel_aspect_x / (r.resolution_y * r.pixel_aspect_y)


def lens(scene, camera, focal_mm, gate_mm):
    """Установить активный участок после кропа в мм. Только центрированная сферическая оптика."""
    width, height = gate_mm
    if camera.type != "CAMERA" or not all(isfinite(n) and n > 0 for n in (width, height, focal_mm)):
        raise ValueError("Проверьте камеру, активное окно и фокусное расстояние")
    if not isclose(width / height, _aspect(scene), rel_tol=.0001):
        raise ValueError("Окно не совпадает с кадром. Уточните режим сенсора, кроп и десквиз")
    if camera.data.users > 1:
        camera.data = camera.data.copy()
    cam = camera.data
    cam.type = "PERSP"
    cam.sensor_fit = "HORIZONTAL"
    cam.sensor_width, cam.sensor_height = width, height
    cam.shift_x = cam.shift_y = 0
    cam.lens = focal_mm
    if not all(isclose(a, b, rel_tol=.00001) for a, b in
               zip((cam.lens, cam.sensor_width, cam.sensor_height), (focal_mm, width, height))):
        raise ValueError("Параметры вне допустимого диапазона Blender")


def _box(obj, graph, scale):
    item = obj.evaluated_get(graph)
    if item.type != "MESH" or not item.data.vertices:
        raise ValueError(f"{obj.name}: задайте непустую сетку габарита")
    pts = [item.matrix_world @ Vector(corner) * scale for corner in item.bound_box]
    return [(min(v), max(v)) for v in zip(*pts)]


def _gap(a, b):
    return sqrt(sum(max(0, x1 - y2, y1 - x2) ** 2
                    for (x1, x2), (y1, y2) in zip(a, b)))


def survey(scene, camera, rig, obstacles, *, source, steps=2, limits=None, base=None):
    """Один план. Метры и секунды. Проверяет точки выборки и мировые габариты AABB."""
    if scene != bpy.context.scene or scene.unit_settings.system != "METRIC":
        raise ValueError("Нужна активная метрическая сцена с проверенным масштабом")
    if not source.strip() or type(steps) is not int or steps < 1:
        raise ValueError("Назовите источник размеров или допущения и укажите число подшагов")
    if not rig or not obstacles or set(rig) & set(obstacles):
        raise ValueError("Задайте раздельные сетки оборудования и препятствий")
    if any(obj.name not in scene.objects for obj in [camera, *rig, *obstacles] + ([base] if base else [])):
        raise ValueError("Все объекты должны быть в измеряемой сцене")
    limits = limits or {}
    fields = {"speed_m_s", "accel_m_s2", "rotation_deg_s", "gap_m"}
    if base:
        fields.add("reach_m")
    if set(limits) - fields or any(not isfinite(v) or v < 0 for v in limits.values()):
        raise ValueError("Неизвестное ограничение, отрицательный предел или отсутствует база")
    r = scene.render
    if r.frame_map_old != r.frame_map_new or r.use_border:
        raise ValueError("Проверьте пересчёт времени и область рендера")
    scale = scene.unit_settings.scale_length
    fps = r.fps / r.fps_base
    hz = fps * steps
    old = (scene.frame_current, scene.frame_subframe)
    rows, warnings = [], []
    previous = orientation = velocity = None
    try:
        for i in range((scene.frame_end - scene.frame_start) * steps + 1):
            frame = scene.frame_start + i // steps
            scene.frame_set(frame, subframe=(i % steps) / steps)
            graph = bpy.context.evaluated_depsgraph_get()
            obj = camera.evaluated_get(graph)
            data = obj.data
            if (scene.camera != camera or data.type != "PERSP" or data.sensor_fit != "HORIZONTAL"
                    or data.shift_x or data.shift_y
                    or not isclose(data.sensor_width / data.sensor_height, _aspect(scene), rel_tol=.0001)):
                raise ValueError("Разделите склейки, сверьте центрированное окно и параметры lens()")
            pos = obj.matrix_world.translation * scale
            rot = obj.matrix_world.to_quaternion().normalized()
            bounds = {o: _box(o, graph, scale) for o in [*rig, *obstacles]}
            gap, part, near = min((_gap(bounds[a], bounds[b]), a.name, b.name)
                                  for a, b in product(rig, obstacles))
            row = {"frame": frame + (i % steps) / steps, "seconds": i / hz,
                   "xyz_m": list(pos), "rotation_wxyz": list(rot), "lens_mm": data.lens,
                   "hfov_deg": degrees(2 * atan(data.sensor_width / (2 * data.lens))),
                   "vfov_deg": degrees(2 * atan(data.sensor_height / (2 * data.lens))),
                   "gap_m": gap, "pair": [part, near]}
            if base:
                origin = base.evaluated_get(graph).matrix_world.translation * scale
                row["reach_m"] = (pos - origin).length
            if previous is not None:
                vel = (pos - previous) * hz
                row["speed_m_s"] = vel.length
                angle = rot.rotation_difference(orientation).angle
                row["rotation_deg_s"] = degrees(min(angle, 2 * pi - angle)) * hz
                if velocity is not None:
                    row["accel_m_s2"] = ((vel - velocity) * hz).length
                velocity = vel
            previous, orientation = pos, rot
            rows.append(row)
            alerts = [k for k, limit in limits.items() if k in row and
                      (row[k] < limit if k == "gap_m" else row[k] > limit)]
            if gap == 0:
                alerts.append("Соприкосновение или перекрытие габаритов")
            if alerts:
                warnings.append({"frame": row["frame"], "check": alerts, "pair": row["pair"]})
    finally:
        scene.frame_set(old[0], subframe=old[1])
    return {"source": source, "camera": camera.name, "fps": fps, "steps": steps,
            "meters_per_unit": scale, "limits": limits,
            "unverified": sorted(k for k in fields if k not in limits or k not in rows[-1]),
            "scope": "Выборочные замеры центра камеры и габаритов AABB. "
                     "Вне выборки движение не проверено. Требуется проверка специалистом на площадке.",
            "warnings": warnings, "samples": rows}


def view(scene, plane, center, width_m, distance_m):
    """Добавить обзорную камеру без замены съёмочной. Центр и размеры задаются в метрах."""
    if scene.unit_settings.system != "METRIC" or min(width_m, distance_m) <= 0:
        raise ValueError("Проверьте единицы и размеры вида")
    offset, angles = {
        "top": ((0, 0, 1), (0, 0, 0)),
        "front": ((0, -1, 0), (pi / 2, 0, 0)),
        "side": ((1, 0, 0), (pi / 2, 0, pi / 2)),
    }[plane]
    unit = scene.unit_settings.scale_length
    data = bpy.data.cameras.new("Схема • " + plane)
    data.type = "ORTHO"
    data.sensor_fit = "HORIZONTAL"
    data.ortho_scale = width_m / unit
    data.clip_start = .001 / unit
    data.clip_end = 3 * distance_m / unit
    obj = bpy.data.objects.new(data.name, data)
    scene.collection.objects.link(obj)
    obj.location = (Vector(center) + Vector(offset) * distance_m) / unit
    obj.rotation_euler = angles
    return obj


def positions(scene, objects, frames):
    """Позиции и ориентация камер, приборов, опор, меток актёров и группы на общих кадрах."""
    if scene != bpy.context.scene or scene.unit_settings.system != "METRIC":
        raise ValueError("Проверьте активную сцену и единицы")
    old = scene.frame_current, scene.frame_subframe
    rows = []
    try:
        for frame in frames:
            scene.frame_set(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            for obj in objects:
                if obj.name not in scene.objects:
                    raise ValueError(f"{obj.name}: объект вне сцены")
                item = obj.evaluated_get(graph)
                mat = item.matrix_world
                row = dict(frame=frame, name=obj.name, type=item.type,
                           xyz_m=list(mat.translation * scene.unit_settings.scale_length),
                           rotation_wxyz=list(mat.to_quaternion().normalized()))
                if item.type == "CAMERA":
                    row.update(lens_mm=item.data.lens if item.data.type == "PERSP" else None)
                if item.type == "LIGHT":
                    row.update(light=item.data.type)
                    if item.data.type == "SPOT":
                        row.update(cone_deg=degrees(item.data.spot_size))
                    if item.data.type == "AREA":
                        row.update(spread_deg=degrees(item.data.spread))
                if item.type == "CAMERA" or (item.type == "LIGHT" and item.data.type != "POINT"):
                    row.update(direction=list(mat.to_quaternion() @ Vector((0, 0, -1))))
                rows.append(row)
    finally:
        scene.frame_set(old[0], subframe=old[1])
    return rows
