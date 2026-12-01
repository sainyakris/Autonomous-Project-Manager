from collections import defaultdict

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Project, User, project_members, task_dependencies


async def load_dependencies(db: AsyncSession, task_ids: list[str]) -> dict[str, list[str]]:
    deps: dict[str, list[str]] = defaultdict(list)
    if not task_ids:
        return deps
    rows = await db.execute(
        select(task_dependencies.c.task_id, task_dependencies.c.depends_on_id).where(
            task_dependencies.c.task_id.in_(task_ids)
        )
    )
    for task_id, depends_on_id in rows:
        deps[task_id].append(depends_on_id)
    return deps


async def get_team(db: AsyncSession, project: Project) -> list[User]:
    """The owner plus everyone added as a member of THIS project."""
    member_ids = select(project_members.c.user_id).where(
        project_members.c.project_id == project.id
    )
    result = await db.scalars(
        select(User)
        .where(or_(User.id == project.owner_id, User.id.in_(member_ids)))
        .order_by(User.name)
    )
    return list(result.all())