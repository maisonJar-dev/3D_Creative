# Git workflow

- `main` is stable. Work never lands on it directly.
- Each body of work is an **epic branch** off `main`: `epic/<name>`.
- Each piece of an epic is a **feature branch** off the epic: `feature/<name>`.
- Features are **squash merged** into their epic, one commit per feature.
- When an epic is done, **rebase it onto `main`**, then fast-forward `main` to it.
- Branch operations (create, switch, merge, rebase) still need the user's go-ahead each time.
