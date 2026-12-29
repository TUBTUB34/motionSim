# ArmChair (motionSim, formerly UR Motion Studio)

Read-only Tkinter + matplotlib + numpy desktop app for Universal Robots: live RTDE viewer, live monitor/recorder, flight reports, logs, Program check and Robot Status PDFs, backups. It never sends motion or scripts to a robot.

`armchair/` is the application (version 3). `motionstudio/` and the tests directly in `tests/` are version 2: reference for the parity tests only, do not extend them.

## Run / test (verified 2026-12-29)
- App: `.venv/bin/python main.py`. Packaging check: `--smoke-test` (opens windows: hidden desktop only).
- Tests (WSL, no windows opened): `.venv/bin/python -m unittest discover -s tests/rebuild -t .`, or modules side by side with `xargs -P 6` (about 40 s).
- **Never open app windows on the user's visible desktop.** WSL has no Xvfb. UI tests: `ARMCHAIR_WINDOWS_PYTHON=<python.exe> .venv/bin/python scripts/ui_tests.py [--stage NAME] [--jobs N] [module …]` stages a copy to `%TEMP%\armchair-rebuild` and runs each module on its own hidden desktop with isolated user folders. New UI tests use `@needs_window` and `open_shell()` from `tests/rebuild/fakes.py`.
- Windows EXE: `build_windows.bat` (PyInstaller, `MotionStudio.spec`) builds `dist\ArmChair-v<version>.exe`. The smoke test fails without AsyncSSH in the build venv.
- Version: `armchair/__init__.py` `__version__`; release = bump it, add a `CHANGELOG.md` entry, tag `v<version>`. Data folders keep the old names (`URMotionStudio` preferences, `Documents\UR Motion Studio` working folder) so saved settings stay found.

## Rules
- `docs/spec/*.feature` says what the app must do; `docs/architecture.md` how. New behaviour = scenario with an ID, then a test marked `@proves('ID')`; `test_specification` fails without one, `test_architecture` on a wrong import.
- Layers: `desktop → application → domain`, `adapters → application, domain`; only `bootstrap.py` sees all. File and PDF functions reach pages through `services.adapters` (map in `bootstrap.py`, imported on first use).
- Long work is a function `work(job)` started with `Page.start`; no threads, queues or poll loops elsewhere. Robot files only through `services.robot_files` (`ports.Remote`, verified SSH); test with `FakeRemote`.
- Tests must never write to real user files: use `temporary_services()` / `open_shell()`.
- Saves go to the active project: `workspace.prepare(folder)` right before saving, never when a page opens. Every save uses `atomic_file`.
- Fonts: `theme.font(size, weight, mono)` follow Settings → Text size; never pass `('TkDefaultFont', N)` tuples.
- Credentials stay in memory only. Approved SSH host keys are saved to `~/.ssh/known_hosts` after a successful connect. A changed key always asks again.
- Recordings hold real streamed channels only. Derived values (e.g. TCP acceleration) stay in the view.
- Live charts refresh through `LiveCharts.paint` (cached per-panel strips); a full `canvas.draw()` only on layout/size/window change. A pixel test guards it; measure UI changes, not by feel.
- Mounting adjustments are per robot (`mountings.LIVE` / `recording_key(report)`); a recording never takes the connected robot's angles.

## Code lookup order
1. ECC memory: `ecc memory search "motionsim <topic>" --scope user` (tag `project-motionsim`).
2. Code graph: codebase-memory-mcp project `motionSim` (`search_graph`, `get_code_snippet`, `get_file_outline`).
3. The package map in `docs/architecture.md`, then targeted reads or grep.
