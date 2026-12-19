# Contributing to DataFlow

Thanks for your interest in improving DataFlow!

## Getting started

1. Fork the repository and clone your fork.
2. Create a virtual environment and install dependencies:
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. Run the app: `python app.py`, then open <http://localhost:5000> (demo login: `demo@dataflow.dev` / `dataflow123`).
4. Run the tests: `pytest`.

## Making changes

- Create a branch for your change: `git checkout -b my-feature`.
- Keep the first version's spirit: small, readable, dependency-light code. The front-end is intentionally vanilla HTML/CSS/JS.
- Add or update tests in `tests/` for API or behaviour changes.
- Make sure `pytest` passes before opening a pull request.
- Update the README if you add or change user-facing features.

## Good first issues

- **Cinematic GPS 3D view**: see `TODO(gps-3d)` in `dataflow/templates/index.html`.
- **Interactive HTML export**: see `TODO(export)` in `dataflow/api.py`.
- Keyboard shortcuts, undo/redo, multi-select, auto-layout.

## Reporting bugs

Open an issue with steps to reproduce, expected vs. actual behaviour, and your environment (OS, Python version, SQLite or PostgreSQL).

## Code of conduct

Be respectful and constructive. Harassment or discriminatory behaviour is not tolerated.
