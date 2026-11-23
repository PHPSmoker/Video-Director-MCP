"""Analizator wideo i audio dla AI Reżysera: skanowanie, detekcja highlightów, analiza muzyki i storyboardy."""

from __future__ import annotations

import array
import math
import os
import re
import subprocess
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from config import STORYBOARDS_DIR, load_engines

SUBPROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def format_timestamp(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    total_int = int(seconds)
    tenths = int(round((seconds - total_int) * 10))
    if tenths == 10:
        total_int += 1
        tenths = 0
    hrs, rem = divmod(total_int, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs:d}:{mins:02d}:{secs:02d}.{tenths}"
    return f"{mins:02d}:{secs:02d}.{tenths}"


def _natural_sort_key(text: str) -> list[Any]:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", text)]


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\consolab.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _orientation(width: int, height: int) -> str:
    if width <= 0 or height <= 0:
        return "unknown"
    ratio = width / height
    if ratio > 1.15:
        return "landscape"
    if ratio < 0.85:
        return "portrait"
    return "square"


def scan_media_folder(folder_path: str, recursive: bool = False) -> dict[str, Any]:
    """Skanuje folder i zwraca metadane wszystkich plików wideo oraz audio."""
    _, ffmpeg_utils, _ = load_engines()
    folder = Path(folder_path.strip().strip('"').strip("'"))
    if not folder.exists() or not folder.is_dir():
        raise FileNotFoundError(f"Folder nie istnieje: {folder}")

    iterator = folder.rglob("*") if recursive else folder.iterdir()
    video_paths: list[Path] = []
    audio_paths: list[Path] = []
    for p in iterator:
        if not p.is_file():
            continue
        ext = p.suffix.lower()
        if ext in ffmpeg_utils.VIDEO_EXTENSIONS:
            video_paths.append(p)
        elif ext in ffmpeg_utils.AUDIO_EXTENSIONS:
            audio_paths.append(p)

    video_paths.sort(key=lambda p: _natural_sort_key(str(p.relative_to(folder))))
    audio_paths.sort(key=lambda p: _natural_sort_key(str(p.relative_to(folder))))

    videos: list[dict[str, Any]] = []
    audios: list[dict[str, Any]] = []
    errors: list[str] = []

    def _probe_v(p: Path) -> dict[str, Any]:
        meta = ffmpeg_utils.probe_video(p)
        return {
            "name": p.name,
            "path": str(p.resolve()),
            "duration": meta["duration"],
            "duration_fmt": format_timestamp(meta["duration"]),
            "width": meta["width"],
            "height": meta["height"],
            "orientation": _orientation(meta["width"], meta["height"]),
            "fps": meta["fps"],
            "has_audio": meta["has_audio"],
            "codec": meta["codec"],
            "size_mb": round(meta["size"] / (1024 * 1024), 2),
        }

    def _probe_a(p: Path) -> dict[str, Any]:
        meta = ffmpeg_utils.probe_audio(p)
        return {
            "name": p.name,
            "path": str(p.resolve()),
            "duration": meta["duration"],
            "duration_fmt": format_timestamp(meta["duration"]),
            "codec": meta["codec"],
            "sample_rate": meta["sample_rate"],
            "channels": meta["channels"],
            "size_mb": round(meta["size"] / (1024 * 1024), 2),
        }

    if video_paths:
        with ThreadPoolExecutor(max_workers=min(8, len(video_paths))) as pool:
            futs = [(p, pool.submit(_probe_v, p)) for p in video_paths]
            for p, fut in futs:
                try:
                    videos.append(fut.result())
                except Exception as exc:
                    errors.append(f"{p.name}: {exc}")

    if audio_paths:
        with ThreadPoolExecutor(max_workers=min(4, len(audio_paths))) as pool:
            futs = [(p, pool.submit(_probe_a, p)) for p in audio_paths]
            for p, fut in futs:
                try:
                    audios.append(fut.result())
                except Exception as exc:
                    errors.append(f"{p.name}: {exc}")

    total_video_sec = round(sum(v["duration"] for v in videos), 2)
    return {
        "folder": str(folder.resolve()),
        "video_count": len(videos),
        "audio_count": len(audios),
        "total_video_duration": total_video_sec,
        "total_video_duration_fmt": format_timestamp(total_video_sec),
        "videos": videos,
        "audios": audios,
        "errors": errors,
    }


def _compute_audio_rms_envelope(
    media_path: Path,
    window_sec: float = 0.5,
    sample_rate: int = 8000,
) -> list[float]:
    """Błyskawicznie wylicza profil głośności (RMS 0..1) w oknach co `window_sec` sekund."""
    _, ffmpeg_utils, _ = load_engines()
    ffmpeg_path, _ = ffmpeg_utils.find_ffmpeg_binaries()

    cmd = [
        ffmpeg_path,
        "-v", "error",
        "-i", str(media_path),
        "-vn",
        "-ac", "1",
        "-ar", str(sample_rate),
        "-f", "s16le",
        "-acodec", "pcm_s16le",
        "pipe:1",
    ]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=SUBPROCESS_FLAGS,
    )

    samples_per_win = max(1, int(sample_rate * window_sec))
    bytes_per_win = samples_per_win * 2
    rms_values: list[float] = []
    buf = bytearray()

    assert proc.stdout is not None
    try:
        while True:
            chunk = proc.stdout.read(bytes_per_win * 8)
            if not chunk:
                break
            buf.extend(chunk)
            while len(buf) >= bytes_per_win:
                raw_win = bytes(buf[:bytes_per_win])
                del buf[:bytes_per_win]
                arr = array.array("h")
                arr.frombytes(raw_win)
                mean_sq = sum(s * s for s in arr) / len(arr)
                rms_values.append(math.sqrt(mean_sq) / 32768.0)

        if len(buf) >= 2:
            even_len = len(buf) - (len(buf) % 2)
            arr = array.array("h")
            arr.frombytes(bytes(buf[:even_len]))
            if len(arr) > 0:
                mean_sq = sum(s * s for s in arr) / len(arr)
                rms_values.append(math.sqrt(mean_sq) / 32768.0)
    finally:
        proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()
        proc.wait(timeout=30)

    return rms_values


