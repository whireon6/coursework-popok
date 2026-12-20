from datetime import datetime, time, timedelta, timezone

from app import MOSCOW


PROJECTS = (
    ("Дизайн учебного портала", "Проектирование интерфейса для условного учебного портала.", "active", (
        ("Собрать требования к личному кабинету", "done", -14),
        ("Сделать карту экранов", "done", -9),
        ("Подготовить визуальные референсы", "done", -5),
        ("Проверить мобильные макеты", "doing", -2),
        ("Нарисовать альтернативный экран входа", "cancelled", 3),
    )),
    ("Аналитика учебного курса", "Сбор вымышленных показателей и подготовка учебного отчёта.", "active", (
        ("Определить показатели вовлечённости", "done", -13),
        ("Составить перечень учебных данных", "done", -12),
        ("Проверить полноту исходных таблиц", "done", -9),
        ("Обновить словарь показателей", "doing", -6),
        ("Сверить пропуски в данных", "todo", -1),
        ("Собрать таблицу по неделям", "doing", 2),
        ("Проверить формулы сводного отчёта", "todo", 5),
        ("Описать основные выводы", "todo", 8),
        ("Согласовать структуру презентации", "todo", 12),
        ("Добавить дополнительный разрез", "cancelled", 16),
    )),
    ("Подготовка учебного практикума", "Организация условного практического занятия для учебной группы.", "planned", (
        ("Определить формат занятия", "done", -11),
        ("Составить план практикума", "done", -8),
        ("Утвердить время консультации", "done", -4),
        ("Проверить список материалов", "doing", -3),
        ("Подобрать примеры упражнений", "todo", 1),
        ("Написать инструкцию для участников", "doing", 4),
        ("Подготовить вопросы для обсуждения", "todo", 7),
        ("Собрать материалы в один комплект", "todo", 10),
        ("Проверить готовность практикума", "todo", 14),
        ("Запланировать дополнительный блок", "cancelled", 17),
    )),
)

COMMENTS = (
    "Первый вариант готов к проверке.",
    "Критерии сверены с учебным планом.",
    "Отмечены пункты для обсуждения на занятии.",
    "Следующий шаг — сверить результат с заданием.",
    "Рабочая заметка сохранена для демонстрации.",
)


def load_demo(db, day):
    marker = db.execute("INSERT OR IGNORE INTO data_loads(name) VALUES (?)", ("demo-36",))
    if marker.rowcount == 0:
        return False
    member_ids = []
    for index, name in enumerate(("Алина Северина", "Денис Климов", "Мария Соколова",
                                  "Илья Ладин", "Вера Орлова")):
        row = db.execute("INSERT INTO members(name, active) VALUES (?, ?)",
                         (f"{name} · учебный", int(index < 4)))
        member_ids.append(row.lastrowid)

    def day_at(offset):
        return (day + timedelta(days=offset)).isoformat()

    def event_at(offset):
        value = datetime.combine(day + timedelta(days=offset), time(12), MOSCOW)
        return value.astimezone(timezone.utc).isoformat()

    for project_index, (title, description, status, tasks) in enumerate(PROJECTS):
        project = db.execute(
            "INSERT INTO projects(title, description, starts_on, ends_on, status) VALUES (?, ?, ?, ?, ?)",
            (f"{title} · учебный", description, day_at(-24 + project_index), day_at(21 + 4 * project_index), status),
        ).lastrowid
        for index, (task_title, task_status, offset) in enumerate(tasks):
            member = member_ids[(project_index + index) % 4] if index % 5 != 4 else None
            task = db.execute(
                "INSERT INTO tasks(project_id, title, description, member_id, due_on, priority, status,"
                " status_changed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (project, f"{task_title} · учебная", f"Учебная задача проекта «{title}». Результат: {task_title.lower()}.",
                 member, day_at(offset), ("normal", "low", "normal", "high", "high")[index % 5],
                 task_status, event_at(-index - 1)),
            ).lastrowid
            if index < len(COMMENTS):
                db.execute("INSERT INTO comments(task_id, created_at, body) VALUES (?, ?, ?)",
                           (task, event_at(-index - 1), f"Учебный комментарий. {COMMENTS[index]}"))
    return True
