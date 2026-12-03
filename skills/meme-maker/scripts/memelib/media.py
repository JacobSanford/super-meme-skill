"""Optional ffmpeg backend: video sources in, palette-optimised GIF and MP4 out.

The backend is a native ffmpeg on PATH, or a pinned Docker image when ffmpeg is
absent. Caption drawing stays in Pillow; ffmpeg only decodes and encodes.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

from PIL import Image

VIDEO_FORMATS = {"MP4": ".mp4", "WEBM": ".webm"}
_DEMUXER = {"MP4": "mov", "WEBM": "matroska"}
_TIMEOUT = 120
_backend_cache: dict[str, dict] = {}


class MediaError(Exception):
    """ffmpeg is unavailable or failed."""


def sniff_video(data: bytes) -> str | None:
    """Video container from the file signature."""
    if data[4:8] == b"ftyp":
        return "MP4"
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "WEBM"
    return None


def _quiet(cmd: list[str], timeout: int = 10) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _version(text: str) -> str:
    words = text.split()
    return words[2] if len(words) > 2 and words[:2] == ["ffmpeg", "version"] else "unknown"


def backend(cfg: dict) -> dict:
    """Which ffmpeg serves this process: {'kind': native|docker|none, ...}."""
    image = str(cfg["animation"].get("docker_image") or "")
    wanted = str(cfg["animation"].get("backend") or "auto").lower()
    key = f"{os.environ.get('PATH', '')}|{image}|{wanted}"
    if key in _backend_cache:
        return _backend_cache[key]
    found = {"kind": "none", "version": None,
             "detail": "install ffmpeg, or run `meme.py setup ffmpeg` to pull the Docker image"}
    if wanted == "none":
        found["detail"] = "animation.backend is none"
        image = ""
    if wanted in ("auto", "native") and shutil.which("ffmpeg") and shutil.which("ffprobe"):
        run = _quiet(["ffmpeg", "-version"])
        if run and run.returncode == 0:
            found = {"kind": "native", "version": _version(run.stdout.decode("utf-8", "replace")),
                     "detail": shutil.which("ffmpeg")}
    if found["kind"] == "none" and wanted in ("auto", "docker") and image \
            and shutil.which("docker"):
        run = _quiet(["docker", "image", "inspect", "--format", "{{.Id}}", image])
        if run and run.returncode == 0:
            probe = _quiet(_docker(image, "ffmpeg", [], None) + ["-version"], timeout=30)
            if probe and probe.returncode == 0:
                found = {"kind": "docker", "image": image,
                         "version": _version(probe.stdout.decode("utf-8", "replace")),
                         "detail": image}
    _backend_cache[key] = found
    return found


def _docker(image: str, tool: str, mounts: list[tuple[str, str, str]], workdir) -> list[str]:
    """`docker run` prefix: no network, read-only root, no capabilities, caller's uid."""
    cmd = ["docker", "run", "--rm", "-i", "--network", "none", "--read-only",
           "--cap-drop", "ALL", "--security-opt", "no-new-privileges"]
    if hasattr(os, "getuid"):
        cmd += ["--user", f"{os.getuid()}:{os.getgid()}"]
    for host, inside, mode in mounts:
        cmd += ["-v", f"{host}:{inside}:{mode}"]
    # The image provides /ffmpeg and /ffprobe.
    return cmd + ["--entrypoint", f"/{tool}", image]


def _run(cfg: dict, tool: str, args: list[str], *, source: Path | None = None,
         out_dir: Path | None = None, stdin: bytes | None = None) -> bytes:
    """Run ffmpeg or ffprobe. `{src}` and `{out}` in args become the paths."""
    info = backend(cfg)
    if info["kind"] == "none":
        raise MediaError(f"no ffmpeg available: {info['detail']}")
    if info["kind"] == "docker":
        mounts = []
        if source is not None:
            mounts.append((str(Path(source).resolve()), "/in/src", "ro"))
        if out_dir is not None:
            mounts.append((str(Path(out_dir).resolve()), "/out", "rw"))
        prefix = _docker(info["image"], tool, mounts, out_dir)
        src, out = "/in/src", "/out"
    else:
        prefix, src, out = [tool], str(source), str(out_dir)
    cmd = prefix + [a.replace("{src}", src).replace("{out}", out) for a in args]
    try:
        run = subprocess.run(cmd, input=stdin, capture_output=True, timeout=_TIMEOUT, check=False)
    except subprocess.TimeoutExpired as exc:
        raise MediaError(f"{tool} ran longer than {_TIMEOUT} seconds") from exc
    except OSError as exc:
        raise MediaError(f"{tool} could not start: {exc}") from exc
    if run.returncode != 0:
        tail = run.stderr.decode("utf-8", "replace").strip().splitlines()[-3:]
        raise MediaError(f"{tool} failed: {' | '.join(tail) or 'no error text'}")
    return run.stdout


def _input(fmt: str) -> list[str]:
    """Input options: a fixed demuxer and local files only."""
    return ["-protocol_whitelist", "file,pipe", "-f", _DEMUXER[fmt], "-i", "{src}"]


