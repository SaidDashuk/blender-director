"""Локальный запуск Blender, сборка ролика и независимая проверка результата."""
import argparse
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def executable(name, override=None):
    if override:
        result = shutil.which(override)
        if not result or not Path(result).is_file():
            raise FileNotFoundError(override)
        return str(Path(result).resolve())
    result = shutil.which(name)
    if result:
        return result
    if name == "blender":
        if os.name == "nt":
            root = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Blender Foundation"
            found = sorted(root.glob("Blender */blender.exe"), reverse=True)
        else:
            found = [Path("/Applications/Blender.app/Contents/MacOS/Blender"), Path("/snap/bin/blender")]
        for item in found:
            if item.is_file():
                return str(item)
    raise FileNotFoundError(f"Не найден {name}. Укажите путь или добавьте в PATH.")


def command(args):
    proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode:
        raise RuntimeError((proc.stderr + proc.stdout).decode("utf-8", "replace")[-1800:])
    return proc.stdout.decode("utf-8", "replace")


def blender(binary, action, **data):
    args = [binary, "--background", "--factory-startup", "--disable-autoexec"]
    if data.get("source"):
        args.append(str(data["source"]))
    args += ["--python-exit-code", "7", "--python", str(HERE / "worker.py"), "--"]
    with tempfile.TemporaryDirectory(prefix="bd-job-") as folder:
        cfg = Path(folder) / "job.json"
        cfg.write_text(json.dumps(dict(data, action=action), default=str), encoding="utf-8")
        process = subprocess.Popen([*args, str(cfg)], stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                   errors="replace")
        result, lines = None, []
        try:
            for line in process.stdout:
                if line.startswith("BD_RESULT "):
                    result = json.loads(line[10:])
                elif line.startswith("BD_FRAME "):
                    print(line.strip(), file=sys.stderr, flush=True)
                else:
                    lines = lines[-38:] + [line.rstrip()]
            if process.wait() or result is None:
                raise RuntimeError("\n".join(lines))
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait()
            process.stdout.close()
    return result


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def verify(file, frames=None, fps=None, size=None, sound=None):
    probe, ff = executable("ffprobe"), executable("ffmpeg")
    streams = json.loads(command([probe, "-v", "error", "-count_frames", "-show_streams",
                                  "-show_format", "-of", "json", str(file)]))
    tracks = streams["streams"]
    video = next((s for s in tracks if s["codec_type"] == "video"), None)
    if not video:
        raise ValueError("В файле нет видео")
    count = int(video.get("nb_read_frames", 0))
    actual_size = [video["width"], video["height"]]
    actual_fps = float(Fraction(video["avg_frame_rate"]))
    duration = float(video.get("duration") or streams["format"]["duration"])
    audio = next((s for s in tracks if s["codec_type"] == "audio"), None)
    if count < 1 or duration <= 0 or (frames is not None and count != frames):
        raise ValueError(f"Число кадров {count}, ожидалось {frames}")
    if fps and (not math.isclose(actual_fps, fps, rel_tol=.0001) or
                abs(duration - count / fps) > max(.002, .51 / fps)):
        raise ValueError("Частота или длительность отличаются от задания")
    if size and list(size) != actual_size:
        raise ValueError(f"Разрешение {actual_size}, ожидалось {size}")
    if sound is not None and (audio is not None) != sound:
        raise ValueError("Неверный состав звуковых дорожек")
    if audio and sound and abs(float(audio.get("duration", duration)) - duration) > .1:
        raise ValueError(f"Длительность аудио {audio['duration']} отличается от видео {duration}")
    command([ff, "-nostdin", "-v", "error", "-xerror", "-i", str(file),
             "-map", "0:v:0", "-map", "0:a?", "-f", "null", "-"])
    return {"frames": count, "seconds": duration, "fps": actual_fps, "size": actual_size,
            "video": video["codec_name"], "audio": audio["codec_name"] if audio else None,
            "decoded": True}


