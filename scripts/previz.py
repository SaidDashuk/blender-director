"""Процедурные метки для копии превиза. Выполнять в Blender через run --script."""
import json
from math import gcd
import re

import bpy

COLORS = {
    "чёрный": "#111421", "белый": "#FAFAF5", "жёлтый": "#FFDC18",
    "синий": "#1668FF", "голубой": "#35DBFF", "красный": "#EC1630",
    "зелёный": "#20ED63", "оранжевый": "#FF7715", "фиолетовый": "#922DDB",
}
PATTERNS = {
    "bands": "горизонтальные полосы", "vertical": "вертикальные полосы",
    "diagonal": "косые полосы", "dots": "крупные точки", "checks": "клетка",
}


def _hex(color):
    code = COLORS.get(color, color)
    if not re.fullmatch("#[a-fA-F0-9]{6}", code):
        raise ValueError(f"Укажите название цвета из COLORS или #RRGGBB вместо {color!r}")
    return code.upper()


def _rgba(color):
    def linear(x):
        return x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4

    rgb = bytes.fromhex(_hex(color)[1:])
    return tuple(linear(x / 255) for x in rgb) + (1.,)


def validate(cast):
    used = set()
    if not isinstance(cast, dict) or not cast:
        raise ValueError("Нужен непустой словарь персонажей")
    for key, entry in cast.items():
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", key):
            raise ValueError(f"Некорректный ID {key!r}")
        if set(entry) - {"role", "pattern", "colors", "reference"}:
            raise ValueError(f"{key}: неизвестное поле карточки")
        for field in ("role", "reference"):
            value = entry.get(field)
            if value is None and field == "reference":
                continue
            if not isinstance(value, str) or not value.strip() or len(value.splitlines()) > 1:
                raise ValueError(f"{key}: проверьте {field}")
        pattern = entry["pattern"]
        if pattern not in PATTERNS:
            raise ValueError(f"{key}: неизвестный узор {pattern!r}")
        first, second = map(_hex, entry["colors"])
        signature = (pattern, *sorted((first, second)))
        if first == second or signature in used:
            raise ValueError(f"{key}: одинаковые цвета или повтор метки")
        used.add(signature)


def legend(cast):
    """Текст для передачи вместе с роликом и отдельно приложенными фото."""
    validate(cast)
    lines = ["Сохраняй движения, позы, порядок появления и траектории из превиза.",
             "После пересечений и склеек сохраняй соответствия по меткам."]
    for key, card in cast.items():
        a, b = card["colors"]
        pattern = PATTERNS[card["pattern"]]
        photo = card.get("reference") or "фото не назначено"
        lines.append(f"{key} — {card['role']}. {pattern.capitalize()}. "
                     f"Фон — {a}, рисунок — {b}. Референс — {photo}.")
    lines.append("Замени технические метки внешностью и одеждой из назначенных референсов. "
                 "Не переноси служебные узоры и идентификаторы в итоговый кадр.")
    return "\n".join(lines) + "\n"


def _material(key, card):
    mat = bpy.data.materials.new("Превиз • " + key)
    mat.use_nodes = True
    mat.cycles.emission_sampling = "NONE"
    tree = mat.node_tree
    tree.nodes.clear()

    def node(name, x, y=0):
        n = tree.nodes.new("ShaderNode" + name)
        n.location = (x, y)
        return n

    coord = node("TexCoord", -1050).outputs["Generated"]
    pattern = card["pattern"]
    if pattern == "dots":
        # Центры регулярных ячеек на гранях ограничивающего параллелепипеда.
        grid = node("TexVoronoi", -620)
        grid.inputs["Scale"].default_value = 4
        grid.inputs["Randomness"].default_value = 0
        tree.links.new(coord, grid.inputs["Vector"])
        test = node("Math", -360)
        test.operation = "LESS_THAN"
        tree.links.new(grid.outputs["Distance"], test.inputs[0])
        test.inputs[1].default_value = .34
        mask = test.outputs[0]
    elif pattern == "checks":
        grid = node("TexChecker", -620)
        grid.inputs["Scale"].default_value = 5
        tree.links.new(coord, grid.inputs["Vector"])
        mask = grid.outputs["Fac"]
    else:
        dot = node("VectorMath", -840)
        dot.operation = "DOT_PRODUCT"
        dot.inputs[1].default_value = {
            "bands": (0, 0, 4), "vertical": (4, 4, 0), "diagonal": (3, 3, 3)
        }[pattern]
        tree.links.new(coord, dot.inputs[0])
        phase = node("Math", -610)
        phase.operation = "FRACT"
        tree.links.new(dot.outputs["Value"], phase.inputs[0])
        test = node("Math", -370)
        test.operation = "GREATER_THAN"
        test.inputs[1].default_value = .5
        tree.links.new(phase.outputs[0], test.inputs[0])
        mask = test.outputs[0]
    paint = node("MixRGB", -130)
    tree.links.new(mask, paint.inputs[0])
    paint.inputs[1].default_value, paint.inputs[2].default_value = map(_rgba, card["colors"])
    # Сохраняем объём без источников света и трассировки теней.
    normal = node("NewGeometry", -600, -520)
    facing = node("VectorMath", -365, -520)
    facing.operation = "DOT_PRODUCT"
    facing.inputs[1].default_value = (-.38, -.48, .79)
    tree.links.new(normal.outputs["Normal"], facing.inputs[0])
    level = node("Math", -130, -360)
    level.operation = "MULTIPLY_ADD"
    tree.links.new(facing.outputs["Value"], level.inputs[0])
    level.inputs[1].default_value = .24
    level.inputs[2].default_value = .76
    light = node("Emission", 120)
    tree.links.new(level.outputs[0], light.inputs["Strength"])
    tree.links.new(paint.outputs[0], light.inputs["Color"])
    tree.links.new(light.outputs[0], node("OutputMaterial", 370).inputs["Surface"])
    mat.diffuse_color = _rgba(card["colors"][1])
    return mat

