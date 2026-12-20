import re
import sqlite3
from datetime import date, datetime

import pytest

import app as module
from app import create_app


@pytest.fixture
def application(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "today", lambda: date(2026, 12, 20))
    return create_app({"TESTING": True, "DATABASE": tmp_path / "test.sqlite"})


@pytest.fixture
def client(application):
    return application.test_client()


def post(client, route, **fields):
    page = client.get("/").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page)
    if token is None:
        page = client.get("/projects/new").get_data(as_text=True)
        token = re.search(r'name="csrf_token" value="([^"]+)"', page)
    return client.post(route, data={"csrf_token": token[1], **fields})


def project(client, route="/projects/new", **fields):
    values = {"title": "Учебный проект", "description": "Описание", "starts_on": "2026-12-10",
              "ends_on": "2026-12-30", "status": "active"}
    return post(client, route, **(values | fields))


def task(client, route="/tasks/new", **fields):
    values = {"title": "Учебная задача", "description": "Описание задачи", "project_id": "1",
              "member_id": "", "due_on": "2026-12-22", "priority": "high", "status": "todo"}
    return post(client, route, **(values | fields))


def rows(application, sql):
    with sqlite3.connect(application.config["DATABASE"]) as db:
        return db.execute(sql).fetchall()


def text(response):
    return response.get_data(as_text=True)


def test_progress_and_cancelled_task(client):
    assert project(client).status_code == 302
    assert "Нет задач" in text(client.get("/projects"))
    assert "0,00%" in text(client.get("/"))
    for status in ("done", "done", "doing", "done"):
        assert task(client, status=status).status_code == 302
    assert "75,00%" in text(client.get("/"))
    assert task(client, status="cancelled").status_code == 302
    assert "75,00%" in text(client.get("/"))
    assert "3 из 4" in text(client.get("/projects"))


def test_all_cancelled_and_finish(client):
    project(client)
    task(client, status="cancelled", due_on="2026-12-10")
    assert "0,00%" in text(client.get("/projects"))
    assert "Все задачи отменены" in text(client.get("/projects"))
    assert project(client, "/projects/1/edit", status="finished").status_code == 302


def test_completion_requires_no_active_tasks_and_reopen(client, application):
    project(client)
    task(client, status="doing")
    response = project(client, "/projects/1/edit", title="Не должно сохраниться", status="finished")
    assert response.status_code == 422
    assert "Сначала выполните или отмените" in text(response)
    assert rows(application, "SELECT title, status FROM projects") == [("Учебный проект", "active")]
    assert post(client, "/tasks/1/status", status="done").status_code == 302
    assert project(client, "/projects/1/edit", status="finished").status_code == 302
    assert project(client, "/projects/1/edit", title="Попытка правки").status_code == 409
    assert task(client).status_code == 422
    post(client, "/tasks/1/status", status="doing")
    post(client, "/tasks/1/comment", body="Закрытая правка")
    assert rows(application, "SELECT status FROM tasks") == [("done",)]
    assert rows(application, "SELECT body FROM comments") == []
    assert post(client, "/projects/1/reopen").status_code == 302
    assert project(client, "/projects/1/edit", title="Новый заголовок").status_code == 302
    assert post(client, "/tasks/1/status", status="doing").status_code == 302


def test_project_date_conflicts_and_inclusive_boundaries(client, application):
    project(client)
    assert task(client, due_on="2026-12-10").status_code == 302
    assert task(client, due_on="2026-12-30").status_code == 302
    for value in ("2026-12-09", "2026-12-31", "2026-02-31", "20261220"):
        assert task(client, "/tasks/1/edit", due_on=value).status_code == 422
    response = project(client, "/projects/1/edit", starts_on="2026-12-11", ends_on="2026-12-29")
    assert response.status_code == 422
    assert "Дата начала исключает" in text(response) and "Новый срок исключает" in text(response)
    assert rows(application, "SELECT starts_on, ends_on FROM projects") == [("2026-12-10", "2026-12-30")]
    assert rows(application, "SELECT due_on FROM tasks") == [("2026-12-10",), ("2026-12-30",)]


