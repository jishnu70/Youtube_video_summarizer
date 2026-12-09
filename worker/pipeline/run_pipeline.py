import logging
import time

from worker.pipeline.extraction import download_audio, extract_metadata_and_captions
from worker.pipeline.langchain_summary import get_summarizer
from worker.pipeline.whisper_stt import CorrectionService, WhisperSTT

logger = logging.getLogger(__name__)

_stt = WhisperSTT(model_size="tiny")
_correction = CorrectionService()


async def run_media_summarization_pipeline(video_url: str) -> dict:
    t0 = time.perf_counter()
    media = await extract_metadata_and_captions(video_url)
    t_extract = time.perf_counter() - t0

    t_stt = 0.0
    if media.transcript:
        transcript = media.transcript
        native_captions = True
        model_used = None
    else:
        t1 = time.perf_counter()
        audio = await download_audio(video_url)
        transcript = await _stt.transcribe(audio)
        transcript = _correction.clean(transcript)
        t_stt = time.perf_counter() - t1
        native_captions = False
        model_used = "whisper-tiny"

    t2 = time.perf_counter()
    summary = await get_summarizer().summarize(transcript)
    t_llm = time.perf_counter() - t2

    logger.info(
        "Pipeline timings for %s -> extract=%.2fs, stt=%.2fs, llm=%.2fs, total=%.2fs",
        video_url,
        t_extract,
        t_stt,
        t_llm,
        time.perf_counter() - t0,
    )

    return {
        "title": media.title,
        "duration": media.duration,
        "transcript": transcript,
        "has_native_captions": native_captions,
        "stt_model_used": model_used,
        "summary_text": summary,
    }