def probe(cfg: dict, path: Path, fmt: str, count_frames: bool = False) -> dict:
    """Width, height, duration in seconds and frame rate of the first video stream."""
    args = ["-v", "error", "-protocol_whitelist", "file,pipe", "-f", _DEMUXER[fmt],
            "-select_streams", "v:0", "-show_entries",
            "stream=width,height,r_frame_rate,avg_frame_rate,nb_frames,nb_read_frames,duration"
            ":format=duration", "-of", "json"]
    if count_frames:
        args.append("-count_frames")
    try:
        data = json.loads(_run(cfg, "ffprobe", args + ["{src}"], source=path))
        stream = data["streams"][0]
        width, height = int(stream["width"]), int(stream["height"])
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise MediaError(f"{path} holds no readable video stream") from exc

    def number(value):
        try:
            return float(Fraction(str(value)))
        except (ValueError, ZeroDivisionError, TypeError):
            return 0.0
    duration = number(stream.get("duration")) or number(data.get("format", {}).get("duration"))
    rate = number(stream.get("avg_frame_rate")) or number(stream.get("r_frame_rate"))
    frames = int(number(stream.get("nb_read_frames")) or number(stream.get("nb_frames"))
                 or round(duration * rate))
    return {"width": width, "height": height, "duration": round(duration, 3),
            "fps": round(rate, 3), "frames": frames}


def _fit(width: int, height: int, max_dimension: int) -> tuple[int, int]:
    scale = min(1.0, max_dimension / max(width, height))
    return max(1, round(width * scale)), max(1, round(height * scale))


def decode(cfg: dict, path: Path, fmt: str, *, fps: float, max_dimension: int,
           start: float = 0.0, seconds: float | None = None,
           max_frames: int | None = None, size: tuple[int, int] | None = None) -> list:
    """RGB frames at a constant rate, scaled to fit max_dimension."""
    if size is None:
        facts = probe(cfg, path, fmt)
        size = (facts["width"], facts["height"])
    width, height = _fit(size[0], size[1], max_dimension)
    args = ["-v", "error", "-nostdin"]
    if start > 0:
        args += ["-ss", f"{start:.3f}"]
    if seconds is not None:
        args += ["-t", f"{seconds:.3f}"]
    args += _input(fmt) + ["-an", "-sn", "-vf",
                           f"fps={fps:.6f},scale={width}:{height}:flags=lanczos"]
    if max_frames is not None:
        args += ["-frames:v", str(max_frames)]
    args += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    raw = _run(cfg, "ffmpeg", args, source=path)
    step = width * height * 3
    if not raw or len(raw) % step:
        raise MediaError(f"{path}: decoder returned {len(raw)} bytes, expected whole "
                         f"{width}x{height} frames")
    return [Image.frombytes("RGB", (width, height), raw[i:i + step])
            for i in range(0, len(raw), step)]


def encode(cfg: dict, frames: list, frame_ms: float, loop: int, fmt: str,
           quality: int | None = None) -> bytes:
    """Encode equally timed RGB frames as gif or mp4."""
    width, height = frames[0].size
    rate = f"{1000.0 / frame_ms:.6f}"
    args = ["-v", "error", "-nostdin", "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-video_size", f"{width}x{height}", "-framerate", rate, "-i", "pipe:0",
            "-map_metadata", "-1", "-fflags", "+bitexact", "-flags:v", "+bitexact",
            "-threads", "1"]
    if fmt == "gif":
        name = "out.gif"
        args += ["-filter_complex",
                 "split[a][b];[a]palettegen=stats_mode=diff[p];"
                 "[b][p]paletteuse=dither=sierra2_4a:diff_mode=rectangle",
                 "-loop", str(loop), "-f", "gif"]
    elif fmt == "mp4":
        name = "out.mp4"
        # yuv420p needs even sides; the canvas is padded by at most one pixel.
        args += ["-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264", "-preset", "medium",
                 "-crf", str(quality or 23), "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                 "-an", "-f", "mp4"]
    else:
        raise MediaError(f"ffmpeg output is gif or mp4; got {fmt!r}")
    raw = b"".join(frame.convert("RGB").tobytes() for frame in frames)
    with tempfile.TemporaryDirectory(prefix="meme-maker-") as folder:
        _run(cfg, "ffmpeg", args + ["-y", "{out}/" + name], out_dir=Path(folder), stdin=raw)
        return (Path(folder) / name).read_bytes()


def setup(cfg: dict) -> dict:
    """Pull the pinned Docker image. The one place that downloads it."""
    image = str(cfg["animation"].get("docker_image") or "")
    if not image:
        raise MediaError("animation.docker_image is empty")
    if not shutil.which("docker"):
        raise MediaError("docker is absent from PATH; install ffmpeg or Docker")
    try:
        run = subprocess.run(["docker", "pull", image], capture_output=True, timeout=900,
                             check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MediaError(f"docker pull failed: {exc}") from exc
    if run.returncode != 0:
        tail = run.stderr.decode("utf-8", "replace").strip().splitlines()[-2:]
        raise MediaError(f"docker pull failed: {' | '.join(tail)}")
    _backend_cache.clear()
    return backend(cfg)
