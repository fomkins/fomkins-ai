"""Built-in, deterministic recipes. The desktop never executes generated projects."""
TASKS = {
'main.py': '''from app.interface import run

if __name__ == "__main__":
    run()
''',
'app/__init__.py': '',
'app/storage.py': '''import json
from pathlib import Path
from tempfile import NamedTemporaryFile

DATA = Path(__file__).resolve().parent.parent / "tasks.json"


def load(path=DATA):
    if not path.exists():
        return []
    items = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(items, list) or not all(
        isinstance(x, dict) and isinstance(x.get("title"), str)
        and isinstance(x.get("done"), bool) for x in items
    ):
        raise ValueError("Некорректный формат tasks.json")
    return items


def save(items, path=DATA):
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as out:
        json.dump(items, out, ensure_ascii=False, indent=2)
    Path(out.name).replace(path)
''',
'app/tasks.py': '''def add(items, title):
    title = title.strip()
    if not title:
        raise ValueError("Укажи название задачи")
    return [*items, {"title": title, "done": False}]


def toggle(items, index):
    return [dict(x, done=not x["done"]) if i == index else x
            for i, x in enumerate(items)]


def remove(items, index):
    return [x for i, x in enumerate(items) if i != index]
''',
'app/interface.py': '''import tkinter as tk
from tkinter import ttk, messagebox
from . import tasks, storage


def run():
    window = tk.Tk()
    window.title("Task Manager")
    window.geometry("530x420")
    window.minsize(420, 300)
    body = ttk.Frame(window, padding=22)
    body.pack(fill="both", expand=True)
    heading = ttk.Label(body, font=("Helvetica", 20, "bold"))
    heading.pack(anchor="w", pady=(0, 14))
    top = ttk.Frame(body)
    top.pack(fill="x")
    field = ttk.Entry(top)
    field.pack(side="left", fill="x", expand=True)
    listing = tk.Listbox(body, font=("Helvetica", 15), activestyle="none", exportselection=False)
    listing.pack(fill="both", expand=True, pady=14)
    try:
        items = storage.load()
    except (ValueError, OSError) as exc:
        messagebox.showerror("Не удалось прочитать задачи", str(exc))
        window.destroy()
        return

    def render():
        listing.delete(0, "end")
        for item in items:
            listing.insert("end", ("✓  " if item["done"] else "○  ") + item["title"])
        remaining = sum(not x["done"] for x in items)
        heading.config(text=f"Мои задачи  ·  осталось {remaining}")

    def change(action):
        nonlocal items
        try:
            if action is tasks.add:
                updated = action(items, field.get())
            elif listing.curselection():
                updated = action(items, listing.curselection()[0])
            else:
                return
            storage.save(updated)
            items = updated
            if action is tasks.add:
                field.delete(0, "end")
            render()
        except (ValueError, OSError) as exc:
            messagebox.showerror("Изменения не сохранены", str(exc))

    ttk.Button(top, text="Добавить", command=lambda: change(tasks.add)).pack(side="right")
    field.bind("<Return>", lambda event: change(tasks.add))
    listing.bind("<Double-1>", lambda event: change(tasks.toggle))
    ttk.Button(body, text="Готово / вернуть", command=lambda: change(tasks.toggle)).pack(side="left")
    ttk.Button(body, text="Удалить задачу", command=lambda: change(tasks.remove)).pack(side="right")
    field.focus_set()
    render()
    window.mainloop()
''',
'README.md': '''# Task Manager

Готовый шаблон Fomkins AI. Нужен Python 3 с Tkinter.
Проверьте код и выполните `python3 main.py` из этой папки.
Enter добавляет задачу, двойной щелчок меняет её статус.
После первого изменения рядом с main.py появится tasks.json.
''',
}
