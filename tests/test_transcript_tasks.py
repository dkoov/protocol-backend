from fastapi.testclient import TestClient

from tests.test_meetings import create
from tests.test_processing import upload


def ready_meeting(client: TestClient, headers: dict, title: str = "Планёрка") -> dict:
    m = create(client, headers, title=title, duration=90)
    upload(client, headers, m["id"])
    return client.get(f"/v1/meetings/{m['id']}", headers=headers).json()


# ---------------------------------------------------------------- transcript


def test_transcript_not_ready(client: TestClient, auth_headers: dict) -> None:
    m = create(client, auth_headers)
    r = client.get(f"/v1/meetings/{m['id']}/transcript", headers=auth_headers)
    assert r.status_code == 409
    assert r.json()["code"] == "not_ready"


def test_transcript_pagination(client: TestClient, auth_headers: dict) -> None:
    m = ready_meeting(client, auth_headers)
    page1 = client.get(f"/v1/meetings/{m['id']}/transcript", headers=auth_headers, params={"limit": 4}).json()
    assert page1["meetingId"] == m["id"]
    assert len(page1["speakers"]) == 3
    assert [s["id"] for s in page1["items"]] == ["seg_0", "seg_1", "seg_2", "seg_3"]
    assert page1["items"][0]["startMs"] == 0
    assert page1["items"][0]["endMs"] > 0
    assert page1["nextCursor"]

    page2 = client.get(
        f"/v1/meetings/{m['id']}/transcript",
        headers=auth_headers,
        params={"limit": 4, "cursor": page1["nextCursor"]},
    ).json()
    assert [s["id"] for s in page2["items"]] == ["seg_4", "seg_5", "seg_6", "seg_7"]
    page3 = client.get(
        f"/v1/meetings/{m['id']}/transcript",
        headers=auth_headers,
        params={"limit": 4, "cursor": page2["nextCursor"]},
    ).json()
    assert [s["id"] for s in page3["items"]] == ["seg_8"]
    assert page3["nextCursor"] is None

    starts = [s["startMs"] for s in page1["items"] + page2["items"] + page3["items"]]
    assert starts == sorted(starts)
    assert all(s["speakerId"] in {"spk_0", "spk_1", "spk_2"} for s in page1["items"])


def test_rename_speaker(client: TestClient, auth_headers: dict) -> None:
    m = ready_meeting(client, auth_headers)
    r = client.patch(f"/v1/meetings/{m['id']}/speakers/spk_1", headers=auth_headers, json={"name": "Олег"})
    assert r.status_code == 200
    assert r.json() == {"id": "spk_1", "name": "Олег", "colorIndex": 1}
    full = client.get(f"/v1/meetings/{m['id']}", headers=auth_headers).json()
    assert {s["id"]: s["name"] for s in full["speakers"]}["spk_1"] == "Олег"

    r = client.patch(f"/v1/meetings/{m['id']}/speakers/spk_9", headers=auth_headers, json={"name": "X"})
    assert r.status_code == 404


# ---------------------------------------------------------------- tasks


def test_extracted_tasks_appear_in_lists(client: TestClient, auth_headers: dict) -> None:
    m = ready_meeting(client, auth_headers, title="Планёрка продаж")
    by_meeting = client.get(f"/v1/meetings/{m['id']}/tasks", headers=auth_headers).json()["items"]
    assert len(by_meeting) == 3
    assert all(t["meetingTitle"] == "Планёрка продаж" for t in by_meeting)
    assert all(t["source"] == "extracted" and t["isDone"] is False for t in by_meeting)

    page = client.get("/v1/tasks", headers=auth_headers).json()
    assert page["activeCount"] == 3
    assert page["doneCount"] == 0
    assert len(page["items"]) == 3


def test_task_done_toggle_and_filters(client: TestClient, auth_headers: dict) -> None:
    m = ready_meeting(client, auth_headers)
    task = client.get(f"/v1/meetings/{m['id']}/tasks", headers=auth_headers).json()["items"][0]

    r = client.patch(f"/v1/tasks/{task['id']}", headers=auth_headers, json={"isDone": True})
    assert r.status_code == 200
    assert r.json()["isDone"] is True
    assert r.json()["doneAt"] is not None

    active = client.get("/v1/tasks", headers=auth_headers, params={"done": "false"}).json()
    done = client.get("/v1/tasks", headers=auth_headers, params={"done": "true"}).json()
    assert active["activeCount"] == 2 and done["doneCount"] == 1
    assert [t["id"] for t in done["items"]] == [task["id"]]
    assert task["id"] not in {t["id"] for t in active["items"]}

    r = client.patch(f"/v1/tasks/{task['id']}", headers=auth_headers, json={"isDone": False})
    assert r.json()["isDone"] is False and r.json()["doneAt"] is None


def test_manual_task_create_edit_delete(client: TestClient, auth_headers: dict) -> None:
    m = create(client, auth_headers)
    r = client.post(
        f"/v1/meetings/{m['id']}/tasks",
        headers=auth_headers,
        json={"title": "Позвонить Ивану", "dueDate": "2026-11-20"},
    )
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["source"] == "manual"
    assert t["assignee"] is None
    assert t["dueDate"] == "2026-11-20"

    r = client.patch(f"/v1/tasks/{t['id']}", headers=auth_headers, json={"assignee": "Олег", "dueDate": None})
    assert r.json()["assignee"] == "Олег"
    assert r.json()["dueDate"] is None

    assert client.delete(f"/v1/tasks/{t['id']}", headers=auth_headers).status_code == 204
    assert client.get("/v1/tasks", headers=auth_headers).json()["items"] == []


def test_tasks_are_private(client: TestClient, auth_headers: dict) -> None:
    from tests.conftest import register

    m = ready_meeting(client, auth_headers)
    task = client.get(f"/v1/meetings/{m['id']}/tasks", headers=auth_headers).json()["items"][0]
    other = register(client, email="oleg@example.ru", name="Олег")
    other_headers = {"Authorization": f"Bearer {other['tokens']['accessToken']}"}
    assert client.get("/v1/tasks", headers=other_headers).json()["activeCount"] == 0
    assert (
        client.patch(f"/v1/tasks/{task['id']}", headers=other_headers, json={"isDone": True}).status_code
        == 404
    )
