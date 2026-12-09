import logging
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from arq.connections import RedisSettings
from sqlalchemy.exc import IntegrityError

from worker.config import get_settings
from worker.constants import TaskStatus
from worker.db.database import close_db, get_session, init_db
from worker.db.db import get_database_repository
from worker.models import Summary, Task, Video
from worker.pipeline import run_media_summarization_pipeline
from worker.pipeline.langchain_summary import get_summarizer

logger = logging.getLogger(__name__)
settings = get_settings()
repository = get_database_repository()


async def _sync_task_cache(ctx: dict[Any, Any], task: Task) -> None:
    redis = ctx.get("redis")
    if redis is None:
        logger.warning("ARQ Redis pool is unavailable for task cache sync")
        return
    url_key = f"task:url:{task.url}"
    polling_key = f"task:polling_id:{task.polling_id}"
    if task.status == TaskStatus.COMPLETED:
        await redis.delete(url_key, polling_key)
        return

    expiration = 15 if task.status in {TaskStatus.PENDING, TaskStatus.IN_PROGRESS} else 3600
    serialized_task = task.model_dump_json()
    await redis.set(url_key, serialized_task, ex=expiration)
    await redis.set(polling_key, serialized_task, ex=expiration)


async def process_video_summary_job(
    ctx: dict[Any, Any], task_id: str, video_url: str
) -> str:
    async with get_session() as session:
        task = await repository.fetch_task_using_id(session, task_id)
        if task is None:
            logger.error("Task %s was not found", task_id)
            return "task_not_found"

        task.status = TaskStatus.IN_PROGRESS
        task.updated_at = datetime.now(UTC)
        await repository.update_task(session, task)
        await repository.save(session)
        await _sync_task_cache(ctx, task)

        try:
            existing_summary = await repository.fetch_summary_for_task(session, task_id)
            if existing_summary is not None:
                task.status = TaskStatus.COMPLETED
                task.updated_at = datetime.now(UTC)
                await repository.update_task(session, task)
                await repository.save(session)
                await _sync_task_cache(ctx, task)
                return "success"

            existing_video = await repository.fetch_video_using_url(session, video_url)
            if existing_video and existing_video.transcript:
                pipeline_result = {
                    "title": existing_video.title,
                    "duration": existing_video.duration,
                    "transcript": existing_video.transcript,
                    "has_native_captions": existing_video.has_native_captions,
                    "stt_model_used": existing_video.stt_model_used,
                    "summary_text": await get_summarizer().summarize(
                        existing_video.transcript
                    ),
                }
                video = existing_video
            else:
                pipeline_result = await run_media_summarization_pipeline(video_url)
                video = Video(
                    url=video_url,
                    title=pipeline_result["title"],
                    duration=pipeline_result["duration"],
                    transcript=pipeline_result["transcript"],
                    has_native_captions=pipeline_result["has_native_captions"],
                    stt_model_used=pipeline_result["stt_model_used"],
                )
                try:
                    await repository.create_video(session, video)
                except IntegrityError:
                    await session.rollback()
                    existing_video = await repository.fetch_video_using_url(
                        session, video_url
                    )
                    if existing_video is None:
                        raise
                    video = existing_video
                    task = await repository.fetch_task_using_id(session, task_id)
                    if task is None:
                        raise RuntimeError(
                            f"Task {task_id} disappeared during video conflict recovery"
                        )

            summary = Summary(
                video_id=video.id,
                task_id=task.id,
                summary_text=pipeline_result["summary_text"],
            )
            await repository.create_summary(session, summary)
            task.status = TaskStatus.COMPLETED
            task.updated_at = datetime.now(UTC)
            await repository.update_task(session, task)
            await repository.save(session)
            await _sync_task_cache(ctx, task)
            await ctx["redis"].delete(f"summary_cache:{video.url}")
            return "success"
        except Exception as exc:
            logger.exception("Pipeline failed for task %s", task_id)
            await session.rollback()
            task = await repository.fetch_task_using_id(session, task_id)
            if task is not None:
                task.status = TaskStatus.FAILED
                task.err_message = f"Pipeline processing failed: {exc}"
                task.updated_at = datetime.now(UTC)
                await repository.update_task(session, task)
                await repository.save(session)
                await _sync_task_cache(ctx, task)
            return "failed_pipeline_execution"


async def on_startup(ctx: dict[Any, Any]) -> None:
    await init_db()
    get_summarizer()
    logger.info("Gemini summarizer configured with model %s", settings.GEMINI_MODEL)
    logger.info("Worker is online")


async def on_shutdown(ctx: dict[Any, Any]) -> None:
    await close_db()


class WorkerSettings:
    functions = [process_video_summary_job]
    max_jobs = 1
    job_timeout = 1800
    on_startup = on_startup
    on_shutdown = on_shutdown
    parsed_redis = urlparse(settings.REDIS_URL)
    redis_settings = RedisSettings(
        host=parsed_redis.hostname or "localhost",
        port=parsed_redis.port or 6379,
        username=parsed_redis.username,
        password=parsed_redis.password,
        ssl=parsed_redis.scheme == "rediss",
    )
