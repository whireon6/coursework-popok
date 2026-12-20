import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import click
from flask import (
    Flask, abort, current_app, flash, g, redirect, render_template, request, session, url_for,
)


PROJECT_STATUS = {
    "planned": "Планируется", "active": "Активен",
    "finished": "Завершён", "archived": "Архив",
}
TASK_STATUS = {
    "todo": "К выполнению", "doing": "В работе",
    "done": "Готово", "cancelled": "Отменена",
}
PRIORITY = {"low": "Низкий", "normal": "Средний", "high": "Высокий"}
MOSCOW = ZoneInfo("Europe/Moscow")
ROOT = Path(__file__).resolve().parent

TASK_LIST = """
    SELECT t.*, p.title AS project_title, m.name AS member_name
    FROM tasks AS t
    JOIN projects AS p ON p.id = t.project_id
    LEFT JOIN members AS m ON m.id = t.member_id
"""
PROJECT_LIST = """
    SELECT p.*, COUNT(t.id) AS total,
        COUNT(CASE WHEN t.status = 'done' THEN 1 END) AS done,
        COUNT(CASE WHEN t.status <> 'cancelled' THEN 1 END) AS eligible,
        COUNT(CASE WHEN t.status IN ('todo', 'doing') THEN 1 END) AS active_tasks,
        COUNT(CASE WHEN t.status IN ('todo', 'doing') AND t.due_on < ? THEN 1 END) AS overdue
    FROM projects AS p LEFT JOIN tasks AS t ON t.project_id = p.id
    GROUP BY p.id ORDER BY p.id DESC
"""


def get_db():
    if "db" not in g:
        db = sqlite3.connect(current_app.config["DATABASE"])
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        g.db = db
    return g.db


@contextmanager
def write_transaction():
    db = get_db()
    with db:
        # Проверки связей и запись выполняются при одной блокировке писателя.
        db.execute("BEGIN IMMEDIATE")
        yield db


def today():
    return datetime.now(MOSCOW).date()


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def find(sql, item_id):
    row = get_db().execute(sql, (item_id,)).fetchone()
    if row is None:
        abort(404)
    return row


def project_totals(day):
    return get_db().execute(PROJECT_LIST, (day,)).fetchall()


def parse_date(value):
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return value if parsed.isoformat() == value else None


def read_fields(names):
    return {name: request.form.get(name, "").strip() for name in names}


def validate_text(values, errors, name, maximum):
    if not values[name]:
        errors[name] = "Заполните это поле."
    elif len(values[name]) > maximum:
        errors[name] = f"Допустимо не более {maximum} символов."


def field_date(values, errors, name):
    result = parse_date(values[name])
    if result is None:
        errors[name] = "Укажите корректную дату."
    return result


def field_choice(values, errors, name, options):
    if values[name] not in options:
        errors[name] = "Выберите значение из списка."