def encode(folder, out, report, audio):
    rate = str(Fraction(report["fps"]).limit_denominator(100100))
    if any(n % 2 for n in report["size"]):
        raise ValueError("Для H.264 4:2:0 нужны чётные ширина и высота после масштабирования")
    with tempfile.TemporaryDirectory(prefix="encode-", dir=folder) as tmp:
        part = Path(tmp) / out.name
        args = [executable("ffmpeg"), "-nostdin", "-v", "error", "-n", "-xerror",
                "-framerate", rate, "-start_number", "1", "-i", str(folder / "%07d.png")]
        if audio:
            args += ["-i", str(audio), "-map", "0:v:0", "-map", "1:a:0",
                     "-af", "apad", "-t", f"{report['frames'] / report['fps']:.9f}",
                     "-c:a", "aac", "-b:a", "192k"]
        else:
            args += ["-map", "0:v:0", "-an"]
        args += ["-c:v", "libx264", "-crf", "17", "-pix_fmt", "yuv420p", "-movflags",
                 "+faststart", str(part)]
        command(args)
        checked = verify(part, report["frames"], report["fps"], report["size"], bool(audio))
        publish(part, out)
    return checked


def publish(source, out):
    with source.open("rb") as src, out.open("xb") as dest:
        shutil.copyfileobj(src, dest)
    if digest(source) != digest(out):
        raise IOError("Не совпала контрольная сумма результата")


def inspect(binary, path, scene):
    return blender(binary, "inspect", source=path, scene=scene)


