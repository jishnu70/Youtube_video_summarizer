import asyncio
import json
import logging
import urllib.parse
import urllib.request
from dataclasses import dataclass
from io import BytesIO

import yt_dlp
from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api._errors import (
    NoTranscriptFound,
    TranscriptsDisabled,
    VideoUnavailable,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExtractedMedia:
    title: str | None
    duration: int | None
    transcript: str | None
    audio: BytesIO | None


def _extract_video_id(url: str) -> str | None:
    parsed = urllib.parse.urlparse(url.strip())
    domain = parsed.netloc.lower()
    path = parsed.path

    if "youtu.be" in domain:
        segments = [seg for seg in path.split("/") if seg]
        return segments[0] if segments else None

    if "youtube.com" in domain:
        query = urllib.parse.parse_qs(parsed.query)
        if (qv := query.get("v")) and qv:
            return qv[0]
        if path.lower().startswith(("/embed/", "/v/", "/shorts/")):
            segments = [seg for seg in path.split("/") if seg]
            if len(segments) >= 2:
                return segments[1]
    return None


def _fetch_transcript_api(video_id: str, language: str) -> str | None:
    languages = [language] if language == "en" else [language, "en"]
    try:
        api = YouTubeTranscriptApi()
        fetched = api.fetch(video_id, languages=languages)
        text = " ".join(
            snippet.text.replace("\n", " ").strip()
            for snippet in fetched
            if getattr(snippet, "text", "").strip()
        ).strip()
        return text or None
    except (TranscriptsDisabled, NoTranscriptFound, VideoUnavailable):
        logger.info("No captions available via transcript API for %s", video_id)
        return None
    except Exception as exc:  # noqa: BLE001
        logger.warning("Transcript API lookup failed for %s: %s", video_id, exc)
        return None


def _fetch_oembed_title(url: str) -> str | None:
    oembed_url = f"https://youtube.com{urllib.parse.quote(url, safe='')}&format=json"
    try:
        with urllib.request.urlopen(oembed_url, timeout=5) as response:
            data = json.loads(response.read().decode("utf-8"))
            return data.get("title")
    except Exception as exc:  # noqa: BLE001
        logger.debug("oEmbed title lookup failed for %s: %s", url, exc)
        return None


def _metadata_and_captions(url: str, language: str) -> ExtractedMedia:
    video_id = _extract_video_id(url)
    transcript = _fetch_transcript_api(video_id, language) if video_id else None

    # Fast path: skip slow yt-dlp JS extraction when transcript is already available
    if transcript is not None:
        title = _fetch_oembed_title(url)
        return ExtractedMedia(
            title=title,
            duration=None,
            transcript=transcript,
            audio=None,
        )

    # Fallback path: fetch full metadata via yt-dlp before audio download
    options = {
        "quiet": True,
        "skip_download": True,
        "remote_components": ["ejs:github"],
        "socket_timeout": 30,
        "retries": 2,
        "extractor_retries": 2,
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=False)
        title = info.get("title")
        duration = int(info["duration"]) if info.get("duration") else None

    return ExtractedMedia(
        title=title,
        duration=duration,
        transcript=None,
        audio=None,
    )


async def extract_metadata_and_captions(
    url: str, language: str = "en"
) -> ExtractedMedia:
    return await asyncio.to_thread(_metadata_and_captions, url, language)


async def download_audio(url: str) -> BytesIO:
    yt = await asyncio.create_subprocess_exec(
        "yt-dlp",
        "--quiet",
        "--no-warnings",
        "--remote-components",
        "ejs:github",
        "--socket-timeout",
        "30",
        "--retries",
        "2",
        "--extractor-retries",
        "2",
        "-f",
        "bestaudio/best",
        "-o",
        "-",
        url,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    ffmpeg = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-loglevel",
        "error",
        "-i",
        "pipe:0",
        "-ar",
        "16000",
        "-ac",
        "1",
        "-f",
        "wav",
        "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    async def pump() -> None:
        assert yt.stdout is not None
        assert ffmpeg.stdin is not None
        try:
            while chunk := await yt.stdout.read(64 * 1024):
                ffmpeg.stdin.write(chunk)
                await ffmpeg.stdin.drain()
        finally:
            ffmpeg.stdin.close()
            await ffmpeg.stdin.wait_closed()

    assert ffmpeg.stdout is not None
    assert yt.stderr is not None
    assert ffmpeg.stderr is not None

    _, audio_bytes, yt_err_bytes, ffmpeg_err_bytes = await asyncio.wait_for(
        asyncio.gather(
            pump(),
            ffmpeg.stdout.read(),
            yt.stderr.read(),
            ffmpeg.stderr.read(),
        ),
        timeout=300,
    )
    yt_code, ffmpeg_code = await yt.wait(), await ffmpeg.wait()
    if yt_code or ffmpeg_code:
        yt_stderr = yt_err_bytes.decode(errors="replace")
        ffmpeg_stderr = ffmpeg_err_bytes.decode(errors="replace")
        raise RuntimeError(
            f"Audio extraction failed (yt-dlp={yt_code}, ffmpeg={ffmpeg_code}): "
            f"{yt_stderr or ffmpeg_stderr}".strip()
        )
    audio = BytesIO(audio_bytes)
    audio.seek(0)
    return audio