def select_id(value, rows):
    return next((row for row in rows if str(row["id"]) == value), None)


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_mapping(
        DATABASE=os.environ.get("PLANERA_DATABASE") or str(Path(app.instance_path) / "planera.sqlite"),
        SECRET_KEY=os.environ.get("PLANERA_SECRET_KEY") or secrets.token_hex(32),
        SESSION_COOKIE_NAME="planera_session",
        SESSION_COOKIE_SAMESITE="Lax",
        TRUSTED_HOSTS=["127.0.0.1", "localhost"],
    )
    if test_config:
        app.config.update(test_config)
    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)

    @app.before_request
    def protect_forms():
        if request.method == "POST":
            expected = session.get("csrf_token")
            given = request.form.get("csrf_token", "")
            if not expected or not given.isascii() or not secrets.compare_digest(expected, given):
                abort(400, "Форма устарела. Обновите страницу и повторите действие.")

    @app.context_processor
    def ui_context():
        if "csrf_token" not in session:
            session["csrf_token"] = secrets.token_urlsafe(32)
        return dict(csrf_token=session["csrf_token"], project_status=PROJECT_STATUS,
                    task_status=TASK_STATUS, priorities=PRIORITY, today=today().isoformat())

    @app.template_filter("day")
    def show_day(value):
        return date.fromisoformat(value).strftime("%d.%m.%Y")

    @app.template_filter("moment")
    def show_moment(value):
        return datetime.fromisoformat(value).astimezone(MOSCOW).strftime("%d.%m.%Y, %H:%M:%S")

    @app.template_filter("percent")
    def show_percent(project):
        percent = 100 * project["done"] / project["eligible"] if project["eligible"] else 0
        return f"{percent:.2f}".replace(".", ",") + "%"

    @app.errorhandler(400)
    @app.errorhandler(404)
    def show_error(error):
        title = "Страница не найдена" if error.code == 404 else "Не удалось выполнить запрос"
        message = "Проверьте адрес или вернитесь к сводке." if error.code == 404 else error.description
        return render_template("error.html", title=title, message=message), error.code

    @app.teardown_appcontext
    def close_db(_error):
        db = g.pop("db", None)
        if db is not None:
            db.close()

    @app.route("/")
    def dashboard():
        day = today().isoformat()
        projects = project_totals(day)
        overdue = get_db().execute(
            TASK_LIST + " WHERE t.status IN ('todo', 'doing') AND t.due_on < ?"
            " ORDER BY t.due_on, t.id", (day,),
        ).fetchall()
        return render_template(
            "dashboard.html", projects=projects, overdue=overdue,
            active_count=sum(p["status"] == "active" for p in projects),
            task_count=sum(p["total"] for p in projects),
            done_count=sum(p["done"] for p in projects),
        )

    @app.route("/projects")
    def projects():
        return render_template("projects.html", projects=project_totals(today().isoformat()))

    @app.route("/projects/new", methods=["GET", "POST"])
    @app.route("/projects/<int:item_id>/edit", methods=["GET", "POST"])
    def project_form(item_id=None):
        names = ("title", "description", "starts_on", "ends_on", "status")
        values = dict.fromkeys(names, "") | {"status": "planned", "starts_on": today().isoformat()}
        errors = {}
        project = None
        if request.method == "GET" and item_id is not None:
            project = find("SELECT * FROM projects WHERE id = ?", item_id)
            values = dict(project)
        if request.method == "POST":
            values = read_fields(names)
            validate_text(values, errors, "title", 120)
            validate_text(values, errors, "description", 3000)
            start = field_date(values, errors, "starts_on")
            end = field_date(values, errors, "ends_on")
            field_choice(values, errors, "status", PROJECT_STATUS)
            if start and end and end < start:
                errors["ends_on"] = "Срок не может быть раньше даты начала."
            with write_transaction() as db:
                if item_id is not None:
                    project = find("SELECT * FROM projects WHERE id = ?", item_id)
                    if project["status"] != "finished" and start and end and end >= start:
                        bounds = db.execute(
                            "SELECT MIN(due_on) AS first, MAX(due_on) AS last FROM tasks WHERE project_id = ?",
                            (item_id,),
                        ).fetchone()
                        if bounds["first"] and start > bounds["first"]:
                            errors["starts_on"] = "Дата начала исключает срок уже созданной задачи."
                        if bounds["last"] and end < bounds["last"]:
                            errors["ends_on"] = "Новый срок исключает срок уже созданной задачи."
                    if values["status"] == "finished" and db.execute(
                        "SELECT 1 FROM tasks WHERE project_id = ? AND status IN ('todo', 'doing') LIMIT 1",
                        (item_id,),
                    ).fetchone():
                        errors["status"] = "Сначала выполните или отмените все активные задачи проекта."
                if not errors and (project is None or project["status"] != "finished"):
                    params = tuple(values[name] for name in names)
                    if item_id is None:
                        db.execute("INSERT INTO projects(title, description, starts_on, ends_on, status)"
                                   " VALUES (?, ?, ?, ?, ?)", params)
                    else:
                        db.execute("UPDATE projects SET title=?, description=?, starts_on=?, ends_on=?, status=?"
                                   " WHERE id=?", (*params, item_id))
            if project and project["status"] == "finished":
                return render_template("project_locked.html", project=project), 409
            if not errors:
                flash("Проект сохранён.", "success")
                return redirect(url_for("projects"))
        if project and project["status"] == "finished":
            return render_template("project_locked.html", project=project)
        return render_template("project_form.html", item_id=item_id, values=values, errors=errors), 422 if errors else 200

    @app.post("/projects/<int:item_id>/reopen")
    def reopen_project(item_id):
        with write_transaction() as db:
            project = find("SELECT * FROM projects WHERE id = ?", item_id)
            if project["status"] == "finished":
                db.execute("UPDATE projects SET status = 'active' WHERE id = ?", (item_id,))
                flash("Проект переоткрыт и доступен для редактирования.", "success")
        return redirect(url_for("project_form", item_id=item_id))

    @app.route("/tasks")
    def tasks():
        db = get_db()
        projects = db.execute("SELECT id, title FROM projects ORDER BY title").fetchall()
        members = db.execute("SELECT * FROM members ORDER BY name").fetchall()
        names = ("project_id", "member_id", "priority", "due_from", "due_to")
        values = {name: request.args.get(name, "").strip() for name in names}
        errors, conditions, params = {}, [], []
        for name, options in (("project_id", projects), ("member_id", members)):
            if not values[name]:
                continue
            if name == "member_id" and values[name] == "none":
                conditions.append("t.member_id IS NULL")
            elif row := select_id(values[name], options):
                conditions.append(f"t.{name} = ?")
                params.append(row["id"])
            else:
                errors[name] = "Выберите значение из списка."
        if values["priority"]:
            field_choice(values, errors, "priority", PRIORITY)
            conditions.append("t.priority = ?")
            params.append(values["priority"])
        for name, operator in (("due_from", ">="), ("due_to", "<=")):
            if values[name] and field_date(values, errors, name):
                conditions.append(f"t.due_on {operator} ?")
                params.append(values[name])
        if values["due_from"] and values["due_to"] and not errors and values["due_from"] > values["due_to"]:
            errors["due_to"] = "Конечная дата не может быть раньше начальной."
        clause = " WHERE " + " AND ".join(conditions) if conditions else ""
        rows = [] if errors else db.execute(
            TASK_LIST + clause + " ORDER BY t.due_on, t.id", params
        ).fetchall()
        return render_template("tasks.html", rows=rows, projects=projects, members=members,
                               values=values, errors=errors), 422 if errors else 200

    @app.route("/tasks/new", methods=["GET", "POST"])
    @app.route("/tasks/<int:item_id>/edit", methods=["GET", "POST"])
    def task_form(item_id=None):
        names = ("project_id", "title", "description", "member_id", "due_on", "priority", "status")
        values = dict.fromkeys(names, "") | {
            "project_id": request.args.get("project_id", ""), "priority": "normal", "status": "todo",
        }
        errors = {}
        db = get_db()
        task = None
        if request.method == "GET":
            if item_id is not None:
                task = find(TASK_LIST + " WHERE t.id = ?", item_id)
                project = find("SELECT * FROM projects WHERE id = ?", task["project_id"])
                if project["status"] == "finished":
                    flash("Перед редактированием задачи переоткройте проект.", "error")
                    return redirect(url_for("task_card", item_id=item_id))
                values = dict(task)
            projects = db.execute("SELECT * FROM projects WHERE status <> 'finished' ORDER BY title").fetchall()
            members = db.execute("SELECT * FROM members ORDER BY name").fetchall()
        else:
            values = read_fields(names)
            validate_text(values, errors, "title", 120)
            validate_text(values, errors, "description", 3000)
            due = field_date(values, errors, "due_on")
            field_choice(values, errors, "priority", PRIORITY)
            field_choice(values, errors, "status", TASK_STATUS)
            with write_transaction():
                if item_id is not None:
                    task = find(TASK_LIST + " WHERE t.id = ?", item_id)
                    origin = find("SELECT * FROM projects WHERE id = ?", task["project_id"])
                    if origin["status"] == "finished":
                        flash("Перед редактированием задачи переоткройте проект.", "error")
                        return redirect(url_for("task_card", item_id=item_id))
                projects = db.execute("SELECT * FROM projects WHERE status <> 'finished' ORDER BY title").fetchall()
                members = db.execute("SELECT * FROM members ORDER BY name").fetchall()
                project = select_id(values["project_id"], projects)
                member = select_id(values["member_id"], members)
                if project is None:
                    errors["project_id"] = "Выберите существующий незавершённый проект."
                elif due and not project["starts_on"] <= due <= project["ends_on"]:
                    errors["due_on"] = "Срок задачи должен входить в период проекта: " + (
                        f'{show_day(project["starts_on"])} – {show_day(project["ends_on"])}.'
                    )
                if values["member_id"] and (
                    member is None or (not member["active"] and (task is None or member["id"] != task["member_id"]))
                ):
                    errors["member_id"] = "Выберите активного участника или оставьте поле пустым."
                if not errors:
                    changed = task["status_changed_at"] if task and task["status"] == values["status"] else timestamp()
                    params = (project["id"], values["title"], values["description"],
                              member["id"] if member else None, due, values["priority"], values["status"], changed)
                    if task is None:
                        item_id = db.execute(
                            "INSERT INTO tasks(project_id, title, description, member_id, due_on, priority, status,"
                            " status_changed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", params,
                        ).lastrowid
                    else:
                        db.execute(
                            "UPDATE tasks SET project_id=?, title=?, description=?, member_id=?, due_on=?,"
                            " priority=?, status=?, status_changed_at=? WHERE id=?", (*params, item_id),
                        )
            if not errors:
                flash("Задача сохранена.", "success")
                return redirect(url_for("task_card", item_id=item_id))
        return render_template("task_form.html", item_id=item_id, task=task, values=values, errors=errors,
                               projects=projects, members=members), 422 if errors else 200

    def render_card(item_id, errors=None, values=None):
        task = find(TASK_LIST + " WHERE t.id = ?", item_id)
        project = find("SELECT * FROM projects WHERE id = ?", task["project_id"])
        comments = get_db().execute(
            "SELECT * FROM comments WHERE task_id = ? ORDER BY created_at DESC, id DESC", (item_id,),
        ).fetchall()
        return render_template("task_card.html", task=task, project=project, comments=comments,
                               errors=errors or {}, values=values or {}), 422 if errors else 200

    @app.get("/tasks/<int:item_id>")
    def task_card(item_id):
        return render_card(item_id)

    @app.post("/tasks/<int:item_id>/<any(status, comment):action>")
    def task_action(item_id, action):
        errors = {}
        name = "status" if action == "status" else "body"
        values = read_fields((name,))
        with write_transaction() as db:
            task = find(TASK_LIST + " WHERE t.id = ?", item_id)
            project = find("SELECT * FROM projects WHERE id = ?", task["project_id"])
            if project["status"] == "finished":
                flash("Сначала переоткройте завершённый проект.", "error")
                return redirect(url_for("task_card", item_id=item_id))
            if action == "status":
                field_choice(values, errors, name, TASK_STATUS)
                if not errors and values[name] != task["status"]:
                    db.execute("UPDATE tasks SET status=?, status_changed_at=? WHERE id=?",
                               (values[name], timestamp(), item_id))
            else:
                validate_text(values, errors, name, 1500)
                if not errors:
                    db.execute("INSERT INTO comments(task_id, created_at, body) VALUES (?, ?, ?)",
                               (item_id, timestamp(), values[name]))
        if errors:
            return render_card(item_id, errors, values)
        flash("Статус сохранён." if action == "status" else "Комментарий добавлен.", "success")
        return redirect(url_for("task_card", item_id=item_id))

    @app.route("/members", methods=["GET", "POST"])
    @app.route("/members/<int:item_id>/edit", methods=["GET", "POST"])
    def members(item_id=None):
        db = get_db()
        values, errors = {"name": "", "active": "1"}, {}
        if item_id is not None:
            member = find("SELECT * FROM members WHERE id = ?", item_id)
            values = {"name": member["name"], "active": str(member["active"])}
        if request.method == "POST":
            values = read_fields(("name", "active"))
            validate_text(values, errors, "name", 100)
            field_choice(values, errors, "active", ("0", "1"))
            if not errors:
                with write_transaction():
                    if item_id is None:
                        db.execute("INSERT INTO members(name, active) VALUES (?, ?)", (values["name"], values["active"]))
                    else:
                        db.execute("UPDATE members SET name=?, active=? WHERE id=?",
                                   (values["name"], values["active"], item_id))
                flash("Участник сохранён.", "success")
                return redirect(url_for("members"))
        rows = db.execute("SELECT * FROM members ORDER BY active DESC, name, id").fetchall()
        return render_template("members.html", item_id=item_id, members=rows,
                               values=values, errors=errors), 422 if errors else 200

    @app.cli.command("seed-demo")
    def seed_demo():
        """Добавить учебный набор один раз в текущую базу."""
        from demo import load_demo

        with write_transaction() as db:
            added = load_demo(db, today())
        click.echo("Учебный набор загружен." if added else "Учебный набор уже есть. База не изменена.")

    with app.app_context():
        get_db().executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5036, debug=False)
