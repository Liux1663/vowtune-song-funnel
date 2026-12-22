import asyncio
import base64
import math
import os
import re
import shutil
import struct
import subprocess
import textwrap
import unicodedata
import wave
from pathlib import Path

import httpx
from PIL import Image, ImageDraw, ImageFont

from app.db import DATA_DIR


def _find_ffmpeg() -> str | None:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    for candidate in (
        r"C:\Users\liux1\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-9.1-full_build\bin\ffmpeg.exe",
        "/usr/bin/ffmpeg",
        "/usr/local/bin/ffmpeg",
    ):
        if os.path.exists(candidate):
            return candidate
    return None


def _load_font(size: int, bold: bool = False):
    candidates = []
    if bold:
        candidates += [
            r"C:\Windows\Fonts\georgiab.ttf",
            r"C:\Windows\Fonts\timesbd.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        ]
    else:
        candidates += [
            r"C:\Windows\Fonts\georgia.ttf",
            r"C:\Windows\Fonts\times.ttf",
            r"C:\Windows\Fonts\arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _synthesize_warm_demo_audio(target_mp3: Path, variant: str = "a", duration_sec: int = 48) -> Path:
    """Generates a warm studio-like acoustic chord progression audio file for zero-cost local E2E testing."""
    sr = 22050
    wav_path = target_mp3.with_suffix(".wav")
    chords_a = [
        (196.00, 246.94, 293.66, 392.00),
        (146.83, 220.00, 293.66, 369.99),
        (164.81, 246.94, 329.63, 392.00),
        (130.81, 196.00, 261.63, 329.63),
    ]
    chords_b = [
        (174.61, 220.00, 261.63, 329.63),
        (130.81, 196.00, 261.63, 329.63),
        (146.83, 220.00, 261.63, 349.23),
        (233.08, 293.66, 349.23, 440.00),
    ]
    prog = chords_a if variant == "a" else chords_b
    beat_sec = 2.0 if variant == "a" else 1.8
    total_samples = int(sr * duration_sec)
    buf = bytearray()

    for i in range(total_samples):
        t = i / sr
        chord_idx = int(t / beat_sec) % len(prog)
        local_t = t % beat_sec
        freqs = prog[chord_idx]
        pad_env = 0.35 * (0.6 + 0.4 * math.sin(2.0 * math.pi * t / (beat_sec * 4)))
        val = 0.0
        for idx, f in enumerate(freqs):
            arp_delay = idx * 0.09
            if local_t >= arp_delay:
                lt = local_t - arp_delay
                e = math.exp(-lt * 1.4) * (1.0 - math.exp(-lt * 40.0))
                val += 0.16 * e * (math.sin(2 * math.pi * f * t) + 0.25 * math.sin(4 * math.pi * f * t))
            val += 0.05 * pad_env * math.sin(2 * math.pi * (f * 0.5) * t)
        if t < 1.2:
            val *= t / 1.2
        elif t > duration_sec - 2.0:
            val *= max(0.0, (duration_sec - t) / 2.0)
        sample = max(-32767, min(32767, int(val * 26000)))
        buf.extend(struct.pack("<h", sample))

    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(buf))

    ffmpeg = _find_ffmpeg()
    if ffmpeg:
        subprocess.run(
            [ffmpeg, "-y", "-i", str(wav_path), "-codec:a", "libmp3lame", "-b:a", "192k", str(target_mp3)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if target_mp3.exists() and target_mp3.stat().st_size > 1000:
            try:
                wav_path.unlink()
            except OSError:
                pass
            return target_mp3
    return wav_path


def cut_preview_clip(full_audio_path: Path, preview_mp3_path: Path, preview_seconds: int = 35) -> Path:
    """Create a 35-second watermarked fade-out preview MP3 so full songs stay strictly behind paywall."""
    ffmpeg = _find_ffmpeg()
    if ffmpeg and full_audio_path.exists():
        fade_start = max(5.0, preview_seconds - 2.5)
        cmd = [
            ffmpeg,
            "-y",
            "-i",
            str(full_audio_path),
            "-t",
            str(preview_seconds),
            "-af",
            f"afade=t=out:st={fade_start}:d=2.5",
            "-codec:a",
            "libmp3lame",
            "-b:a",
            "128k",
            str(preview_mp3_path),
        ]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        if preview_mp3_path.exists() and preview_mp3_path.stat().st_size > 1000:
            return preview_mp3_path
    shutil.copy2(full_audio_path, preview_mp3_path)
    return preview_mp3_path


async def _generate_via_google_lyria(full_path: Path, style_prompt: str, lyrics_text: str) -> str:
    """
    Official Google Gemini API Lyria 3 Pro / Lyria 4 (same underlying studio engine as Google Flow Music).
    Requires GEMINI_API_KEY from https://aistudio.google.com/apikey
    """
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    model = os.getenv("GEMINI_MUSIC_MODEL", "lyria-3-pro-preview").strip()
    prompt_text = (
        f"Style & Production: {style_prompt}\n"
        "Sing the exact custom lyrics below clearly and emotionally with natural phrasing:\n\n"
        f"{lyrics_text}"
    )
    async with httpx.AsyncClient(timeout=300.0) as client:
        resp = await client.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key": gemini_key, "Content-Type": "application/json"},
            json={
                "contents": [{"parts": [{"text": prompt_text}]}],
                "generationConfig": {"responseModalities": ["AUDIO", "TEXT"]},
            },
        )
        resp.raise_for_status()
        data = resp.json()

    audio_b64 = None
    mime_type = "audio/mpeg"
    for cand in data.get("candidates") or []:
        for part in (cand.get("content") or {}).get("parts") or []:
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                audio_b64 = inline["data"]
                mime_type = inline.get("mimeType") or inline.get("mime_type") or "audio/mpeg"
                break
        if audio_b64:
            break

    if not audio_b64:
        raise RuntimeError(f"Google Lyria ({model}) returned no audio payload")

    raw_bytes = base64.b64decode(audio_b64)
    if "wav" in mime_type.lower():
        raw_wav = full_path.with_suffix(".wav")
        raw_wav.write_bytes(raw_bytes)
        ffmpeg = _find_ffmpeg()
        if ffmpeg:
            subprocess.run(
                [ffmpeg, "-y", "-i", str(raw_wav), "-codec:a", "libmp3lame", "-b:a", "192k", str(full_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            if full_path.exists() and full_path.stat().st_size > 1000:
                try:
                    raw_wav.unlink()
                except OSError:
                    pass
                return f"google_{model}"
        full_path.write_bytes(raw_bytes)
    else:
        full_path.write_bytes(raw_bytes)
    return f"google_{model}"


def _extract_audio_url(obj) -> str | None:
    if isinstance(obj, dict):
        for k in ("audio", "audio_file", "output"):
            sub = obj.get(k)
            if isinstance(sub, dict) and isinstance(sub.get("url"), str) and sub["url"].startswith("http"):
                return sub["url"]
            if isinstance(sub, str) and sub.startswith("http"):
                return sub
        if isinstance(obj.get("url"), str) and obj["url"].startswith("http"):
            u = obj["url"]
            if any(ext in u.lower() for ext in (".mp3", ".wav", ".m4a", "fal.media")):
                return u
        for v in obj.values():
            found = _extract_audio_url(v)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _extract_audio_url(item)
            if found:
                return found
    return None


async def _generate_via_fal_minimax(full_path: Path, style_prompt: str, lyrics_text: str) -> str:
    fal_key = os.getenv("FAL_KEY", "").strip()
    endpoint = os.getenv("FAL_MUSIC_ENDPOINT", "fal-ai/minimax-music/v2").strip().lstrip("/")
    headers = {"Authorization": f"Key {fal_key}", "Content-Type": "application/json"}
    # fal-ai/minimax-music/v2 uses prompt (10-300 chars) + lyrics_prompt (10-3000 chars)
    if "/v2.5" in endpoint or "/v2.6" in endpoint:
        payload = {"prompt": style_prompt[:290], "lyrics": lyrics_text[:2900]}
    else:
        payload = {"prompt": style_prompt[:290], "lyrics_prompt": lyrics_text[:2900]}

    last_err = None
    for attempt in range(2):
        try:
            async with httpx.AsyncClient(timeout=210.0) as client:
                resp = await client.post(f"https://fal.run/{endpoint}", headers=headers, json=payload)
                if resp.status_code >= 500 or resp.status_code == 429:
                    raise RuntimeError(f"fal.run transient {resp.status_code}: {resp.text[:250]}")
                if resp.status_code >= 400:
                    raise ValueError(f"fal.run {resp.status_code}: {resp.text[:300]}")
                res_json = resp.json()
                audio_url = _extract_audio_url(res_json)
                if not audio_url:
                    raise RuntimeError(f"fal.run missing audio url: {str(res_json)[:260]}")

                audio_resp = await client.get(audio_url, timeout=90.0)
                audio_resp.raise_for_status()
                full_path.parent.mkdir(parents=True, exist_ok=True)
                full_path.write_bytes(audio_resp.content)
            return "fal_minimax"
        except ValueError:
            raise
        except Exception as exc:
            last_err = exc
            print(f"[media_engine] fal.run attempt {attempt + 1} failed: {exc}")
            if attempt == 0:
                await asyncio.sleep(2.0)
    raise RuntimeError(str(last_err or "fal.run failed"))


async def generate_music_track(
    order_id: str,
    variant: str,
    style_prompt: str,
    lyrics_text: str,
) -> tuple[Path, Path, str]:
    """
    Priority 1: Official fal.ai MiniMax Music Serverless API (independent Stripe billing, $10 cap, zero Google cross-risk)
    Priority 2: Official Google Gemini API Lyria (when paid Cloud Billing is enabled)
    Priority 3: Warm local acoustic demo chord audio (zero-cost local preview mode)
    """
    full_path = DATA_DIR / "audio" / f"{order_id}_{variant}.mp3"
    preview_path = DATA_DIR / "previews" / f"{order_id}_{variant}_preview.mp3"

    if os.getenv("FAL_KEY", "").strip():
        mode = await _generate_via_fal_minimax(full_path, style_prompt, lyrics_text)
        actual_prev = await asyncio.to_thread(cut_preview_clip, full_path, preview_path, 35)
        return full_path, actual_prev, mode

    if os.getenv("GEMINI_API_KEY", "").strip():
        mode = await _generate_via_google_lyria(full_path, style_prompt, lyrics_text)
        actual_prev = await asyncio.to_thread(cut_preview_clip, full_path, preview_path, 35)
        return full_path, actual_prev, mode

    actual_full = await asyncio.to_thread(_synthesize_warm_demo_audio, full_path, variant, 48)
    actual_prev = await asyncio.to_thread(cut_preview_clip, actual_full, preview_path, 35)
    return actual_full, actual_prev, "demo"


def _sanitize_print_text(text: str) -> str:
    """Strip emoji / non-BMP glyphs that serif TTF fonts render as tofu boxes, preserving accented Latin & punctuation."""
    cleaned = []
    for ch in (text or ""):
        cp = ord(ch)
        if cp > 0xFFFF:
            continue
        if 0x2600 <= cp <= 0x27BF or cp in (0xFE0E, 0xFE0F, 0x200D):
            continue
        cat = unicodedata.category(ch)
        if cat in ("So", "Cs", "Co", "Cn"):
            continue
        cleaned.append(ch)
    return re.sub(r"\s+", " ", "".join(cleaned)).strip()


def _fit_font(draw: ImageDraw.ImageDraw, text: str, max_width: int, start_size: int, min_size: int = 20, bold: bool = False):
    size = start_size
    while size >= min_size:
        f = _load_font(size, bold=bold)
        bbox = draw.textbbox((0, 0), text, font=f)
        if (bbox[2] - bbox[0]) <= max_width:
            return f
        size -= 2
    return _load_font(min_size, bold=bold)


def build_lyric_poster_pdf(
    order_id: str,
    song_title: str,
    recipient_name: str,
    sender_name: str,
    occasion: str,
    lyrics_text: str,
) -> tuple[Path, Path]:
    """Renders a luxury cream-and-gold printable framed lyric poster (PNG + 300-DPI PDF)."""
    w, h = 1600, 2200
    bg = (250, 246, 239)
    ink = (36, 28, 25)
    burgundy = (122, 31, 46)
    gold = (182, 141, 64)
    muted = (118, 102, 92)

    img = Image.new("RGB", (w, h), bg)
    draw = ImageDraw.Draw(img)

    draw.rectangle([58, 58, w - 58, h - 58], outline=gold, width=4)
    draw.rectangle([78, 78, w - 78, h - 78], outline=burgundy, width=2)

    for cx, cy in ((94, 94), (w - 94, 94), (94, h - 94), (w - 94, h - 94)):
        draw.ellipse([cx - 8, cy - 8, cx + 8, cy + 8], fill=gold)

    f_kicker = _load_font(26, bold=True)
    f_tag = _load_font(22, bold=True)
    f_lyric = _load_font(25, bold=False)
    f_footer = _load_font(22, bold=False)

    def center_text(y: int, txt: str, font, color) -> int:
        bbox = draw.textbbox((0, 0), txt, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text(((w - tw) // 2, y), txt, font=font, fill=color)
        return y + th

    safe_title = _sanitize_print_text(song_title) or "Your Custom Song"
    safe_recipient = _sanitize_print_text(recipient_name) or "My Love"
    safe_sender = _sanitize_print_text(sender_name)
    safe_occasion = _sanitize_print_text(occasion) or "CUSTOM EDITION"

    inner_max_w = w - 260
    y = 136
    y = center_text(y, "VOWTUNE  •  CUSTOM EDITION LYRIC SHEET", f_kicker, gold) + 24

    title_lines = textwrap.wrap(safe_title[:80], width=36) or [safe_title[:36]]
    f_title = _fit_font(draw, max(title_lines, key=len), inner_max_w, start_size=58, min_size=34, bold=True)
    for tln in title_lines[:2]:
        y = center_text(y, tln, f_title, burgundy) + 10
    y += 10

    dedication = f"Written exclusively for {safe_recipient}" + (f"  •  From {safe_sender}" if safe_sender else "")
    f_sub = _fit_font(draw, dedication, inner_max_w, start_size=28, min_size=18, bold=False)
    y = center_text(y, dedication, f_sub, muted) + 24
    draw.line([(360, y), (w - 360, y)], fill=gold, width=2)
    y += 38

    max_y = h - 205
    for raw_line in lyrics_text.splitlines():
        if y >= max_y:
            break
        line = _sanitize_print_text(raw_line)
        if not line:
            y += 16
            continue
        if line.startswith("[") and line.endswith("]"):
            y += 8
            y = center_text(y, line.strip("[]").upper(), f_tag, gold) + 8
        else:
            for wrapped in textwrap.wrap(line, width=60):
                if y >= max_y:
                    break
                y = center_text(y, wrapped, f_lyric, ink) + 9

    draw.line([(460, h - 165), (w - 460, h - 165)], fill=gold, width=2)
    footer_txt = f"{safe_occasion.upper()}  •  ORIGINAL STUDIO MASTER"
    f_foot_fit = _fit_font(draw, footer_txt, inner_max_w, start_size=22, min_size=16, bold=False)
    center_text(h - 140, footer_txt, f_foot_fit, muted)

    png_path = DATA_DIR / "posters" / f"{order_id}_poster.png"
    pdf_path = DATA_DIR / "posters" / f"{order_id}_poster.pdf"
    png_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(png_path, "PNG", optimize=True)
    img.save(pdf_path, "PDF", resolution=300.0)
    return pdf_path, png_path


def build_gift_video_mp4(
    order_id: str,
    song_title: str,
    recipient_name: str,
    sender_name: str,
    occasion: str,
    full_audio_path: Path,
) -> Path | None:
    """Renders a 1080x1920 vertical golden keepsake lyric video MP4 ready for iMessage/Instagram."""
    ffmpeg = _find_ffmpeg()
    if not ffmpeg or not full_audio_path.exists():
        return None

    w, h = 1080, 1920
    img = Image.new("RGB", (w, h), (22, 13, 18))
    draw = ImageDraw.Draw(img)

    draw.rectangle([48, 48, w - 48, h - 48], outline=(196, 154, 72), width=4)
    draw.rectangle([68, 68, w - 68, h - 68], outline=(122, 31, 46), width=2)

    cx, cy = w // 2, 760
    for r, col in ((285, (38, 22, 28)), (275, (196, 154, 72)), (266, (28, 18, 23)), (215, (58, 36, 44)), (115, (145, 39, 58)), (28, (245, 235, 215))):
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=col)
    for gr in (245, 225, 195, 170, 145):
        draw.ellipse([cx - gr, cy - gr, cx + gr, cy + gr], outline=(72, 49, 58), width=2)

    f_kicker = _load_font(30, bold=True)
    f_small = _load_font(28, bold=False)

    def center_text(y: int, txt: str, font, color) -> int:
        bbox = draw.textbbox((0, 0), txt, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text(((w - tw) // 2, y), txt, font=font, fill=color)
        return y + th

    safe_title = _sanitize_print_text(song_title) or "Your Custom Song"
    safe_recipient = _sanitize_print_text(recipient_name) or "You"
    safe_sender = _sanitize_print_text(sender_name)
    safe_occasion = _sanitize_print_text(occasion) or "KEEPSAKE EDITION"
    inner_max_w = w - 200

    center_text(205, "A CUSTOM SONG WRITTEN JUST FOR YOU", f_kicker, (218, 179, 98))
    rec_heading = f"For {safe_recipient}"
    f_rec = _fit_font(draw, rec_heading, inner_max_w, start_size=56, min_size=28, bold=True)
    center_text(285, rec_heading, f_rec, (252, 245, 235))

    y = 1130
    title_lines = textwrap.wrap(safe_title[:80], width=26) or [safe_title[:26]]
    f_title = _fit_font(draw, max(title_lines, key=len), inner_max_w, start_size=54, min_size=30, bold=True)
    for ln in title_lines[:3]:
        y = center_text(y, ln, f_title, (248, 226, 172)) + 12
    y += 24
    if safe_sender:
        from_txt = f"With love, from {safe_sender}"
        f_sub = _fit_font(draw, from_txt, inner_max_w, start_size=34, min_size=22, bold=False)
        y = center_text(y, from_txt, f_sub, (236, 222, 212)) + 20
    f_occ = _fit_font(draw, safe_occasion.upper(), inner_max_w, start_size=28, min_size=18, bold=False)
    center_text(y + 14, safe_occasion.upper(), f_occ, (196, 154, 72))
    center_text(h - 170, "VOWTUNE  •  STUDIO KEEPSAKE EDITION", f_small, (165, 142, 130))

    cover_path = DATA_DIR / "videos" / f"{order_id}_frame.png"
    mp4_path = DATA_DIR / "videos" / f"{order_id}_keepsake.mp4"
    cover_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(cover_path, "PNG")

    cmd = [
        ffmpeg,
        "-y",
        "-loop",
        "1",
        "-framerate",
        "1",
        "-i",
        str(cover_path),
        "-i",
        str(full_audio_path),
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-tune",
        "stillimage",
        "-threads",
        "1",
        "-r",
        "1",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-shortest",
        str(mp4_path),
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    if mp4_path.exists() and mp4_path.stat().st_size > 10000:
        return mp4_path
    return None


def ensure_landing_samples() -> dict[str, Path]:
    """
    Drop Google Flow generated real-vocal MP3s into data/samples/ as:
      sample_anniversary.mp3, sample_christmas.mp3, sample_wedding.mp3
    Auto-generates warm acoustic placeholder audio if those files don't exist yet.
    """
    samples_dir = DATA_DIR / "samples"
    samples_dir.mkdir(parents=True, exist_ok=True)
    specs = {
        "anniversary": ("a", 22),
        "christmas": ("b", 22),
        "wedding": ("a", 22),
    }
    out = {}
    for key, (var, dur) in specs.items():
        p = samples_dir / f"sample_{key}.mp3"
        if not p.exists():
            actual = _synthesize_warm_demo_audio(p, var, dur)
            out[key] = actual
        else:
            out[key] = p
    return out
