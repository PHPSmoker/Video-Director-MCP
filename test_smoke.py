"""Test smoke end-to-end: generuje syntetyczne wideo + audio przez FFmpeg i sprawdza cały pipeline MCP."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_DIR))

from analyzer import (
    analyze_music_track,
    detect_highlights,
    extract_clips_overview,
    extract_storyboard,
    scan_media_folder,
)
from studio_bridge import (
    batch_trim_segments,
    get_studio_health,
    list_montage_options,
    render_montage_video,
)


def main() -> None:
    print("1. studio_health()...")
    health = get_studio_health()
    print(json.dumps(health, indent=2, ensure_ascii=False))
    assert health["status"] == "ok"
    assert health["video_engine_loaded"] and health["montage_engine_loaded"]
    ffmpeg = health["ffmpeg_path"]

    with tempfile.TemporaryDirectory(prefix="vd_smoke_") as tmp:
        tmp_dir = Path(tmp)
        long_vid = tmp_dir / "long_demo.mp4"
        music_mp3 = tmp_dir / "demo_music.mp3"

        print("2. Generowanie syntetycznego wideo (10s) i muzyki (12s)...")
        # Wideo 10s z wyraźnymi zmianami koloru i pikami dźwięku w 3s oraz 7s
        subprocess.run(
            [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=10",
                "-f", "lavfi", "-i",
                "aevalsrc='(0.05 + 0.75*between(t,2.5,3.8) + 0.85*between(t,6.8,8.2))*sin(2*PI*440*t)':s=48000:d=10",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k",
                str(long_vid),
            ],
            check=True,
        )
        subprocess.run(
            [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i",
                "aevalsrc='(0.15 + 0.70*between(t,4,10))*sin(2*PI*330*t)':s=44100:d=12",
                "-c:a", "libmp3lame", "-q:a", "4",
                str(music_mp3),
            ],
            check=True,
        )

        print("3. scan_media_folder()...")
        scan = scan_media_folder(str(tmp_dir))
        assert scan["video_count"] == 1 and scan["audio_count"] == 1
        print(f"   OK: {scan['video_count']} video, {scan['audio_count']} audio")

        print("4. detect_highlights()...")
        hl = detect_highlights(str(long_vid), target_segments=2, segment_duration=2.5, min_gap_sec=1.0)
        assert len(hl["highlights"]) == 2
        print("   Highlights:", [(h["start"], h["end"], h["reasons"]) for h in hl["highlights"]])

        print("5. analyze_music_track()...")
        m_info = analyze_music_track(str(music_mp3))
        assert m_info["duration"] > 10.0
        print("   Music top moments:", m_info["top_moments"][:2])

        print("6. extract_storyboard()...")
        sb = extract_storyboard(str(long_vid), num_frames=8, columns=4, output_path=str(tmp_dir / "sb.jpg"))
        assert Path(sb["image_path"]).is_file()
        print("   Storyboard OK:", sb["image_path"], f"({len(sb['frames'])} frames)")

        print("7. batch_trim_segments() przez EventCut Studio...")
        trims = batch_trim_segments(
            segments=[
                {"input_path": str(long_vid), "start": 1.0, "end": 3.5, "label": "hook"},
                {"input_path": str(long_vid), "start": 6.5, "end": 9.0, "label": "climax"},
            ],
            output_dir=str(tmp_dir / "trimmed"),
            mode="precise",
        )
        assert trims["succeeded_count"] == 2 and trims["failed_count"] == 0
        clip_paths = [c["output_path"] for c in trims["trimmed_clips"]]
        print("   Trimmed OK:", [Path(p).name for p in clip_paths])

        print("8. extract_clips_overview()...")
        ov = extract_clips_overview(clip_paths, frames_per_clip=4, output_path=str(tmp_dir / "ov.jpg"))
        assert Path(ov["image_path"]).is_file() and ov["clips_shown"] == 2
        print("   Overview OK:", ov["image_path"])

        print("9. list_montage_options()...")
        opts = list_montage_options()
        assert len(opts["transitions"]) >= 25
        lyrics_styles = opts.get("lyrics_styles", [])
        print(f"   Transitions OK: {len(opts['transitions'])}, Lyrics styles: {len(lyrics_styles)}")

        print("10. render_montage_video() przez Video Montage Studio (9:16 + blur + xfade + music + Kinetic Lyrics)...")
        use_lyrics = bool(health.get("lyrics_engine_loaded"))
        out = render_montage_video(
            clips=[
                {"path": clip_paths[0]},
                {"path": clip_paths[1], "transition": "zoomin"},
            ],
            output_name="smoke_tiktok.mp4",
            output_dir=str(tmp_dir / "out"),
            resolution_preset="9:16_720",
            fit_mode="blur",
            fps=30,
            quality="fast",
            transition="fade",
            transition_duration=0.5,
            music_path=str(music_mp3),
            music_start=2.0,
            music_volume=0.8,
            orig_audio_volume=0.3,
            lyrics_enabled=use_lyrics,
            lyrics_mode="manual",
            lyrics_style="text_cutout",
            lyrics_position="center",
            lyrics_accent_color="cyan",
            lyrics_text="0.2-1.8 | SMOKE TEST\n2.0-3.8 | KINETIC LYRICS",
        )
        assert Path(out["path"]).is_file()
        assert out["width"] == 720 and out["height"] == 1280
        if use_lyrics:
            assert out.get("lyrics_enabled") is True
            assert out.get("lyrics_words_count", 0) >= 2
        print(
            f"   Render OK: {out['filename']} ({out['width']}x{out['height']}, "
            f"{out['duration']}s, {out['size_mb']} MB, lyrics_words={out.get('lyrics_words_count', 0)})"
        )

    print("\nALL SMOKE TESTS PASSED! ✅")


if __name__ == "__main__":
    main()
