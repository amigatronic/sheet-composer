# Contributing

Thanks for your interest in Sheet Composer. Bug reports, ideas and pull requests are welcome.

## Development setup

```bat
git clone https://github.com/amigatronic/sheet-composer.git
cd sheet-composer
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest
python sheet_composer.py
```

## Guidelines

- Keep code, comments, log and UI messages, and documentation **in English**.
- Prefer free and open-source packages; avoid adding new dependencies unless really needed.
- The project targets Windows 10/11. Do not add platform-specific code for other systems.
- Add or update tests in `tests/` for every behavior change; run `python -m pytest` before opening a pull request.
- Keep pull requests focused and describe what changed and why.
- By contributing you agree that your contribution is licensed under the project license (GNU AGPL-3.0).

## Releasing (maintainers)

1. Update `__version__` in `sheet_composer.py` and add an entry to `CHANGELOG.md`.
2. Commit, then create and push a tag: `git tag v1.0.1` and `git push origin v1.0.1`.
3. The *Release* workflow builds `sheet_composer.exe`, runs the tests and attaches the EXE and its SHA-256 checksum to a GitHub release.
