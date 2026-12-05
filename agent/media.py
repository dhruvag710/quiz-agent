"""Turns a raw demo recording into a GIF and a narrated MP4, using ffmpeg and edge-tts."""

import asyncio
import subprocess

import edge_tts

VOICE = "en-US-AvaNeural"
GIF_WIDTH = 960
GIF_MAX_BYTES = 4 * 1024 * 1024
GIF_SETTINGS = [(12, 256), (10, 128), (8, 64)]  # (fps, colours), tried in order until small enough
POSTER_SECONDS = 1.2  # each GIF opens on the demo's final frame for this long


def run(cmd):
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed: {result.stderr.strip()[-800:]}")
    return result.stdout


def ffmpeg(*args):
    run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *map(str, args)])


def duration(path):
    """Length of a media file in seconds."""
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)])
    return float(out.strip())


def trim(raw_video, start_seconds, out_path):
    """Cut the page-loading part off the start and re-encode to H.264."""
    ffmpeg(
        "-ss", f"{start_seconds:.2f}", "-i", raw_video,
        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
        out_path,
    )


def result_first(video, out_path, frame_path):
    """The video, preceded by its final frame (the feature's result) for POSTER_SECONDS.

    Email clients that show only a GIF's first frame (e.g. Outlook desktop) then still
    show the feature, instead of the start screen that every demo begins on.
    """
    ffmpeg("-sseof", "-1", "-i", video, "-update", "1", frame_path)  # keeps overwriting: ends on the last frame
    ffmpeg(
        "-loop", "1", "-framerate", "25", "-t", f"{POSTER_SECONDS}", "-i", frame_path,
        "-i", video,
        "-filter_complex",
        "[0:v]fps=25,format=yuv420p,setsar=1[poster];"
        "[1:v]fps=25,format=yuv420p,setsar=1[demo];"
        "[poster][demo]concat=n=2:v=1:a=0[v]",
        "-map", "[v]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
        out_path,
    )


def make_gif(video, gif_path):
    """960 px wide, looping GIF with a per-video palette. Lowers fps/colours if it gets too big."""
    for fps, colours in GIF_SETTINGS:
        ffmpeg(
            "-i", video,
            "-filter_complex",
            f"fps={fps},scale={GIF_WIDTH}:-1:flags=lanczos,split[a][b];"
            f"[a]palettegen=max_colors={colours}:stats_mode=diff[p];"
            f"[b][p]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle",
            "-loop", "0",
            gif_path,
        )
        size = gif_path.stat().st_size
        if size <= GIF_MAX_BYTES:
            break
    return size, fps


def make_voice(text, mp3_path):
    """Speak the narration with edge-tts (needs internet)."""
    asyncio.run(edge_tts.Communicate(text, VOICE).save(str(mp3_path)))


def make_mp4(video, voice, mp4_path):
    """Video + voice-over. If the voice is longer than the video, hold the last frame."""
    if voice is None:
        ffmpeg("-i", video, "-c", "copy", "-movflags", "+faststart", mp4_path)
        return
    hold = max(0.0, duration(voice) - duration(video) + 0.5)
    ffmpeg(
        "-i", video, "-i", voice,
        "-filter_complex", f"[0:v]tpad=stop_mode=clone:stop_duration={hold:.2f}[v]",
        "-map", "[v]", "-map", "1:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
        mp4_path,
    )


def make_media(raw_video, trim_start, narration, media_dir, name, work_dir):
    """Make <name>.gif and <name>.mp4 in media_dir. Intermediate files go in work_dir."""
    trimmed = work_dir / f"{name}.mp4"
    trim(raw_video, trim_start, trimmed)

    gif_source = work_dir / f"{name}.gif-source.mp4"
    result_first(trimmed, gif_source, work_dir / f"{name}.last-frame.png")
    gif = media_dir / f"{name}.gif"
    gif_bytes, gif_fps = make_gif(gif_source, gif)

    voice = work_dir / f"{name}.mp3"
    voice_error = None
    try:
        if not narration.strip():
            raise ValueError("the feature has no narration")
        make_voice(narration, voice)
    except Exception as e:  # edge-tts raises network errors of several kinds
        voice, voice_error = None, f"{type(e).__name__}: {e}"

    mp4 = media_dir / f"{name}.mp4"
    make_mp4(trimmed, voice, mp4)

    return {
        "gif": gif,
        "gif_bytes": gif_bytes,
        "gif_fps": gif_fps,
        "mp4": mp4,
        "video_seconds": duration(trimmed),
        "mp4_seconds": duration(mp4),
        "voice_error": voice_error,
    }
