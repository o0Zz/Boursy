# Boursy

## Git workflow

- After every change, commit and push straight to `main`. No feature branch and no pull request: the owner works alone on this repository and asked for this.
- Before committing, make sure the checks pass: `uv run pytest -q`, `uv run ruff check .` and `uv run ruff format --check .` in `backend/`, and `npm run build` in `frontend/`. If a check fails, fix it before committing; do not push a broken `main`.
- Commit messages follow Conventional Commits (`feat:`, `fix:`, `chore:`...).