def positive(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("Нужно положительное число")
    return number


def arguments(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--blender", default=os.getenv("BLENDER_EXE"))
    sub = p.add_subparsers(dest="action", required=True)
    sub.add_parser("doctor", help="Проверить запуск Blender, устройства Cycles и кодеки")
    check = sub.add_parser("verify", help="Проверить готовое видео")
    check.add_argument("file", type=Path)
    check.add_argument("--frames", type=positive)
    check.add_argument("--fps", type=float)
    check.add_argument("--size", type=positive, nargs=2)
    check.add_argument("--sound", action="store_true", default=None)
    info = sub.add_parser("inspect", help="Открыть файл в фоне и проверить состав")
    info.add_argument("file", type=Path)
    info.add_argument("--scene")
    run = sub.add_parser("run", help="Создать, изменить или рассчитать проект")
    run.add_argument("--source", type=Path)
    setup = run.add_mutually_exclusive_group()
    setup.add_argument("--script", type=Path)
    setup.add_argument("--edit", type=Path, help="Собрать новую монтажную сцену из плана JSON (Blender 5.3)")
    run.add_argument("--scene")
    run.add_argument("--out", type=Path, default=Path("video.mp4"))
    run.add_argument("--pack", action="store_true")
    run.add_argument("--start", type=int)
    run.add_argument("--end", type=int)
    run.add_argument("--percent", type=positive)
    run.add_argument("--engine", choices=["CYCLES", "BLENDER_EEVEE", "BLENDER_WORKBENCH"])
    run.add_argument("--device", default="AUTO",
                     choices=["AUTO", "CPU", "OPTIX", "CUDA", "HIP", "METAL", "ONEAPI", "SCENE"])
    run.add_argument("--samples", type=positive)
    run.add_argument("--resume", action="store_true")
    audio = run.add_mutually_exclusive_group()
    audio.add_argument("--audio", type=Path)
    audio.add_argument("--silent", action="store_true")
    return p.parse_args(argv)


def run_job(binary, a):
    out = a.out.resolve()
    ext = out.suffix.lower()
    if ext not in {".mp4", ".png", ".blend"}:
        raise ValueError("Поддерживаются .mp4, .png и .blend. Для другого результата используйте отдельный экспорт.")
    if out.exists():
        raise FileExistsError(f"Результат уже есть, задайте новое имя: {out}")
    if not (a.source or a.script or a.edit):
        raise ValueError("Укажите --source, --script или --edit")
    if a.edit and a.scene:
        raise ValueError("--edit создаёт новую сцену. Задайте её имя в плане, без --scene")
    source = a.source.resolve(strict=True) if a.source else None
    script = a.script.resolve(strict=True) if a.script else None
    edit = a.edit.resolve(strict=True) if a.edit else None
    audio = a.audio.resolve(strict=True) if a.audio else None
    if source and source.suffix.lower() != ".blend":
        raise ValueError("Входной проект должен быть .blend")
    if script and script.suffix.lower() != ".py":
        raise ValueError("Сценарий должен быть файлом .py")
    if edit and edit.suffix.lower() != ".json":
        raise ValueError("Монтажный план должен быть файлом .json")
    if a.resume and (script or edit or a.pack or ext == ".blend"):
        raise ValueError("Продолжайте с сохранённым --source без --script, --edit и --pack")
    if ext != ".mp4" and (audio or a.silent or a.end is not None):
        raise ValueError("Звук и --end относятся к видео")
    if ext == ".blend" and (a.start is not None or a.samples or a.percent or a.engine or a.device != "AUTO"):
        raise ValueError("Параметры рендера не изменяют .blend. Задайте их внутри сценария.")
    if ext == ".mp4":
        executable("ffmpeg")
        executable("ffprobe")
    out.parent.mkdir(parents=True, exist_ok=True)
    work = out.parent / (out.name + ".work")
    if ext != ".blend":
        if work.is_symlink():
            raise ValueError("Рабочая папка не должна быть ссылкой")
        if a.resume:
            if not (work / "frames" / "render.json").is_file():
                raise ValueError("Нет данных для продолжения")
        else:
            work.mkdir()
    if script or edit or a.pack or ext == ".blend":
        project = out if ext == ".blend" else work / "scene.blend"
        saved = blender(binary, "build", source=source, script=script, edit=edit,
                        scene=a.scene if source else None, dest=project, pack=a.pack)
        source = project
        if saved["dirty_images"]:
            print("Проверьте несохранённые изображения:", saved["dirty_images"], file=sys.stderr)
    state = inspect(binary, source, a.scene)
    if state["missing"] or state["autoexec_blocked"]:
        raise ValueError("Требуется проверка зависимостей или драйверов: " +
                         json.dumps(state, ensure_ascii=False))
    if ext == ".blend":
        return state
    frames = work / "frames"
    frames.mkdir(exist_ok=a.resume)
    if frames.is_symlink():
        raise ValueError("Недопустимая ссылка на кадры")
    opts = {k: getattr(a, k) for k in ("scene", "engine", "samples", "percent", "device",
                                        "start", "end", "resume")}
    report = blender(binary, "render", folder=frames, source=source, fingerprint=digest(source),
                     still=ext == ".png", mix=not (audio or a.silent), **opts)
    result = {"output": str(out), "project": str(source), "render": report}
    if ext == ".png":
        publish(frames / "0000001.png", out)
    else:
        result["verify"] = encode(frames, out, report, audio or report["audio"])
    return result


def main(argv=None):
    a = arguments(argv)
    if a.action == "verify":
        return verify(a.file.resolve(strict=True), a.frames, a.fps, a.size, a.sound)
    binary = executable("blender", a.blender)
    if a.action == "doctor":
        report = blender(binary, "doctor")
        for name in ("ffmpeg", "ffprobe"):
            try:
                report[name] = command([executable(name), "-version"]).splitlines()[0]
            except FileNotFoundError:
                report[name] = None
        if report["ffmpeg"]:
            encoders = command([executable("ffmpeg"), "-hide_banner", "-encoders"])
            report["encoders"] = {name: name in encoders.split() for name in ("libx264", "aac")}
        return report
    if a.action == "inspect":
        return inspect(binary, a.file.resolve(strict=True), a.scene)
    return run_job(binary, a)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=False, indent=2))
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        sys.exit(f"Ошибка: {exc}")
