# app/routes/router.py
from typing import Annotated

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from sqlmodel.ext.asyncio.session import AsyncSession

from app.database import get_async_session
from app.models import Summary, Task
from app.models.schemas import (
    TaskStatusResponse,
    VideoSummaryRequest,
)
from app.service import (
    SummaryService,
    TaskService,
    get_summary_service,
    get_task_service,
)
from app.utils.constants import RateLimitConstants, TaskStatus
from app.utils.exceptions import DataNotFound
from app.utils.rate_limiting import rl_is_allowed
from app.utils.url_validation import validate_youtube_url

router = APIRouter(
    prefix="/api",
    tags=["API"],
    dependencies=[
        Depends(
            rl_is_allowed(
                max_requests=RateLimitConstants.MAX_REQUESTS,
                window_size=RateLimitConstants.WINDOW_SIZE,
            )
        )
    ],
)


@router.get(
    "/summary/{video_url:path}",
    status_code=status.HTTP_200_OK,
    response_model=Summary,
    response_model_exclude={"id", "video_id", "task_id"},
)
async def get_summary(
    db_session: Annotated[AsyncSession, Depends(get_async_session)],
    service: Annotated[SummaryService, Depends(get_summary_service)],
    video_url: str,
):
    try:
        return await service.fetch_summary(db_session, video_url)
    except DataNotFound as e:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"detail": str(e)},
        )


@router.post(
    "/summary",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=Task,
    response_model_exclude={"id", "summary"},
)
async def generate_summary(
    payload: VideoSummaryRequest,
    _: Annotated[bool, Depends(validate_youtube_url)],
    db_session: Annotated[AsyncSession, Depends(get_async_session)],
    service: Annotated[TaskService, Depends(get_task_service)],
):
    return await service.get_or_create_task(db_session, payload.url)


@router.get(
    "/task/{polling_id}",
    status_code=status.HTTP_200_OK,
    response_model=TaskStatusResponse,
    response_model_exclude={
        "task": {"id"},
        "summary": {"id", "video_id", "task_id"},
    },
)
async def poll_task_status(
    db_session: Annotated[AsyncSession, Depends(get_async_session)],
    service: Annotated[TaskService, Depends(get_task_service)],
    summary_service: Annotated[SummaryService, Depends(get_summary_service)],
    polling_id: str,
):
    result = await service.fetch_task_using_polling_id(db_session, polling_id)
    summary = result.summary
    if result.status == TaskStatus.COMPLETED and summary is None:
        try:
            summary = await summary_service.fetch_summary(db_session, result.url)
        except DataNotFound:
            summary = None
    return TaskStatusResponse(task=result, summary=summary)