def mark(scene, cast, parts, *, keep_materials=False):
    """Записать ID. Для готовых узоров keep_materials=True сохраняет материалы одежды."""
    report = legend(cast)
    if not parts or not set(parts) <= set(cast):
        raise ValueError("Укажите участников плана из реестра")
    prior = json.loads(scene.get("bd_cast", "{}"))
    if any(cast.get(key) != card for key, card in prior.items()):
        raise ValueError("Изменилась уже назначенная карточка. Пересоберите копию из чистой сцены")
    seen = set()
    for key, objects in parts.items():
        if not isinstance(objects, (list, tuple)) or not objects:
            raise ValueError(f"{key}: нет сеток")
        for obj in objects:
            if (obj.type != "MESH" or obj.library or obj.data.library or
                    obj.name not in scene.objects or len(obj.users_scene) > 1):
                raise ValueError(f"{obj.name}: нужна локальная сетка одной сцены")
            if obj in seen or obj.get("bd_actor", key) != key:
                raise ValueError(f"{obj.name}: проверьте принадлежность участнику")
            seen.add(obj)
    for key, objects in parts.items():
        mat = None if keep_materials else _material(key, cast[key])
        for obj in objects:
            obj["bd_actor"] = key
            if keep_materials:
                continue
            if not obj.material_slots:
                if obj.data.users > 1:
                    obj.data = obj.data.copy()
                obj.data.materials.append(mat)
            for slot in obj.material_slots:
                slot.link = "OBJECT"
                slot.material = mat
    scene["bd_cast"] = json.dumps(cast, ensure_ascii=False)
    sheet = bpy.data.texts.new("Метки • " + scene.name)
    sheet.write(report)
    return report


def _fit(r, max_side):
    if type(max_side) is not int or max_side < 16:
        raise ValueError("Укажите длину стороны в пикселях или None")
    width, height = r.resolution_x, r.resolution_y
    common = gcd(width, height)
    a, b = width // common, height // common
    factor = int(min(common * r.resolution_percentage / 100, max_side // max(a, b)))
    factor -= factor % 2
    if min(a, b) * factor < 4:
        raise ValueError("Не получается сохранить пропорции и чётные стороны. Укажите max_side=None")
    r.resolution_x, r.resolution_y = a * factor, b * factor
    r.resolution_percentage = 100


def draft(scene, samples=8, engine="CYCLES", max_side=960):
    """Отдельный технический вид. Меняет рендер, поэтому работай в копии."""
    if engine not in {"CYCLES", "BLENDER_EEVEE"} or type(samples) is not int or samples < 1:
        raise ValueError("Нужны CYCLES или BLENDER_EEVEE и положительное число сэмплов")
    r = scene.render
    if max_side is not None:
        _fit(r, max_side)
    r.engine = engine
    if engine == "CYCLES":
        scene.cycles.samples = samples
        scene.cycles.use_denoising = False
        scene.cycles.use_adaptive_sampling = False
        scene.cycles.max_bounces = 0
        scene.render.use_persistent_data = True
    else:
        scene.eevee.taa_render_samples = samples
        scene.eevee.use_shadows = False
        scene.eevee.use_raytracing = False
    scene.render.use_compositing = False
    scene.render.image_settings.compression = 12
    scene.render.use_motion_blur = False
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0
    scene.view_settings.gamma = 1


# None сохраняет рендер постановки. Только технические виды получают параметры схемы.
PROFILES = {
    "preview": None,
    "animatic": None,
    "previs": None,
    "3d-previs": None,
    "action-previs": None,
    "cinematic-previs": None,
    "techvis": ("CYCLES", 8, 1280),
    "3d-techvis": ("CYCLES", 8, 1280),
    "techvis-animation": ("CYCLES", 8, 1280),
    "3d-set-layout": ("CYCLES", 8, 1920),
    "camera-layout": ("CYCLES", 8, 1920),
    "blocking-diagram": ("CYCLES", 8, 1920),
    "lighting-diagram": ("CYCLES", 8, 1920),
}


def configure(scene, profile):
    """Профиль нового плана до добавления полос VSE. Монтаж изображений не требует 3D."""
    if scene.sequence_editor and scene.sequence_editor.strips:
        raise ValueError("Задавайте профиль на исходном плане до сборки VSE")
    import stage
    profile = stage.profile_name(profile)
    if profile not in PROFILES and profile != "cinematic":
        raise ValueError(f"Неизвестный профиль: {profile}")
    r = scene.render
    current = r.fps / r.fps_base
    rate = stage.frame_rate(current if scene.get("bd_explicit_fps") else None, profile)
    if rate != current:
        if scene.timeline_markers or bpy.data.actions or scene.animation_data:
            raise ValueError("Задайте stage.setup(..., profile=...) до анимации или пересчитайте ключи по времени")
        seconds = scene.get("bd_seconds", (scene.frame_end - scene.frame_start + 1) / current)
        scene.frame_end = scene.frame_start + max(1, round(seconds * rate)) - 1
        r.fps, r.fps_base = rate, 1
    if profile == "cinematic":
        if any(o.get("bd_actor") for o in scene.objects):
            raise ValueError("Финальная сцена содержит служебные метки. Возьмите чистую версию")
        scene.render.engine = "BLENDER_EEVEE"
        scene.eevee.taa_render_samples = 64
        scene.eevee.use_shadows = True
        scene.render.use_compositing = True
    elif PROFILES[profile] is not None:
        engine, samples, size = PROFILES[profile]
        draft(scene, samples, engine, size)
    scene["bd_profile"] = profile
