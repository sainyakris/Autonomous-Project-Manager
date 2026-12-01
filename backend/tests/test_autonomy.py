import uuid

from app.api.routes import projects as project_routes
from app.schemas.autonomy import Proposal, ProposalBatch
from app.schemas.intake import Plan, PlanTask
from app.services import autonomy as autonomy_service
from app.services.llm import LLMError

BRIEF = {"name": "Fitness App", "description": "A mobile app for tracking workouts and progress."}


async def auth_for(client, email="sai@example.com"):
    await client.post("/api/v1/auth/register", json={"email": email, "name": "Sai", "password": "password123"})
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": "password123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def canned_plan() -> Plan:
    def t(key, title, deps):
        return PlanTask(key=key, title=title, description="d", priority="high",
                        estimated_hours=4, depends_on=deps)

    return Plan(summary="s", risk_level="medium",
                tasks=[t("t1", "Design schema", []), t("t2", "Write API", ["t1"]), t("t3", "Build UI", ["t2"])])


async def make_project(client, monkeypatch, email="sai@example.com"):
    async def fake_plan(name, description, answers):
        return canned_plan()

    monkeypatch.setattr(project_routes, "generate_plan", fake_plan)
    headers = await auth_for(client, email)
    owner_id = (await client.get("/api/v1/auth/me", headers=headers)).json()["id"]
    project = (await client.post("/api/v1/projects", json=BRIEF, headers=headers)).json()
    return headers, owner_id, project["id"]


def proposer(assignee_id, confidence):
    async def fake(findings, tasks_by_id, team, open_counts):
        return ProposalBatch(proposals=[
            Proposal(finding_index=i, action="assign", assignee_id=assignee_id,
                     confidence=confidence, reasoning="because")
            for i in range(len(findings))
        ])
    return fake


async def run(client, headers, project_id):
    return await client.post(f"/api/v1/projects/{project_id}/autonomy/run", headers=headers)


async def tasks_of(client, headers, project_id):
    return (await client.get(f"/api/v1/projects/{project_id}", headers=headers)).json()["tasks"]


async def test_confident_assignments_execute_and_rerun_adds_nothing(client, monkeypatch):
    headers, owner_id, pid = await make_project(client, monkeypatch)
    monkeypatch.setattr(autonomy_service, "propose_fixes", proposer(owner_id, 0.95))

    body = (await run(client, headers, pid)).json()
    assert (body["findings"], body["executed"], body["escalated"]) == (3, 3, 0)
    assert all(t["assignee_id"] == owner_id for t in await tasks_of(client, headers, pid))

    assert (await run(client, headers, pid)).json()["findings"] == 0  # nothing left to do
    decisions = (await client.get(f"/api/v1/projects/{pid}/decisions", headers=headers)).json()
    assert len(decisions) == 3  # every action is logged, none duplicated


async def test_low_confidence_escalates_without_duplicating(client, monkeypatch):
    headers, owner_id, pid = await make_project(client, monkeypatch)
    monkeypatch.setattr(autonomy_service, "propose_fixes", proposer(owner_id, 0.5))

    body = (await run(client, headers, pid)).json()
    assert (body["executed"], body["escalated"]) == (0, 3)
    assert all(t["assignee_id"] is None for t in await tasks_of(client, headers, pid))

    assert (await run(client, headers, pid)).json()["findings"] == 0  # already waiting on a human
    decisions = (await client.get(f"/api/v1/projects/{pid}/decisions", headers=headers)).json()
    assert len(decisions) == 3


async def test_invalid_assignee_is_never_applied(client, monkeypatch):
    headers, _, pid = await make_project(client, monkeypatch)
    monkeypatch.setattr(autonomy_service, "propose_fixes", proposer(str(uuid.uuid4()), 0.99))

    body = (await run(client, headers, pid)).json()
    assert (body["executed"], body["escalated"]) == (0, 3)
    assert all(d["action"] == "escalate" and d["confidence"] == 0.0 for d in body["decisions"])
    assert all(t["assignee_id"] is None for t in await tasks_of(client, headers, pid))


async def test_approve_applies_and_reject_does_not(client, monkeypatch):
    headers, owner_id, pid = await make_project(client, monkeypatch)
    monkeypatch.setattr(autonomy_service, "propose_fixes", proposer(owner_id, 0.5))
    decisions = (await run(client, headers, pid)).json()["decisions"]
    approve_id, reject_id = decisions[0]["id"], decisions[1]["id"]

    r = await client.post(f"/api/v1/projects/{pid}/decisions/{approve_id}/approve", headers=headers)
    assert r.status_code == 200 and r.json()["status"] == "approved"
    r = await client.post(f"/api/v1/projects/{pid}/decisions/{reject_id}/reject", headers=headers)
    assert r.json()["status"] == "rejected"

    assigned = [t for t in await tasks_of(client, headers, pid) if t["assignee_id"]]
    assert len(assigned) == 1  # only the approved one took effect

    again = await client.post(f"/api/v1/projects/{pid}/decisions/{approve_id}/approve", headers=headers)
    assert again.status_code == 409  # already resolved


async def test_llm_failure_changes_nothing(client, monkeypatch):
    headers, _, pid = await make_project(client, monkeypatch)

    async def boom(findings, tasks_by_id, team, open_counts):
        raise LLMError("down")

    monkeypatch.setattr(autonomy_service, "propose_fixes", boom)
    assert (await run(client, headers, pid)).status_code == 502
    assert (await client.get(f"/api/v1/projects/{pid}/decisions", headers=headers)).json() == []


async def test_other_users_cannot_run_the_engine(client, monkeypatch):
    headers, owner_id, pid = await make_project(client, monkeypatch)
    bob = await auth_for(client, "bob@example.com")
    assert (await run(client, bob, pid)).status_code == 404


async def test_team_members_and_task_assignment(client, monkeypatch):
    headers, owner_id, pid = await make_project(client, monkeypatch)
    bob = await auth_for(client, "bob@example.com")
    bob_id = (await client.get("/api/v1/auth/me", headers=bob)).json()["id"]
    task_id = (await tasks_of(client, headers, pid))[0]["id"]
    url = f"/api/v1/projects/{pid}/tasks/{task_id}"

    # Bob isn't on the team yet
    assert (await client.patch(url, json={"assignee_id": bob_id}, headers=headers)).status_code == 422

    r = await client.post(f"/api/v1/projects/{pid}/members", json={"email": "bob@example.com"}, headers=headers)
    assert r.status_code == 201 and len(r.json()) == 2
    assert (await client.post(f"/api/v1/projects/{pid}/members", json={"email": "bob@example.com"},
                              headers=headers)).status_code == 409

    r = await client.patch(url, json={"assignee_id": bob_id}, headers=headers)
    assert r.status_code == 200 and r.json()["assignee_id"] == bob_id