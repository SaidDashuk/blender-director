"""Монтаж в Blender 5.3. Границы на шкале [at, at + length), in от нуля."""
import stage
import json
from math import isclose, isfinite

import bpy


def has_sound(scene, seen=None):
    if seen is None:
        seen = set()
    if scene in seen:
        return False
    seen.add(scene)
    if any(o.type == "SPEAKER" and o.data.sound for o in scene.objects):
        return True
    ed = scene.sequence_editor
    return bool(ed and any(
        not st.mute and (st.type == "SOUND" or
                         (st.type == "SCENE" and st.scene and (st.volume or not st.get("bd_picture_only"))
                          and has_sound(st.scene, seen)))
        for st in ed.strips_all))


def describe(scene):
    editor = scene.sequence_editor
    if not editor:
        return []
    result = []
    for st in editor.strips_all:
        row = dict(id=st.name, kind=st.type, channel=st.channel, at=st.left_handle,
                   end_exclusive=st.right_handle, length=st.duration, mute=st.mute,
                   lock=st.lock, content_start=st.content_start, content_length=st.content_duration)
        if st.type == "SOUND" and st.sound:
            row.update(file=st.sound.filepath, volume=st.volume)
        if st.type == "MOVIE":
            row.update(file=st.filepath, fps=st.fps)
        if st.type == "IMAGE" and st.elements:
            row.update(file=st.directory + st.elements[0].filename, count=len(st.elements))
        if st.type == "TEXT":
            row.update(text=st.text)
        if st.type == "SCENE" and st.scene:
            row.update(scene=st.scene.name, source=st.scene_input)
        if getattr(st, "input_count", 0):
            row.update(inputs=[item.name for item in
                               (getattr(st, "input_1", None), getattr(st, "input_2", None)) if item])
        result.append(row)
    return result


def _fields(row, keys):
    if not isinstance(row, dict):
        raise ValueError("Ожидался объект JSON")
    extra = set(row) - set(keys.split())
    if extra:
        raise ValueError(f"Неизвестные поля {row.get('id', '')}: {sorted(extra)}")


def _int(value, low=1, high=1048574):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"Ожидалось целое число от {low} до {high}, получено {value!r}")
    return value


def _num(value, high):
    if type(value) not in (int, float) or not isfinite(value) or not 0 <= value <= high:
        raise ValueError(f"Вне диапазона от 0 до {high}: {value!r}")
    return value


def _path(root, file):
    path = (root / file).resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"Не файл: {path}")
    return str(path)


def _gain(strip, spec):
    level = _num(spec.get("volume", 1), 100)
    up = _int(spec.get("fade_in", 0), 0)
    down = _int(spec.get("fade_out", 0), 0)
    if up + down >= strip.duration:
        raise ValueError(f"{strip.name}: слишком длинные звуковые переходы")
    start, last = strip.left_handle, strip.right_handle - 1
    keys = {}
    if up:
        keys.update({start: 0, start + up: level})
    if down:
        keys.update({last - down: level, last: 0})
    strip.volume = level
    strip.show_waveform = True
    for frame, value in sorted(keys.items()):
        strip.volume = value
        if not strip.keyframe_insert(data_path="volume", frame=frame):
            raise RuntimeError(f"{strip.name}: не записался ключ громкости")


def _media(strips, row, root, rate, start, length, offset):
    name, kind, channel = row["id"], row["kind"], row["channel"]
    base = start - offset
    if kind == "scene":
        source = bpy.data.scenes[row["scene"]]
        if source == bpy.context.scene or not source.camera:
            raise ValueError(f"{name}: нужна другая сцена с камерой")
        st = strips.new_scene(name, source, channel, base)
        st.scene_input = "CAMERA"
        st.volume = 0  # Звук для такого плана размещается явной полосой.
        st["bd_picture_only"] = True
        src, dst = source.render, bpy.context.scene.render
        if src.pixel_aspect_x != src.pixel_aspect_y:
            raise ValueError(f"{name}: для неквадратного пикселя задайте преобразование через --script")
        ratio = min(dst.resolution_x / src.resolution_x, dst.resolution_y / src.resolution_y)
        st.transform.scale_x = st.transform.scale_y = ratio
    else:
        path = _path(root, row["file"])
        if kind == "sound":
            st = strips.new_sound(name, path, channel, base)
        else:
            fit = row.get("fit", "FIT")
            if kind == "image":
                st = strips.new_image(name, path, channel, start, fit_method=fit)
                st.duration = length
                return st
            st = strips.new_movie(name, path, channel, base, fit_method=fit)
    if kind in ("movie", "scene") and not isclose(st.fps, rate, rel_tol=.00001):
        raise ValueError(f"{name}: частота {st.fps} вместо {rate}. Согласуйте FPS до монтажа")
    if offset + length > st.content_duration:
        raise ValueError(f"{name}: выход за исходник ({offset} + {length} > {st.content_duration})")
    st.left_handle = start
    st.right_handle = start + length
    if st.content_start != base:
        raise ValueError(f"{name}: изменилось положение исходника")
    if kind == "sound":
        _gain(st, row)
    return st


def _transition(strips, row, made):
    first, second = (made[key] for key in row["inputs"])
    if (first.type == "SOUND" or second.type == "SOUND"
            or row["channel"] <= max(first.channel, second.channel)
            or not first.left_handle < second.left_handle < first.right_handle < second.right_handle):
        raise ValueError("Для перехода нужны частично перекрывающиеся планы по порядку и канал выше них")
    start, end = second.left_handle, first.right_handle
    st = strips.new_effect(row["id"], row["kind"].upper(), row["channel"], start,
                           input1=first, input2=second)
    return st, start, end