def test_overdue_uses_status_and_strict_date_comparison(client):
    project(client)
    for title, due, status in (
        ("Пропущенный срок", "2026-12-19", "doing"), ("Срок сегодня", "2026-12-20", "todo"),
        ("Готовая вчера", "2026-12-19", "done"), ("Отменённая вчера", "2026-12-19", "cancelled"),
    ):
        task(client, title=title, due_on=due, status=status)
    overview = text(client.get("/"))
    assert "Пропущенный срок" in overview
    for title in ("Срок сегодня", "Готовая вчера", "Отменённая вчера"):
        assert title not in overview


def test_filters_combine_project_member_priority_and_inclusive_dates(client):
    project(client)
    project(client, title="Другой проект")
    post(client, "/members", name="Исполнитель", active="1")
    task(client, title="Точное совпадение", member_id="1")
    task(client, title="Другой приоритет", member_id="1", priority="normal")
    task(client, title="Другой проект задачи", project_id="2", member_id="1")
    task(client, title="Другая дата", due_on="2026-12-23", member_id="1")
    task(client, title="Свободная задача")
    response = text(client.get("/tasks?project_id=1&member_id=1&priority=high&due_from=2026-12-22&due_to=2026-12-22"))
    assert "Точное совпадение" in response
    for title in ("Другой приоритет", "Другой проект задачи", "Другая дата", "Свободная задача"):
        assert title not in response
    assert "Свободная задача" in text(client.get("/tasks?member_id=none"))
    assert client.get("/tasks?due_from=2026-12-29&due_to=2026-12-20").status_code == 422


def test_member_activity_and_existing_assignment(client, application):
    project(client)
    post(client, "/members", name="Исполнитель", active="1")
    assert task(client, member_id="1").status_code == 302
    post(client, "/members/1/edit", name="Исполнитель", active="0")
    assert task(client, member_id="1").status_code == 422
    assert task(client, "/tasks/1/edit", member_id="1", title="Сохранённое назначение").status_code == 302
    assert rows(application, "SELECT member_id FROM tasks") == [(1,)]


def test_status_change_timestamp_and_persistence(client, application):
    project(client)
    task(client)
    original = rows(application, "SELECT status_changed_at FROM tasks")[0][0]
    assert datetime.fromisoformat(original).utcoffset().total_seconds() == 0
    assert post(client, "/tasks/1/status", status="todo").status_code == 302
    assert rows(application, "SELECT status_changed_at FROM tasks")[0][0] == original
    post(client, "/tasks/1/status", status="cancelled")
    post(client, "/tasks/1/status", status="done")
    response = post(client, "/tasks/1/comment", body="<b>Учебная заметка</b>")
    assert response.status_code == 302
    restarted = create_app({"TESTING": True, "DATABASE": application.config["DATABASE"]}).test_client()
    assert "100,00%" in text(restarted.get("/"))
    card = text(restarted.get("/tasks/1"))
    assert "&lt;b&gt;Учебная заметка&lt;/b&gt;" in card
    assert "<b>Учебная заметка</b>" not in card
    assert rows(application, "SELECT status_changed_at FROM tasks")[0][0] > original


def test_invalid_posts_and_csrf(client, application):
    assert client.post("/projects/new", data={"title": "Запись без токена"}).status_code == 400
    assert not rows(application, "SELECT id FROM projects")
    assert project(client, description="   ").status_code == 422
    project(client)
    assert task(client, priority="invalid", project_id="999").status_code == 422
    task(client)
    assert post(client, "/tasks/1/status", status="invalid").status_code == 422
    assert post(client, "/tasks/1/comment", body=" ").status_code == 422
    assert rows(application, "SELECT status FROM tasks") == [("todo",)]
    assert rows(application, "SELECT body FROM comments") == []


def test_seed_is_idempotent_and_preserves_existing_data(application, client):
    project(client, title="Рабочие данные")
    runner = application.test_cli_runner()
    assert runner.invoke(args=["seed-demo"]).exit_code == 0
    first = rows(application, "SELECT id, title FROM projects ORDER BY id")
    assert runner.invoke(args=["seed-demo"]).exit_code == 0
    assert rows(application, "SELECT id, title FROM projects ORDER BY id") == first
    assert first[0] == (1, "Рабочие данные") and len(first) == 4
    for table, count in (("members", 5), ("tasks", 25), ("comments", 15)):
        assert rows(application, f"SELECT COUNT(*) FROM {table}") == [(count,)]
    assert "75,00%" in text(client.get("/"))
