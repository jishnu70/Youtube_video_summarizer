# worker/db.py

import logging
from functools import lru_cache
from uuid import UUID

from sqlalchemy.orm import selectinload
from sqlmodel import desc, select
from sqlmodel.ext.asyncio.session import AsyncSession

from worker.models.summary import Summary
from worker.models.task import Task
from worker.models.video import Video

logger = logging.getLogger(__name__)


class DatabaseRepository:
    # -----------------------------------------------------------------------------
    # --------------------------- Video Operations --------------------------------
    # -----------------------------------------------------------------------------

    async def fetch_video_using_url(self, db: AsyncSession, url: str) -> Video | None:
        """
        Fetches a video record from the database based on its URL.

        Args:
            db (AsyncSession): The database session.
            url (str): The URL of the video.

        Returns:
            Video | None: The video object if found, otherwise None.
        """
        query = (
            select(Video).where(Video.url == url).limit(1)
            # no need to joinedload summary as we are fetching video to get access
            # to the pre-saved transcript for any given url.
        )
        try:
            result = await db.exec(query)
            video = result.first()
            return video
        except Exception as e:  # noqa: BLE001
            logger.error(f"Error fetching video by URL: {e}")
            return None

    async def create_video(self, db: AsyncSession, video: Video) -> Video | None:
        """
        Creates a new video record in the database.

        Args:
            db (AsyncSession): The database session.
            video (Video): The video object to be created.

        Returns:
            Video | None: The created video object if successful, otherwise None.
        """
        db.add(video)
        await db.flush()
        await db.refresh(video)
        return video

    async def fetch_summary_for_task(
        self, db: AsyncSession, task_id: str
    ) -> Summary | None:
        result = await db.exec(
            select(Summary)
            .options(selectinload(Summary.video))  # type: ignore
            .where(Summary.task_id == task_id)
            .limit(1)
        )
        return result.first()

    # -----------------------------------------------------------------------------
    # --------------------------- Summary Operations ------------------------------
    # -----------------------------------------------------------------------------

    async def create_summary(
        self, db: AsyncSession, summary: Summary
    ) -> Summary | None:
        """
        Creates a new summary record in the database.

        Args:
            db (AsyncSession): The database session.
            summary (Summary): The summary object to be created.

        Returns:
            Summary | None: The created summary object if successful, otherwise None.
        """
        db.add(summary)
        await db.flush()
        await db.refresh(summary)
        return summary

    # -----------------------------------------------------------------------------
    # --------------------------- Task Operations ---------------------------------
    # -----------------------------------------------------------------------------

    async def fetch_task_using_id(self, db: AsyncSession, task_id: str) -> Task | None:
        """
        Fetches a task from the database based on its ID.

        Args:
            db (AsyncSession): The database session.
            task_id (str): The ID of the task.

        Returns:
            Task | None: The task object if found, otherwise None.
        """
        try:
            task_uuid = UUID(task_id)
        except ValueError:
            logger.error("Invalid task UUID: %s", task_id)
            return None
        query = select(Task).where(Task.id == task_uuid)
        try:
            result = await db.exec(query)
            task = result.first()
            return task
        except Exception as e:  # noqa: BLE001
            logger.error(f"Error fetching task by ID: {e}")
            return None

    async def fetch_task_using_url(self, db: AsyncSession, url: str) -> Task | None:
        """
        Fetches the task associated with a video from the database based on its URL.

        Args:
            db (AsyncSession): The database session.
            url (str): The URL of the video.

        Returns:
            Task | None: The task associated with the video if found, otherwise None.
        """
        query = (
            select(Task).where(Task.url == url).order_by(desc(Task.created_at)).limit(1)
        )
        try:
            result = await db.exec(query)
            task = result.first()
            return task
        except Exception as e:  # noqa: BLE001
            logger.error(f"Error fetching task by URL: {e}")
            return None

    async def update_task(self, db: AsyncSession, task: Task) -> Task | None:
        """
        Updates an existing task in the database.

        Args:
            db (AsyncSession): The database session.
            task (Task): The task to be updated.

        Returns:
            Task | None: The updated task if successful, otherwise None.
        """
        await db.flush()
        return task

    async def save(self, db: AsyncSession) -> None:
        await db.commit()


@lru_cache
def get_database_repository() -> DatabaseRepository:
    """
    Returns a cached instance of the DatabaseRepository.

    Returns:
        DatabaseRepository: An instance of the DatabaseRepository.
    """
    return DatabaseRepository()
