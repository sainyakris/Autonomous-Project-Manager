from dataclasses import dataclass
from datetime import datetime

from app.models.models import TaskStatus

RULE_UNASSIGNED = "unassigned"
RULE_OVERDUE = "overdue"
RULE_BLOCKED = "blocked"


@dataclass(frozen=True)
class Finding:
    rule: str
    task_id: str
    detail: str


def detect_findings(tasks, deps: dict[str, list[str]], now: datetime) -> list[Finding]:
    """Pure function: tasks + dependency map + clock in, findings out.
    No database, no LLM. Blocked and overdue work comes first so it
    survives the per-run cap."""
    by_id = {t.id: t for t in tasks}
    blocked: list[Finding] = []
    overdue: list[Finding] = []
    unassigned: list[Finding] = []

    for t in tasks:
        if t.status == TaskStatus.DONE:
            continue

        if t.status == TaskStatus.BLOCKED:
            blocked.append(Finding(RULE_BLOCKED, t.id, "Task is marked blocked."))
        elif t.status == TaskStatus.IN_PROGRESS:
            pending = [
                by_id[d].title
                for d in deps.get(t.id, [])
                if d in by_id and by_id[d].status != TaskStatus.DONE
            ]
            if pending:
                blocked.append(
                    Finding(
                        RULE_BLOCKED,
                        t.id,
                        "Started before its dependencies were done: " + ", ".join(pending),
                    )
                )

        if t.due_date is not None and t.due_date < now:
            overdue.append(
                Finding(
                    RULE_OVERDUE,
                    t.id,
                    f"Due {t.due_date.date().isoformat()}, today is {now.date().isoformat()}.",
                )
            )

        if t.assignee_id is None:
            unassigned.append(Finding(RULE_UNASSIGNED, t.id, "Task has no assignee."))

    return blocked + overdue + unassigned