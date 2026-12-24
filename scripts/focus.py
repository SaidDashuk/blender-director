"""Фокус перспективной камеры и раздельное размытие слоёв аниматика в Blender 5.3."""
from bisect import bisect_right
from math import isfinite

import bpy


def _distance(camera, target, graph):
    if type(target) in (float, int):
        value = target
    else:
        pt = target.evaluated_get(graph).matrix_world.translation
        matrix = camera.matrix_world.normalized()
        value = -(matrix.inverted() @ pt).z
    if not isfinite(value) or value <= 0:
        raise ValueError("Фокус должен находиться перед камерой")
    return value


def pull(scene, camera, marks, *, fstop, ease=True):
    """Один план. marks — пары (кадр, объект или осевая дистанция в единицах сцены)."""
    if (scene != bpy.context.scene or camera.type != "CAMERA" or camera.data.type != "PERSP"
            or camera.name not in scene.objects or not isfinite(fstop) or fstop <= 0):
        raise ValueError("Проверьте перспективную камеру активной сцены и диафрагму")
    frames = [frame for frame, target in marks]
    if (not frames or any(type(f) is not int for f in frames)
            or sorted(set(frames)) != frames or frames[0] < scene.frame_start
            or frames[-1] > scene.frame_end):
        raise ValueError("Нужны возрастающие кадры в пределах одного плана")
    for _, target in marks:
        if type(target) not in (float, int) and target.name not in scene.objects:
            raise ValueError("Цель вне сцены")
    if camera.data.users > 1:
        camera.data = camera.data.copy()
    dof = camera.data.dof
    dof.focus_object = None
    dof.use_dof = True
    dof.aperture_fstop = fstop
    old = scene.frame_current, scene.frame_subframe
    distances = {}
    try:
        for f in range(scene.frame_start, scene.frame_end + 1):
            scene.frame_set(f)
            graph = bpy.context.evaluated_depsgraph_get()
            cam = camera.evaluated_get(graph)
            i = max(0, bisect_right(frames, f) - 1)
            a = _distance(cam, marks[i][1], graph)
            if frames[i] < f and i + 1 < len(marks) and marks[i][1] != marks[i+1][1]:
                b = _distance(cam, marks[i+1][1], graph)
                t = (f - frames[i]) / (frames[i+1] - frames[i])
                if ease:
                    t = t * t * (3 - 2 * t)
                a = 1 / ((1 - t) / a + t / b)
            distances[f] = a
        for f, d in distances.items():
            dof.focus_distance = d
            if not dof.keyframe_insert(data_path="focus_distance", frame=f):
                raise RuntimeError(f"Не удалось записать фокус на кадре {f}")
    finally:
        scene.frame_set(old[0], subframe=old[1])
    return distances


def layer(scene, strip, channel, keys):
    """Имитация смены резкости одной плоскости в VSE. Ключи (кадр, сила размытия)."""
    strips = scene.sequence_editor.strips
    if (strip not in list(strips) or strip.type not in {"IMAGE", "MOVIE"}
            or not strip.channel < channel <= 128 or any(
                other.channel == channel and strip.left_handle < other.right_handle
                and other.left_handle < strip.right_handle for other in strips)):
        raise ValueError("Нужна полоса изображения или видео и свободный канал над ней")
    frames = [f for f, radius in keys]
    if not frames or sorted(set(frames)) != frames or any(
            type(f) is not int or not strip.left_handle <= f < strip.right_handle
            or not isfinite(v) or not 0 <= v <= 100 for f, v in keys):
        raise ValueError("Проверьте кадры и силу размытия")
    blur = strips.new_effect("Фокус • " + strip.name, "GAUSSIAN_BLUR", channel,
                             strip.left_handle, input1=strip)
    blur.blend_type = "ALPHA_OVER"
    for f, v in keys:
        blur.size_x = blur.size_y = v
        for path in ("size_x", "size_y"):
            if not blur.keyframe_insert(data_path=path, frame=f):
                raise RuntimeError(f"Не записан ключ {path}")
    return blur