def _detect_scene_changes(
    video_path: Path,
    duration: float,
    scene_threshold: float = 0.28,
) -> list[float]:
    """Wykrywa timestampy zmian scen / dynamicznych cięć (na lekkiej przeskalowanej wersji)."""
    _, ffmpeg_utils, _ = load_engines()
    ffmpeg_path, _ = ffmpeg_utils.find_ffmpeg_binaries()

    # Dla bardzo długich filmów (>20 min) próbkowanie 2 fps przyspiesza skan kilkukrotnie
    sample_fps = 2 if duration > 1200 else (3 if duration > 300 else 4)
    vf = f"fps={sample_fps},scale=320:-2:flags=fast_bilinear,select='gt(scene,{scene_threshold:.2f})',showinfo"

    cmd = [
        ffmpeg_path,
        "-hide_banner",
        "-i", str(video_path),
        "-an",
        "-vf", vf,
        "-f", "null",
        "-",
    ]
    res = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=SUBPROCESS_FLAGS,
        timeout=max(120, int(duration * 0.6) + 60),
    )

    pts_re = re.compile(r"pts_time:([0-9]+(?:\.[0-9]+)?)")
    times: list[float] = []
    for line in res.stderr.splitlines():
        m = pts_re.search(line)
        if m:
            try:
                times.append(round(float(m.group(1)), 2))
            except ValueError:
                pass
    return sorted(set(times))


