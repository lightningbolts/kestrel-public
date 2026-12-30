# Task files

Every new task is its own file here, `docs/tasks/K-<number>.md`, so a pull request adds or edits only its own task and two pull requests never edit one shared file (decision 0153). The tasks already in [`docs/TASKS.md`](../TASKS.md) stay there; mark one of those done in place.

## Format

```
# [ ] K-158 Short title
- **Spec:** section numbers
- **Depends on:** tasks, or nothing
- **Build:** what to build
- **Done when:** the check that proves it is done
- **Status (YYYY-MM-DD):** optional
```

- The file name and the heading carry the same task number. Take the next number no open pull request has reserved.
- Mark the task done by changing `[ ]` to `[x]` in its own file, in the same pull request.
- Build order: the tasks in `docs/TASKS.md` in the order written, then these files by number, unless "Depends on" says otherwise. `make tasks` prints the whole list.
- `make check` fails on a misnamed file, a file without a status heading or a "Done when" line, or a task number that `docs/TASKS.md` or another file already has.
