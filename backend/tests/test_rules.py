from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.models.models import TaskStatus
from app.services.rules import RULE_BLOCKED, RULE_OVERDUE, RULE_UNASSIGNED, detect_findings

NOW = datetime(2026, 6, 1, tzinfo=timezone.utc)


def task(id, status=TaskStatus.TODO, assignee="u1", due=None):
    return SimpleNamespace(id=id, title=f"Task {id}", status=status, assignee_id=assignee, due_date=due)


def found(tasks, deps=None):
    return [(f.rule, f.task_id) for f in detect_findings(tasks, deps or {}, NOW)]


def test_unassigned_task_is_found():
    assert found([task("a", assignee=None)]) == [(RULE_UNASSIGNED, "a")]


def test_done_tasks_are_ignored():
    assert found([task("a", status=TaskStatus.DONE, assignee=None, due=NOW - timedelta(days=5))]) == []


def test_overdue_task_is_found():
    assert found([task("a", due=NOW - timedelta(days=1))]) == [(RULE_OVERDUE, "a")]


def test_future_due_date_is_fine():
    assert found([task("a", due=NOW + timedelta(days=1))]) == []


def test_blocked_status_is_found():
    assert found([task("a", status=TaskStatus.BLOCKED)]) == [(RULE_BLOCKED, "a")]


def test_started_before_dependency_done_is_blocked():
    tasks = [task("a"), task("b", status=TaskStatus.IN_PROGRESS)]
    assert found(tasks, {"b": ["a"]}) == [(RULE_BLOCKED, "b")]


def test_started_after_dependency_done_is_fine():
    tasks = [task("a", status=TaskStatus.DONE), task("b", status=TaskStatus.IN_PROGRESS)]
    assert found(tasks, {"b": ["a"]}) == []


def test_blocked_comes_before_unassigned():
    tasks = [task("a", assignee=None), task("b", status=TaskStatus.BLOCKED)]
    assert [rule for rule, _ in found(tasks)] == [RULE_BLOCKED, RULE_UNASSIGNED]