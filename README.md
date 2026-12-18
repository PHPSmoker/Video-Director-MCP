# 🎬 AI Video Director MCP (`Video-Director-MCP`) — EN / PL

[![MCP Server: Local](https://img.shields.io/badge/MCP-Local_Server-6366f1?logo=modelcontextprotocol&logoColor=white)](#-quick-start-english)
[![License: MIT](https://img.shields.io/badge/License-MIT-2ea44f)](LICENSE)
[![Release](https://img.shields.io/github/v/release/PHPSmoker/Video-Director-MCP?color=orange&label=Release)](https://github.com/PHPSmoker/Video-Director-MCP/releases/latest)
[![Platform: Windows / macOS / Linux](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-0078D6)](#-quick-start-english)
[![Docs: EN | PL](https://img.shields.io/badge/Docs-EN%20%7C%20PL-555)](#-szybki-start-polski)

Local **MCP (Model Context Protocol)** server + **AI Director Skill** + **Social Media & Viral Trends Specialist** that turns your AI coding/agent assistant (Antigravity, Claude Desktop, Cursor, etc.) into a **100% local AI video editor**.

Instead of cutting blindly, the AI **detects audio/motion/scene highlights**, **generates optional timestamped JPG storyboards and visually inspects them**, **batch-trims the best moments** (`smart` / `precise` / `lossless`), applies **ActionLock Smart Follow framing, RhythmDNA beat & drop sync, 30+ `xfade` & Organic Optical transitions, Impact FX + SFX, Kinetic Song Lyrics (AI Whisper auto-sync or manual LRC/SRT in 7 styles), Smart Audio Breath ducking, and Living Edit Recipe (`.ecmix`) projects**, and can even run in a **1-call autopilot (`auto_create_montage`)** — all locally via FFmpeg with zero cloud uploads.

<p align="center">
  <img src="docs/social-preview.png" alt="AI Video Director MCP — Local AI video editing pipeline powered by EventCut Studio and Video Montage Studio" width="880" />
</p>

<p align="center">
  <a href="https://github.com/PHPSmoker/Video-Director-MCP/releases/latest"><strong>⬇️ Latest Release</strong></a>
  &nbsp;&nbsp;•&nbsp;&nbsp;
  <a href="#-quick-start-english">🇬🇧 Quick Start (EN)</a>
  &nbsp;&nbsp;•&nbsp;&nbsp;
  <a href="#-szybki-start-polski">🇵🇱 Szybki start (PL)</a>
  &nbsp;&nbsp;•&nbsp;&nbsp;
  <a href="https://github.com/PHPSmoker">🧩 PHPSmoker Studio Ecosystem</a>
</p>

---

## 🧩 Required Companion Apps (Ecosystem)

This MCP server orchestrates the local FFmpeg engines from two open-source companion apps. **Both repositories are required:**

| App | Repository | Role in the AI Pipeline |
| --- | --- | --- |
| ✂️ **EventCut Studio** | [PHPSmoker/Video-Trimmer](https://github.com/PHPSmoker/Video-Trimmer) | Video probing, keyframe inspection, hybrid `smart` / frame-exact `precise` / `lossless` (`-c copy`) batch trimming, GPU encoding, Action DNA handoff, and portable FFmpeg/FFprobe binaries (`>= 1.2.0` recommended) |
| 🎞️ **Video Montage Studio** | [PHPSmoker/Video-Montage](https://github.com/PHPSmoker/Video-Montage) | Multi-clip compilation rendering, 30+ `xfade` & **Organic Optical** transitions, **ActionLock Smart Follow (`smart_follow`)**, **RhythmDNA beat & drop sync**, **Smart Audio Breath** (ducking + normalization), **Impact FX & SFX**, **Kinetic Song Lyrics** (`faster-whisper` GPU/CPU auto-sync + manual LRC/SRT in 7 styles), **Living Edit Recipe (`.ecmix`)**, GPU encoding, and auto-batching (>12 clips) (`>= 2.0.0` recommended) |

> **Zero-config auto-discovery:** If you clone all three repositories into the same parent folder, `Video-Director-MCP` automatically finds `Video-Trimmer` and `Video-Montage` — no path tweaking needed!

```text
workspace/
├── Video-Trimmer/        # https://github.com/PHPSmoker/Video-Trimmer
├── Video-Montage/        # https://github.com/PHPSmoker/Video-Montage
└── Video-Director-MCP/   # https://github.com/PHPSmoker/Video-Director-MCP
```

---

## 🇬🇧 Quick Start (English)

### 1. Clone all 3 repositories side-by-side
```bash
git clone https://github.com/PHPSmoker/Video-Trimmer.git
git clone https://github.com/PHPSmoker/Video-Montage.git
git clone https://github.com/PHPSmoker/Video-Director-MCP.git
```

> Make sure FFmpeg/FFprobe is available (either in system `PATH`, or simply launch `Video-Trimmer` (`START.bat`) or `Video-Montage` (`start.bat` / `start.sh`) once so portable FFmpeg binaries are downloaded automatically).

### 2. Install MCP server dependencies (Python 3.10+)
```bash
cd Video-Director-MCP
python -m venv .venv
```

- **Windows (PowerShell):**
  ```powershell
  .\.venv\Scripts\pip install -r requirements.txt
  ```
- **macOS / Linux:**
  ```bash
  ./.venv/bin/pip install -r requirements.txt
  ```

### 3. Verify everything with the end-to-end smoke test
```powershell
# Windows
.\.venv\Scripts\python.exe test_smoke.py

# macOS / Linux
./.venv/bin/python test_smoke.py
```
If your companion apps live in custom folders, set environment variables before running:
- `VIDEO_TRIMMER_DIR` — path to `Video-Trimmer` (EventCut Studio)
- `VIDEO_MONTAGE_DIR` — path to `Video-Montage` (Video Montage Studio)
- `VIDEO_MONTAGE_OUTPUT_DIR` — optional custom output folder (defaults to `<VIDEO_MONTAGE_DIR>/output`)

### 4. Connect to your AI Client (MCP)

#### Option A: Antigravity (Recommended — includes AI Director Skill & Social Media Specialist)
This repository ships with a ready-to-use Antigravity plugin bundle in [`plugin/video-director/`](plugin/video-director/) (`plugin.json`, `assets/logo.svg`, the full director workflow in `skills/video-director/SKILL.md`, and the dedicated `agents/social-media-specialist.md` subagent):
1. Copy `plugin/video-director/` to your Antigravity plugins folder (e.g. `~/.gemini/config/plugins/video-director`).
2. Copy `mcp_config.example.json` to `mcp_config.json` inside that plugin folder and update the paths to your `.venv` Python, `server.py`, `Video-Trimmer`, and `Video-Montage`.

#### Option B: Claude Desktop / Cursor / Any MCP Client
Add to your MCP config (`claude_desktop_config.json`, `.cursor/mcp.json`, etc.) — see [`mcp_config.example.json`](mcp_config.example.json):
```json
{
  "mcpServers": {
    "video-director-mcp": {
      "command": "/ABSOLUTE/PATH/TO/Video-Director-MCP/.venv/Scripts/python.exe",
      "args": ["/ABSOLUTE/PATH/TO/Video-Director-MCP/server.py"],
      "env": {
        "PYTHONUTF8": "1",
        "VIDEO_TRIMMER_DIR": "/ABSOLUTE/PATH/TO/Video-Trimmer",
        "VIDEO_MONTAGE_DIR": "/ABSOLUTE/PATH/TO/Video-Montage"
      }
    }
  }
}
```
*(On macOS/Linux use `.venv/bin/python` instead of `.venv/Scripts/python.exe`.)*

### How the AI Director Workflow Works
1. **1-Call Autopilot (`auto_create_montage`) — New in v1.2.0:**
   - Pass a folder of clips or a long video + music track and get a finished compilation in a single MCP tool call (auto highlight detection, beat sync, ActionLock `smart_follow`, drop alignment, optional Kinetic Lyrics, and a saved `.ecmix` edit recipe for later manual tweaks in Video Montage Studio) — with minimal LLM token usage.
2. **Long Video → Highlight Reel / Short Clip (Director Mode):**
   - Scans metadata (`probe_media`) & runs `detect_highlights` (parallel audio RMS spikes + visual motion/scene detection `scdet` + content-hash disk cache).
   - Optionally generates macro + zoomed-in timestamped JPG storyboards (`extract_storyboard`) and **visually inspects them** before choosing cuts.
   - Plans a **Hook → Build-up → Climax** narrative, batch-trims segments (`batch_trim_clips` with `smart` / `precise` / `lossless`), analyzes rhythm & drops (`analyze_music` via RhythmDNA), optionally transcribes song vocals (`transcribe_lyrics`), renders the final MP4 (`render_montage` with `smart_follow`, `beat_sync`, `auto_music_start`, `auto_impact_fx`, `smart_audio_ducking`, `transition_whoosh`, Kinetic Lyrics & `.ecmix` recipe export), and visually verifies the output (`preview_montage_result`).
3. **Folder of Short Clips → Viral TikTok / Reels / Shorts / YouTube Compilation (with Social Media Specialist):**
   - Scans all videos & music (`scan_media_folder`) and optionally generates a contact sheet (`extract_clips_overview`).
   - Uses the bundled **`social-media-specialist`** subagent to research live TikTok/Shorts/Reels trends, craft a viral edit brief (0–2s hook, pacing, music vibe, safe zones), and deliver ready-to-post titles, captions, hashtags, cover frame picks, and pinned comments.

### MCP Tools (15)
| Tool | Description |
| --- | --- |
| `studio_health` | Checks both companion engines (`Video-Trimmer` & `Video-Montage`), Stage 3 DSP/Framing/Recipe modules, Kinetic Lyrics / Whisper AI readiness, and FFmpeg/FFprobe |
| `scan_media_folder` | Scans a folder for video & audio files with duration, resolution, orientation, FPS, and audio info |
| `probe_media` | Reads detailed metadata for a single video/audio file (optionally including I-frame keyframes) |
| `detect_highlights` | Detects high-energy moments via parallel audio RMS peaks + visual motion & scene detection (`scdet`) with content-hash caching |
| `analyze_music` | Analyzes a music track via **RhythmDNA** (BPM, beat grid, vocal ranges, energy drops & suggested `music_start`) |
| `transcribe_lyrics` | *(New in v1.2.0)* Transcribes word-level song lyrics locally via `faster-whisper` (GPU/CPU `auto` model selection + content-hash cache) |
| `extract_storyboard` | Optionally renders a JPG frame grid with burned-in timestamps (full video or zoomed-in window) |
| `extract_clips_overview` | Optionally renders a multi-clip overview sheet (1 row = 1 clip with filenames & timestamps, up to 16 clips) |
| `batch_trim_clips` | Batch-trims selected segments via **EventCut Studio** (`smart` hybrid, `precise` CRF 15, or `lossless` `-c copy`) and writes Studio Handoff Action DNA |
| `list_montage_options` | Lists all 30+ `xfade` & Organic Optical transitions, **Impact FX** presets/colors/SFX, **7 Kinetic Lyrics styles/positions/colors**, resolutions, fit modes (`smart_follow` / `blur` / `crop` / `pad`) & quality presets |
| `render_montage` | Renders the final MP4 via **Video Montage Studio** (ActionLock `smart_follow`, RhythmDNA `beat_sync` & `auto_music_start`, `auto_impact_fx`, `smart_audio_ducking`, `normalize_clip_audio`, `transition_whoosh`, **Kinetic Song Lyrics**, `.ecmix` recipe output, auto-batching) |
| `auto_create_montage` | *(New in v1.2.0)* 1-call end-to-end autopilot from a clip folder or long video straight to a beat-synced MP4 + `.ecmix` recipe (`hype` / `cinematic` / `clean`) |
| `load_edit_recipe` | *(New in v1.2.0)* Loads a **Living Edit Recipe (`.ecmix`)** project file and summarizes clips, music, settings, lyrics, and missing paths |
| `preview_montage_result` | Optionally generates a QA storyboard of the rendered MP4 for visual verification |
| `open_output_folder` | Opens the output folder / highlights the rendered MP4 in your OS file manager |

### Example Prompts
- *"Check current TikTok/Shorts trends in my niche and build a viral 9:16 edit from my clips with ready-to-post title, caption, and hashtags."*
- *"Auto-create a punchy 9:16 `hype` montage from `D:\Clips` with `track.mp3`, beat sync, and ActionLock Smart Follow."*
- *"Turn this 20-minute gameplay recording into a punchy 45-second 9:16 TikTok highlight clip with Impact FX on the best goals and my music track."*
- *"Create a viral 9:16 edit from my clips, sync the song lyrics automatically with Whisper AI, and burn them in `text_cutout` style."*
- *"Load my `project.ecmix` recipe, swap the transition style to `luma_dissolve`, and re-render."*

### FAQ (English)

<details>
<summary><strong>Does this upload my videos to any cloud service?</strong></summary>

No. All video/audio processing, FFmpeg rendering, trimming, and storyboard generation run 100% locally on your machine. Only lightweight JPG storyboard contact sheets (small thumbnails) are inspected by your multimodal AI agent to pick the best timestamps.
</details>

<details>
<summary><strong>Why does the AI need both Video-Trimmer and Video-Montage?</strong></summary>

Each app has a focused, battle-tested local FFmpeg engine: [EventCut Studio (Video-Trimmer)](https://github.com/PHPSmoker/Video-Trimmer) handles keyframe analysis and fast `precise` / `lossless` batch cutting, while [Video Montage Studio (Video-Montage)](https://github.com/PHPSmoker/Video-Montage) handles multi-clip `xfade` timelines, Impact FX + synthesized SFX, continuous music mixing, and automatic batching for large compilations. Both can also be used standalone with their own desktop web UIs!
</details>

<details>
<summary><strong>Are my original video files ever modified or overwritten?</strong></summary>

Never. Trimmed intermediate clips are saved in a temporary session folder (`work/trimmed/`), and rendered compilations are written as new MP4 files in the output directory.
</details>

---

## 🇵🇱 Szybki start (Polski)

Lokalny serwer **MCP (Model Context Protocol)** + **Skill AI Reżysera** + **Specjalista Social Media & Trendów Viralowych**, który zamienia Twojego agenta AI (Antigravity, Claude Desktop, Cursor itp.) w **w 100% lokalnego montażystę wideo**.

AI nie tnie „na ślepo” — potrafi pracować w **trybie pełnego reżysera** (wykrywa highlighty audio + ruch + zmiany scen, ogląda opcjonalne storyboardy JPG, przycina ujęcia w trybie `smart` / `precise` / `lossless`, ustawia **ActionLock Smart Follow**, **RhythmDNA beat & drop sync**, **Organic Optical Cuts**, **Smart Audio Breath**, **Impact FX + SFX** i **Kinetic Lyrics**) albo w **1-wywołaniowym autopilocie (`auto_create_montage`)**, zawsze zapisując edytowalny projekt **`.ecmix`** — w 100% lokalnie przez FFmpeg bez wysyłania filmów do chmury.

### Wymagane aplikacje (ekosystem 3 projektów)
Serwer MCP korzysta bezpośrednio z lokalnych silników FFmpeg dwóch otwartych aplikacji — **obie są wymagane**:
1. ✂️ **[EventCut Studio (`Video-Trimmer`)](https://github.com/PHPSmoker/Video-Trimmer)** — odczyt metadanych, klatki kluczowe, masowe cięcie `smart` (hybrydowe), `precise` (co do klatki) i bezstratne `lossless` (`-c copy`), akceleracja GPU, handoff Action DNA oraz przenośne binarki FFmpeg/FFprobe (zalecane `>= 1.2.0`).
2. 🎞️ **[Video Montage Studio (`Video-Montage`)](https://github.com/PHPSmoker/Video-Montage)** — montaż z 30+ przejściami `xfade` i **Organic Optical Cuts**, **ActionLock Smart Follow (`smart_follow`)**, **RhythmDNA** (BPM, beat sync, dropy), **Smart Audio Breath** (ducking + normalizacja), **Impact FX & SFX**, **Kinetic Song Lyrics** (`faster-whisper` GPU/CPU + ręczne LRC/SRT w 7 stylach), projekty **Living Edit Recipe (`.ecmix`)**, kodowanie GPU i automatyczny batching powyżej 12 klipów (zalecane `>= 2.0.0`).

### Instalacja krok po kroku
1. **Sklonuj wszystkie 3 repozytoria obok siebie w jednym folderze** (wtedy serwer wykryje je automatycznie bez ustawiania ścieżek):
   ```bash
   git clone https://github.com/PHPSmoker/Video-Trimmer.git
   git clone https://github.com/PHPSmoker/Video-Montage.git
   git clone https://github.com/PHPSmoker/Video-Director-MCP.git
   ```
   *(Upewnij się, że masz FFmpeg w `PATH` albo uruchom raz `START.bat` w `Video-Trimmer` / `start.bat` w `Video-Montage`, żeby przenośny FFmpeg pobrał się automatycznie).*
2. **Utwórz środowisko wirtualne i zainstaluj pakiety (`requirements.txt`):**
   ```powershell
   cd Video-Director-MCP
   python -m venv .venv
   .\.venv\Scripts\pip install -r requirements.txt
   ```
3. **Uruchom test smoke (sprawdza oba silniki + cały pipeline end-to-end):**
   ```powershell
   .\.venv\Scripts\python.exe test_smoke.py
   ```
4. **Podłącz do Antigravity / Claude Desktop / Cursor:**
   - W folderze [`plugin/video-director/`](plugin/video-director/) znajdziesz gotową paczkę pluginu do **Antigravity** (z instrukcją reżyserską `SKILL.md`, subagentem `agents/social-media-specialist.md` od trendów TikTok/Shorts/Reels i ikoną `logo.svg`).
   - Przykładową konfigurację MCP znajdziesz w [`mcp_config.example.json`](mcp_config.example.json).
   - Jeśli trzymasz aplikacje w innych katalogach niż obok siebie, ustaw zmienne środowiskowe `VIDEO_TRIMMER_DIR`, `VIDEO_MONTAGE_DIR` oraz opcjonalnie `VIDEO_MONTAGE_OUTPUT_DIR`.

### Przykładowe polecenia do AI
- *„Sprawdź aktualne trendy na TikTok/Shorts w mojej niszy i zmontuj viralowy edit 9:16 z moich klipów wraz z opisem i hashtagami.”*
- *„Zmontuj automatycznie rolkę 9:16 w stylu `hype` z folderu `D:\Klipy` pod utwór `muzyka.mp3` z beat sync i śledzeniem akcji ActionLock.”*
- *„Zrób dynamiczny 45-sekundowy klip 9:16 z najlepszych momentów mojego długiego nagrania, dodaj Impact FX przy najmocniejszych akcjach i podkład z pliku `muzyka.mp3`.”*
- *„Zmontuj viralowy edit 9:16 z moich klipów, zsynchronizuj tekst piosenki przez AI i wypal kinetyczne napisy w stylu `text_cutout`.”*
- *„Wczytaj projekt `projekt.ecmix`, zmień przejścia na `luma_dissolve` i wyrenderuj ponownie.”*

### FAQ (Polski)

<details>
<summary><strong>Czy moje filmy są gdziekolwiek wysyłane do chmury?</strong></summary>

Nie. Całe przetwarzanie wideo, cięcie, efekty i renderowanie FFmpeg odbywa się w 100% lokalnie na Twoim komputerze. Agent AI ogląda jedynie lekkie, wygenerowane lokalnie arkusze miniatur JPG (storyboardy), żeby świadomie wybrać najlepsze sekundy cięcia i punkty uderzeń `(X, Y)`.
</details>

<details>
<summary><strong>Czy oryginalne nagrania mogą zostać nadpisane albo usunięte?</strong></summary>

Nigdy. Przycięte wycinki trafiają do roboczego folderu sesji (`work/trimmed/`), a gotowy film zapisuje się jako nowy plik MP4 w folderze `output/`.
</details>

<details>
<summary><strong>Czy mogę używać EventCut Studio i Video Montage Studio także ręcznie (z interfejsem)?</strong></summary>

Tak! Obie aplikacje ([Video-Trimmer](https://github.com/PHPSmoker/Video-Trimmer) oraz [Video-Montage](https://github.com/PHPSmoker/Video-Montage)) to pełnoprawne, samodzielne aplikacje z nowoczesnym interfejsem webowym PL/EN — ten serwer MCP pozwala dodatkowo oddać ich silniki pod kontrolę agenta AI.
</details>

---

## 🧩 Part of PHPSmoker Studio

**[AI Video Director MCP](https://github.com/PHPSmoker/Video-Director-MCP)** is part of the **[PHPSmoker Studio](https://github.com/PHPSmoker)** local-first open-source video ecosystem alongside **[EventCut Studio](https://github.com/PHPSmoker/Video-Trimmer)** and **[Video Montage Studio](https://github.com/PHPSmoker/Video-Montage)**.

---

## License
[MIT](LICENSE)
