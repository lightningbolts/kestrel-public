"""Check the task files in docs/tasks/, and list every task in build order (decision 0153).

Each new task is its own file, docs/tasks/K-<number>.md, so a pull request adds or edits only its
own task and never the shared docs/TASKS.md. The tasks already in docs/TASKS.md stay there. The
check fails when a task file is misnamed, has no status heading or "Done when" line, or repeats a
task that docs/TASKS.md or another file already has.

Usage: tasks.py            check
       tasks.py --list     print every task, docs/TASKS.md first, then docs/tasks/ by number
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

LEGACY = Path("docs/TASKS.md")
TASKS = Path("docs/tasks")
ID = r"K-(\d+)([a-z]?)"
LEGACY_HEADING = re.compile(rf"^### \[( |x)\] ({ID}) (.+)$", re.M)
FILE_NAME = re.compile(rf"^{ID}\.md$")
FILE_HEADING = re.compile(rf"^# \[( |x)\] ({ID}) (\S.*)$")
DONE_WHEN = re.compile(r"^- \*\*Done when:\*\* \S", re.M)


@dataclass(frozen=True)
class Task:
    id: str
    title: str
    done: bool
    where: str


def legacy_tasks(text: str) -> list[Task]:
    return [
        Task(m.group(2), m.group(5), m.group(1) == "x", str(LEGACY))
        for m in LEGACY_HEADING.finditer(text)
    ]


def task_file(name: str, text: str) -> tuple[Task | None, list[str]]:
    """The task a file in docs/tasks/ holds, and what is wrong with it."""
    where = f"{TASKS}/{name}"
    if not FILE_NAME.match(name):
        return None, [f"{where}: name it K-<number>.md, for example K-158.md"]
    first = text.split("\n", 1)[0]
    m = FILE_HEADING.match(first)
    if m is None:
        return None, [f"{where}: the first line must be `# [ ] K-<number> <title>` (or `[x]`)"]
    task = Task(m.group(2), m.group(5), m.group(1) == "x", where)
    errors = []
    if f"{task.id}.md" != name:
        errors.append(f"{where}: the heading says {task.id}, the file name says {name}")
    if not DONE_WHEN.search(text):
        errors.append(f"{where}: needs a `- **Done when:** ...` line")
    return task, errors


def sort_key(task: Task) -> tuple[int, str]:
    """The task number as a number, so K-01, K-1, and K-0001 are one task."""
    m = re.fullmatch(ID, task.id)
    assert m is not None
    return int(m.group(1)), m.group(2)


def load(legacy_text: str, files: dict[str, str]) -> tuple[list[Task], list[str]]:
    """Every task in build order, and every problem found."""
    tasks = legacy_tasks(legacy_text)
    seen = {sort_key(t): t for t in tasks}
    errors: list[str] = []
    new: list[Task] = []
    for name, text in sorted(files.items()):
        task, errs = task_file(name, text)
        errors += errs
        if task is None:
            continue
        if (other := seen.get(sort_key(task))) is not None:
            errors.append(f"{task.where}: {task.id} is already in {other.where} as {other.id}")
            continue
        seen[sort_key(task)] = task
        new.append(task)
    return tasks + sorted(new, key=sort_key), errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args()
    files = {
        p.name: p.read_text(encoding="utf-8")
        for p in sorted(TASKS.iterdir())
        if p.name != "README.md" and not p.name.startswith(".") and not p.is_dir()
    }
    tasks, errors = load(LEGACY.read_text(encoding="utf-8"), files)
    for e in errors:
        print(e, file=sys.stderr)
    if errors:
        return 1
    if args.list:
        for t in tasks:
            print(f"[{'x' if t.done else ' '}] {t.id} {t.title}  ({t.where})")
    else:
        print(f"{len(tasks)} tasks, {len(files)} of them in {TASKS}/, none repeated.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
