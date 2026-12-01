import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_owned_project
from app.db.database import get_db
from app.models.models import Decision, DecisionAction, DecisionStatus, Project, Task, User
from app.schemas.autonomy import DecisionOut, RunResult
from app.services.autonomy import run_cycle
from app.services.decisions import apply_action
from app.services.llm import LLMError
from app.services.queries import get_team

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/projects/{project_id}", tags=["Autonomy"])


@router.post("/autonomy/run", response_model=RunResult)
async def run_autonomy(
    project: Project = Depends(get_owned_project), db: AsyncSession = Depends(get_db)
):
    try:
        findings, decisions = await run_cycle(db, project)
    except LLMError:
        await db.rollback()
        logger.exception("autonomy run failed")
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "The AI service failed. Nothing was changed. Try again.")
    await db.commit()
    for d in decisions:
        await db.refresh(d)  # loads created_at, which the database generated
    return RunResult(
        findings=findings,
        executed=sum(d.status == DecisionStatus.EXECUTED for d in decisions),
        escalated=sum(d.status == DecisionStatus.ESCALATED for d in decisions),
        decisions=decisions,
    )


@router.get("/decisions", response_model=list[DecisionOut])
async def list_decisions(
    status_filter: DecisionStatus | None = Query(default=None, alias="status"),
    project: Project = Depends(get_owned_project),
    db: AsyncSession = Depends(get_db),
):
    query = (
        select(Decision)
        .where(Decision.project_id == project.id)
        .order_by(Decision.created_at.desc())
    )
    if status_filter is not None:
        query = query.where(Decision.status == status_filter)
    return (await db.scalars(query)).all()


async def _open_decision(db: AsyncSession, project: Project, decision_id: str) -> Decision:
    decision = await db.scalar(
        select(Decision).where(Decision.id == decision_id, Decision.project_id == project.id)
    )
    if decision is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Decision not found")
    if decision.status != DecisionStatus.ESCALATED:
        raise HTTPException(status.HTTP_409_CONFLICT, "Decision is already resolved")
    return decision


@router.post("/decisions/{decision_id}/approve", response_model=DecisionOut)
async def approve(
    decision_id: str,
    project: Project = Depends(get_owned_project),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    decision = await _open_decision(db, project, decision_id)
    now = datetime.now(timezone.utc)

    if decision.action != DecisionAction.ESCALATE:  # actionable proposal: apply it
        task = await db.get(Task, decision.task_id) if decision.task_id else None
        if task is None or task.project_id != project.id:
            raise HTTPException(status.HTTP_409_CONFLICT, "The task no longer exists")
        if decision.action == DecisionAction.ASSIGN:
            team_ids = {u.id for u in await get_team(db, project)}
            if decision.params.get("assignee_id") not in team_ids:  # team may have changed
                raise HTTPException(status.HTTP_409_CONFLICT, "Assignee is no longer on the team")
        apply_action(task, decision.action, decision.params, now)

    decision.status = DecisionStatus.APPROVED
    decision.resolved_at = now
    decision.resolved_by = user.id
    await db.commit()
    await db.refresh(decision)
    return decision


@router.post("/decisions/{decision_id}/reject", response_model=DecisionOut)
async def reject(
    decision_id: str,
    project: Project = Depends(get_owned_project),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    decision = await _open_decision(db, project, decision_id)
    decision.status = DecisionStatus.REJECTED
    decision.resolved_at = datetime.now(timezone.utc)
    decision.resolved_by = user.id
    await db.commit()
    await db.refresh(decision)
    return decision