def _generate(strips, row, root, start, length):
    st = strips.new_effect(row["id"], row["kind"].upper(), row["channel"], start, length=length)
    if row["kind"] == "color":
        st.color = [_num(n, 1) for n in row["rgb"]]
    else:
        if not row["text"].strip():
            raise ValueError("Пустой титр")
        st.text = row["text"]
        if st.text != row["text"]:
            raise ValueError("Blender укоротил текст. Разделите титр")
        if "font" in row:
            st.font = bpy.data.fonts.load(_path(root, row["font"]), check_existing=True)
        st.font_size = _int(row.get("font_size", 54), 1, 1000)
        st.location = [_num(n, 1) for n in row.get("location", [.5, .15])]
        st.use_shadow = True
        st.use_outline = True
    return st


_GAIN = "volume fade_in fade_out"
_TYPES = {"movie": "file in fit audio_channel " + _GAIN, "scene": "scene in",
          "image": "file fit", "sound": "file in " + _GAIN, "color": "rgb",
          "text": "text font font_size location"}
_TRANSITIONS = {"cross", "gamma_cross", "wipe"}

def _expand(rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError("Пустой монтажный план")
    for row in rows:
        kind = row["kind"]
        if kind in _TRANSITIONS:
            _fields(row, "id channel kind inputs")
        else:
            if kind not in _TYPES:
                raise ValueError(f"Неизвестный вид полосы {kind!r}")
            _fields(row, "id channel kind at length " + _TYPES[kind])
        yield row
        if kind == "movie":
            if "audio_channel" in row:
                audio = {k: row[k] for k in ("file in at length " + _GAIN).split() if k in row}
                yield dict(audio, id=row["id"] + ".audio", kind="sound", channel=row["audio_channel"])
            elif any(k in row for k in _GAIN.split()):
                raise ValueError("Для управления звуком видео укажите audio_channel")


def assemble(scene, plan, root):
    """Применять только к пустой монтажной шкале. Возвращает созданные полосы по ID."""
    _fields(plan, "name size fps frames strips profile")
    if scene.sequence_editor and scene.sequence_editor.strips:
        raise ValueError("Нужна пустая шкала")
    rate = stage.frame_rate(plan.get("fps"), plan.get("profile"))
    if not 1 <= rate <= 240:
        raise ValueError("Проверьте частоту кадров")
    width, height = plan["size"]
    r = scene.render
    r.resolution_x, r.resolution_y = _int(width, 4, 65536), _int(height, 4, 65536)
    r.resolution_percentage = 100
    r.fps = round(rate)
    r.fps_base = r.fps / rate
    r.use_sequencer = True
    scene.view_settings.view_transform = "Standard"
    scene.frame_start, scene.frame_end = 1, _int(plan["frames"], high=1048573)
    editor = scene.sequence_editor_create()
    strips = editor.strips
    made, occupied, coverage = {}, {}, []
    for row in _expand(plan["strips"]):
        name, kind = row["id"], row["kind"]
        channel = _int(row["channel"], high=128)
        if not name.strip() or name in made:
            raise ValueError(f"Проверьте уникальность ID {name!r}")
        try:
            if kind in _TRANSITIONS:
                item, start, end = _transition(strips, row, made)
            else:
                start, length = _int(row["at"]), _int(row["length"])
                end = start + length
                if end > scene.frame_end + 1:
                    raise ValueError("Полоса выходит за границу монтажа")
                if kind in ("text", "color"):
                    item = _generate(strips, row, root, start, length)
                else:
                    item = _media(strips, row, root, rate, start, length, _int(row.get("in", 0), 0))
            track = occupied.setdefault(channel, [])
            for left, right, prev in track:
                if start < right and left < end:
                    raise ValueError(f"Пересечение с {prev} на канале {channel}")
            track.append((start, end, name))
            if (item.name, item.channel, item.left_handle, item.right_handle) != (name, channel, start, end):
                raise ValueError("Blender изменил ID, канал или границы")
            if kind != "sound":
                coverage.append((start, end))
            made[name] = item
        except (KeyError, RuntimeError, TypeError, ValueError, OSError) as error:
            raise ValueError(f"Полоса {name}: {error}") from error
    cursor = 1
    for start, end in sorted(coverage):
        if start > cursor:
            break
        cursor = max(cursor, end)
    if cursor <= scene.frame_end:
        raise ValueError(f"Нет изображения на кадре {cursor}. Для паузы добавьте color")
    scene.frame_set(1)
    return made


def build(path, separate):
    plan = json.loads(path.read_text(encoding="utf-8-sig"))
    name = plan.get("name", "Монтаж")
    if not name.strip() or (separate and name in bpy.data.scenes):
        raise ValueError("Для новой монтажной сцены нужно свободное имя")
    context = bpy.context
    if separate:
        context.window.scene = bpy.data.scenes.new(name)
    else:
        context.scene.name = name
    if context.scene.name != name:
        raise ValueError("Проверьте длину имени монтажной сцены")
    assemble(context.scene, plan, path.parent)
    context.workspace.sequencer_scene = context.scene
    if not separate:
        area = next((a for a in context.screen.areas if a.type == "VIEW_3D"), None)
        if area:
            area.type = "SEQUENCE_EDITOR"
            area.spaces.active.view_type = "SEQUENCER_PREVIEW"