def detect_highlights(
    video_path: str,
    target_segments: int = 8,
    segment_duration: float = 4.5,
    scene_threshold: float = 0.28,
    analyze_audio: bool = True,
    analyze_scenes: bool = True,
    min_gap_sec: float = 3.0,
) -> dict[str, Any]:
    """
    Analizuje film (szczególnie długometrażowy) i wyznacza najlepsze kandydaty na highlighty
    na podstawie skoków głośności / energii audio oraz gęstości zmian scen.
    """
    _, ffmpeg_utils, _ = load_engines()
    path = Path(video_path.strip().strip('"').strip("'"))
    if not path.is_file():
        raise FileNotFoundError(f"Plik wideo nie istnieje: {path}")

    meta = ffmpeg_utils.probe_video(path)
    duration = float(meta["duration"])
    if duration <= 0.5:
        raise ValueError(f"Film '{path.name}' jest zbyt krótki ({duration}s).")

    target_segments = max(1, min(30, int(target_segments)))
    segment_duration = max(1.0, min(duration, float(segment_duration)))
    win_sec = 0.5
    n_bins = max(1, int(math.ceil(duration / win_sec)))

    audio_rms: list[float] = []
    if analyze_audio and meta["has_audio"]:
        try:
            audio_rms = _compute_audio_rms_envelope(path, window_sec=win_sec)
        except Exception:
            audio_rms = []

    scene_times: list[float] = []
    if analyze_scenes:
        try:
            scene_times = _detect_scene_changes(path, duration, scene_threshold=scene_threshold)
        except Exception:
            scene_times = []

    # Zbuduj tablicę wyników co 0.5 s
    audio_scores = [0.0] * n_bins
    spike_scores = [0.0] * n_bins
    scene_scores = [0.0] * n_bins

    if audio_rms:
        # Normalizacja percentylem 95, żeby pojedynczy przester nie zabił skali
        sorted_rms = sorted(audio_rms)
        p95 = sorted_rms[min(len(sorted_rms) - 1, int(len(sorted_rms) * 0.95))] or 1e-5
        med = sorted_rms[len(sorted_rms) // 2]
        for i in range(min(n_bins, len(audio_rms))):
            audio_scores[i] = min(1.5, audio_rms[i] / p95)
            # Nagły skok głośności względem ostatnich ~3 sekund (6 okien)
            prev_slice = audio_rms[max(0, i - 6) : i]
            local_base = (sum(prev_slice) / len(prev_slice)) if prev_slice else med
            delta = max(0.0, audio_rms[i] - local_base)
            spike_scores[i] = min(1.5, delta / max(p95 * 0.45, 1e-5))

    if scene_times:
        for t in scene_times:
            idx = min(n_bins - 1, max(0, int(t / win_sec)))
            scene_scores[idx] += 1.0
        # Lekkie rozmycie sąsiedztwa (+/- 1s)
        smoothed = [0.0] * n_bins
        for i in range(n_bins):
            s = (
                scene_scores[i]
                + 0.5 * (scene_scores[i - 1] if i > 0 else 0.0)
                + 0.5 * (scene_scores[i + 1] if i + 1 < n_bins else 0.0)
            )
            smoothed[i] = min(1.5, s / 2.0)
        scene_scores = smoothed

    # Łączny score w oknie o długości segment_duration
    seg_bins = max(1, int(round(segment_duration / win_sec)))
    window_candidates: list[tuple[float, int, list[str]]] = []

    for start_bin in range(0, max(1, n_bins - seg_bins + 1)):
        end_bin = min(n_bins, start_bin + seg_bins)
        span = max(1, end_bin - start_bin)

        a_avg = sum(audio_scores[start_bin:end_bin]) / span
        a_peak = max(audio_scores[start_bin:end_bin]) if audio_rms else 0.0
        sp_peak = max(spike_scores[start_bin:end_bin]) if audio_rms else 0.0
        sc_avg = sum(scene_scores[start_bin:end_bin]) / span
        sc_peak = max(scene_scores[start_bin:end_bin]) if scene_times else 0.0

        # Jeśli brak audio i brak zmian scen — rozłóż równomiernie
        score = (0.30 * a_avg) + (0.25 * a_peak) + (0.25 * sp_peak) + (0.20 * (sc_avg + sc_peak) * 0.5)

        reasons: list[str] = []
        if sp_peak >= 0.75:
            reasons.append("audio_spike")
        if a_peak >= 0.85:
            reasons.append("high_audio_energy")
        if sc_peak >= 0.6:
            reasons.append("dynamic_scene_change")
        if not reasons:
            reasons.append("steady_segment")

        window_candidates.append((score, start_bin, reasons))

    # Wybór non-maximum suppression z zachowaniem min_gap_sec
    window_candidates.sort(key=lambda x: x[0], reverse=True)
    selected: list[dict[str, Any]] = []
    min_center_dist = segment_duration + max(0.0, float(min_gap_sec))

    for score, start_bin, reasons in window_candidates:
        if len(selected) >= target_segments:
            break
        st = round(start_bin * win_sec, 2)
        en = round(min(duration, st + segment_duration), 2)
        center = (st + en) / 2.0
        if any(abs(center - ((s["start"] + s["end"]) / 2.0)) < min_center_dist for s in selected):
            continue
        selected.append({
            "start": st,
            "end": en,
            "start_fmt": format_timestamp(st),
            "end_fmt": format_timestamp(en),
            "duration": round(en - st, 2),
            "score": round(score, 3),
            "reasons": reasons,
        })

    # Jeśli film nie miał wystarczająco wyraźnych peaków, dopełnij równomiernie
    if len(selected) < target_segments and duration > segment_duration * 1.5:
        step = max(segment_duration, (duration - segment_duration) / max(1, target_segments))
        for k in range(target_segments):
            if len(selected) >= target_segments:
                break
            st = round(min(max(0.0, duration - segment_duration), k * step + step * 0.25), 2)
            en = round(min(duration, st + segment_duration), 2)
            center = (st + en) / 2.0
            if any(abs(center - ((s["start"] + s["end"]) / 2.0)) < segment_duration * 0.8 for s in selected):
                continue
            selected.append({
                "start": st,
                "end": en,
                "start_fmt": format_timestamp(st),
                "end_fmt": format_timestamp(en),
                "duration": round(en - st, 2),
                "score": 0.1,
                "reasons": ["even_coverage"],
            })

    # Zwróć posortowane chronologicznie + ranking energii
    selected_by_score = sorted(selected, key=lambda x: x["score"], reverse=True)
    for rank, item in enumerate(selected_by_score, start=1):
        item["rank"] = rank
    selected.sort(key=lambda x: x["start"])

    # Zwięzła mapa energii (podzielona na 12 stref czasowych)
    zones = 12
    zone_len = duration / zones
    energy_timeline: list[dict[str, Any]] = []
    for z in range(zones):
        z_st = z * zone_len
        z_en = (z + 1) * zone_len
        b0 = int(z_st / win_sec)
        b1 = max(b0 + 1, min(n_bins, int(z_en / win_sec)))
        a_val = round(sum(audio_scores[b0:b1]) / max(1, b1 - b0), 2) if audio_rms else 0.0
        sc_cnt = sum(1 for t in scene_times if z_st <= t < z_en)
        energy_timeline.append({
            "range": f"{format_timestamp(z_st)}-{format_timestamp(z_en)}",
            "audio_energy": a_val,
            "scene_changes": sc_cnt,
        })

    return {
        "video": str(path.resolve()),
        "name": path.name,
        "duration": duration,
        "duration_fmt": format_timestamp(duration),
        "width": meta["width"],
        "height": meta["height"],
        "orientation": _orientation(meta["width"], meta["height"]),
        "has_audio": meta["has_audio"],
        "total_scene_changes_detected": len(scene_times),
        "highlights": selected,
        "energy_timeline": energy_timeline,
    }


def analyze_music_track(audio_path: str, top_moments: int = 5) -> dict[str, Any]:
    """Analizuje plik muzyczny: zwraca długość oraz najlepsze momenty wejścia (dropy / wysoką energię)."""
    _, ffmpeg_utils, _ = load_engines()
    path = Path(audio_path.strip().strip('"').strip("'"))
    if not path.is_file():
        raise FileNotFoundError(f"Plik audio nie istnieje: {path}")

    meta = ffmpeg_utils.probe_audio(path)
    duration = float(meta["duration"])
    win_sec = 1.0
    rms = _compute_audio_rms_envelope(path, window_sec=win_sec)

    peaks: list[dict[str, Any]] = []
    if rms:
        max_r = max(rms) or 1e-5
        # Szukaj momentów dużego skoku energii (drop) oraz mocnych refrenów
        scored: list[tuple[float, int, str]] = []
        for i in range(len(rms)):
            norm_e = rms[i] / max_r
            prev = sum(rms[max(0, i - 4) : i]) / max(1, len(rms[max(0, i - 4) : i])) if i > 0 else rms[0]
            jump = max(0.0, (rms[i] - prev) / max_r)
            # Premia za start nie na samym końcu utworu
            tail_penalty = 0.4 if (duration - i * win_sec) < 12.0 else 1.0
            total = (0.55 * jump + 0.45 * norm_e) * tail_penalty
            kind = "drop_or_buildup" if jump >= 0.22 else "high_energy_section"
            scored.append((total, i, kind))

        scored.sort(key=lambda x: x[0], reverse=True)
        for score, idx, kind in scored:
            if len(peaks) >= top_moments:
                break
            ts = round(idx * win_sec, 1)
            if any(abs(ts - p["timestamp"]) < 10.0 for p in peaks):
                continue
            peaks.append({
                "timestamp": ts,
                "timestamp_fmt": format_timestamp(ts),
                "energy": round(rms[idx] / max_r, 2),
                "kind": kind,
                "suggested_music_start": round(max(0.0, ts - 2.0), 1),
            })
        peaks.sort(key=lambda x: x["timestamp"])

    return {
        "path": str(path.resolve()),
        "name": path.name,
        "duration": duration,
        "duration_fmt": format_timestamp(duration),
        "codec": meta["codec"],
        "sample_rate": meta["sample_rate"],
        "channels": meta["channels"],
        "top_moments": peaks,
    }


def _extract_single_frame(
    ffmpeg_path: str,
    video_path: Path,
    timestamp: float,
    out_jpg: Path,
    tile_width: int,
) -> bool:
    cmd = [
        ffmpeg_path,
        "-y",
        "-hide_banner",
        "-loglevel", "error",
        "-ss", f"{max(0.0, timestamp):.3f}",
        "-i", str(video_path),
        "-frames:v", "1",
        "-vf", f"scale={tile_width}:-2:flags=fast_bilinear",
        "-q:v", "4",
        str(out_jpg),
    ]
    res = subprocess.run(cmd, capture_output=True, creationflags=SUBPROCESS_FLAGS, timeout=20)
    if res.returncode == 0 and out_jpg.exists() and out_jpg.stat().st_size > 0:
        return True
    if timestamp > 0:
        cmd[6] = "0.000"
        res = subprocess.run(cmd, capture_output=True, creationflags=SUBPROCESS_FLAGS, timeout=20)
        return res.returncode == 0 and out_jpg.exists() and out_jpg.stat().st_size > 0
    return False


def _draw_badge(draw: ImageDraw.ImageDraw, x: int, y: int, text: str, font: ImageFont.ImageFont) -> None:
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    pad_x, pad_y = 7, 4
    draw.rounded_rectangle(
        [x, y, x + tw + pad_x * 2, y + th + pad_y * 2],
        radius=5,
        fill=(15, 18, 24),
        outline=(255, 196, 61),
        width=1,
    )
    draw.text((x + pad_x, y + pad_y - 1), text, fill=(255, 255, 255), font=font)


def extract_storyboard(
    video_path: str,
    start: float = 0.0,
    end: float | None = None,
    num_frames: int = 16,
    columns: int = 4,
    tile_width: int = 360,
    output_path: str | None = None,
) -> dict[str, Any]:
    """
    Generuje siatkę klatek (contact sheet JPG) z wyraźnymi timestampami na każdej klatce,
    żeby AI mogło obejrzeć plik narzędziem read_file i precyzyjnie wybrać momenty cięcia.
    """
    _, ffmpeg_utils, _ = load_engines()
    ffmpeg_path, _ = ffmpeg_utils.find_ffmpeg_binaries()

    path = Path(video_path.strip().strip('"').strip("'"))
    if not path.is_file():
        raise FileNotFoundError(f"Plik wideo nie istnieje: {path}")

    meta = ffmpeg_utils.probe_video(path)
    duration = float(meta["duration"])
    st = max(0.0, min(duration, float(start)))
    en = duration if end is None else max(st + 0.1, min(duration, float(end)))
    span = max(0.1, en - st)

    num_frames = max(1, min(36, int(num_frames)))
    columns = max(1, min(6, int(columns)))
    tile_width = max(180, min(640, int(tile_width)))

    if num_frames == 1:
        timestamps = [round(st + span * 0.5, 2)]
    else:
        step = span / num_frames
        timestamps = [round(min(duration - 0.05, st + (i + 0.5) * step), 2) for i in range(num_frames)]
        timestamps = [max(0.0, t) for t in timestamps]

    tmp_dir = Path(tempfile.mkdtemp(prefix="vd_sb_"))
    try:
        frame_files = [tmp_dir / f"f_{i:03d}.jpg" for i in range(len(timestamps))]
        with ThreadPoolExecutor(max_workers=min(6, len(timestamps))) as pool:
            futs = [
                pool.submit(_extract_single_frame, ffmpeg_path, path, ts, fp, tile_width)
                for ts, fp in zip(timestamps, frame_files)
            ]
            ok_flags = [f.result() for f in futs]

        loaded: list[tuple[int, float, Image.Image]] = []
        for idx, (ts, fp, ok) in enumerate(zip(timestamps, frame_files, ok_flags), start=1):
            if ok and fp.exists():
                with Image.open(fp) as im:
                    loaded.append((idx, ts, im.convert("RGB")))

        if not loaded:
            raise RuntimeError(f"Nie udało się wyciągnąć żadnej klatki z pliku: {path.name}")

        # Ustal ujednolicony rozmiar kafelka (dopasowany do proporcji filmu, maks wys. 360px)
        sample_w, sample_h = loaded[0][2].size
        tile_w = tile_width
        tile_h = max(120, min(420, int(round(tile_w * (sample_h / max(1, sample_w))))))

        rows = math.ceil(len(loaded) / columns)
        margin = 10
        header_h = 46
        canvas_w = columns * tile_w + (columns + 1) * margin
        canvas_h = header_h + rows * tile_h + (rows + 1) * margin

        canvas = Image.new("RGB", (canvas_w, canvas_h), (18, 20, 26))
        draw = ImageDraw.Draw(canvas)
        font_hdr = _load_font(18)
        font_badge = _load_font(15)

        header_text = (
            f"{path.name}  |  {meta['width']}x{meta['height']} @ {meta['fps']}fps  |  "
            f"Zakres: {format_timestamp(st)} - {format_timestamp(en)} (calosc {format_timestamp(duration)})"
        )
        draw.rectangle([0, 0, canvas_w, header_h], fill=(28, 32, 42))
        draw.text((margin, 12), header_text[:130], fill=(240, 244, 255), font=font_hdr)

        frames_info: list[dict[str, Any]] = []
        for pos, (idx, ts, img) in enumerate(loaded):
            r, c = divmod(pos, columns)
            x = margin + c * (tile_w + margin)
            y = header_h + margin + r * (tile_h + margin)
            resized = img.resize((tile_w, tile_h), Image.Resampling.LANCZOS)
            canvas.paste(resized, (x, y))
            label = f"#{idx}  {format_timestamp(ts)}"
            _draw_badge(draw, x + 6, y + 6, label, font_badge)
            frames_info.append({
                "index": idx,
                "timestamp": ts,
                "formatted_time": format_timestamp(ts),
            })

        if output_path:
            out_file = Path(output_path)
            out_file.parent.mkdir(parents=True, exist_ok=True)
        else:
            safe_stem = re.sub(r"[^A-Za-z0-9_-]+", "_", path.stem)[:36]
            out_file = STORYBOARDS_DIR / f"sb_{safe_stem}_{uuid.uuid4().hex[:6]}.jpg"

        canvas.save(out_file, format="JPEG", quality=88)
    finally:
        for p in tmp_dir.glob("*"):
            p.unlink(missing_ok=True)
        tmp_dir.rmdir()

    return {
        "image_path": str(out_file.resolve()),
        "video_path": str(path.resolve()),
        "range_start": round(st, 2),
        "range_end": round(en, 2),
        "video_duration": duration,
        "frames": frames_info,
    }


def extract_clips_overview(
    video_paths: list[str],
    frames_per_clip: int = 5,
    tile_width: int = 240,
    output_path: str | None = None,
) -> dict[str, Any]:
    """
    Tworzy jeden zbiorczy arkusz przeglądowy dla wielu krótkich klipów (1 wiersz = 1 klip)
    z nazwą pliku i timestampami na każdej klatce. Idealne do selekcji i przycinania paczki klipów.
    """
    _, ffmpeg_utils, _ = load_engines()
    ffmpeg_path, _ = ffmpeg_utils.find_ffmpeg_binaries()

    paths = [Path(p.strip().strip('"').strip("'")) for p in video_paths]
    valid_paths = [p for p in paths if p.is_file()]
    if not valid_paths:
        raise FileNotFoundError("Nie znaleziono żadnych istniejących plików wideo do przeglądu.")

    # Ogranicz do maks 16 klipów na jeden arkusz, żeby obraz pozostał czytelny
    valid_paths = valid_paths[:16]
    frames_per_clip = max(2, min(8, int(frames_per_clip)))
    tile_width = max(160, min(360, int(tile_width)))
    tile_h = int(round(tile_width * 9 / 16))

    tmp_dir = Path(tempfile.mkdtemp(prefix="vd_ov_"))
    try:
        rows_data: list[dict[str, Any]] = []
        tasks: list[tuple[int, int, Path, float, Path]] = []

        for r_idx, vp in enumerate(valid_paths):
            meta = ffmpeg_utils.probe_video(vp)
            dur = float(meta["duration"])
            step = max(0.05, dur / frames_per_clip)
            ts_list = [round(min(max(0.0, dur - 0.05), (i + 0.5) * step), 2) for i in range(frames_per_clip)]
            row_entry = {
                "clip_index": r_idx + 1,
                "name": vp.name,
                "path": str(vp.resolve()),
                "duration": dur,
                "duration_fmt": format_timestamp(dur),
                "width": meta["width"],
                "height": meta["height"],
                "orientation": _orientation(meta["width"], meta["height"]),
                "timestamps": ts_list,
                "files": [],
            }
            for c_idx, ts in enumerate(ts_list):
                f_out = tmp_dir / f"r{r_idx:02d}_c{c_idx:02d}.jpg"
                row_entry["files"].append(f_out)
                tasks.append((r_idx, c_idx, vp, ts, f_out))
            rows_data.append(row_entry)

        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = [
                pool.submit(_extract_single_frame, ffmpeg_path, vp, ts, f_out, tile_width)
                for (_, _, vp, ts, f_out) in tasks
            ]
            for fut in futs:
                fut.result()

        margin = 8
        row_label_h = 28
        header_h = 40
        row_total_h = row_label_h + tile_h + margin
        canvas_w = frames_per_clip * tile_width + (frames_per_clip + 1) * margin
        canvas_h = header_h + len(rows_data) * row_total_h + margin

        canvas = Image.new("RGB", (canvas_w, canvas_h), (18, 20, 26))
        draw = ImageDraw.Draw(canvas)
        font_hdr = _load_font(17)
        font_row = _load_font(15)
        font_badge = _load_font(13)

        draw.rectangle([0, 0, canvas_w, header_h], fill=(28, 32, 42))
        draw.text(
            (margin, 10),
            f"Przeglad {len(rows_data)} klipow ({frames_per_clip} klatek na klip)",
            fill=(240, 244, 255),
            font=font_hdr,
        )

        clips_summary: list[dict[str, Any]] = []
        for r_idx, row in enumerate(rows_data):
            y_top = header_h + r_idx * row_total_h
            draw.rectangle([0, y_top, canvas_w, y_top + row_label_h], fill=(25, 29, 38))
            label = (
                f"[{row['clip_index']}] {row['name']}  |  {row['duration_fmt']}  |  "
                f"{row['width']}x{row['height']} ({row['orientation']})"
            )
            draw.text((margin, y_top + 5), label[:120], fill=(165, 214, 255), font=font_row)

            y_img = y_top + row_label_h + 2
            for c_idx, (ts, f_out) in enumerate(zip(row["timestamps"], row["files"])):
                x = margin + c_idx * (tile_width + margin)
                if f_out.exists():
                    with Image.open(f_out) as im:
                        im_rgb = im.convert("RGB")
                        # Letterbox wewnątrz kafelka 16:9 żeby pionowe klipy nie były zniekształcone
                        im_rgb.thumbnail((tile_width, tile_h), Image.Resampling.LANCZOS)
                        box = Image.new("RGB", (tile_width, tile_h), (10, 12, 16))
                        ox = (tile_width - im_rgb.width) // 2
                        oy = (tile_h - im_rgb.height) // 2
                        box.paste(im_rgb, (ox, oy))
                        canvas.paste(box, (x, y_img))
                _draw_badge(draw, x + 5, y_img + 5, format_timestamp(ts), font_badge)

            clips_summary.append({
                "clip_index": row["clip_index"],
                "name": row["name"],
                "path": row["path"],
                "duration": row["duration"],
                "duration_fmt": row["duration_fmt"],
                "orientation": row["orientation"],
                "sampled_timestamps": row["timestamps"],
            })

        if output_path:
            out_file = Path(output_path)
            out_file.parent.mkdir(parents=True, exist_ok=True)
        else:
            out_file = STORYBOARDS_DIR / f"overview_{uuid.uuid4().hex[:8]}.jpg"

        canvas.save(out_file, format="JPEG", quality=86)
    finally:
        for p in tmp_dir.glob("*"):
            p.unlink(missing_ok=True)
        tmp_dir.rmdir()

    return {
        "image_path": str(out_file.resolve()),
        "clips_shown": len(clips_summary),
        "clips": clips_summary,
    }
