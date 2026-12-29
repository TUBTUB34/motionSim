# ArmChair architecture

Derived from the Gherkin specification in [docs/spec](spec/). Scenario IDs in brackets say which requirement forced
each decision. If a decision here no longer has a scenario behind it, remove it.

## What the specification demands

| Force | Scenarios | Consequence |
|---|---|---|
| One robot identity for every page | CON-06, CON-07, CON-09 | One owner of the connection. Pages ask it for credentials at action time. |
| Every long task is cancellable, off the UI thread, redacted, and cannot deliver late | NFR-02, NFR-06, NFR-08, CON-13 | One job runner. No page has its own thread, queue or poll loop. |
| "What is running?" must be answerable | WRK-03, WRK-07, WRK-11 | Busy state is derived from the job runner, never guessed from page attributes. |
| Every save is all or nothing | NFR-05 | One atomic-write helper. |
| Every SSH connection is verified, the fast path included | CON-11, CON-12, NFR-04 | One SSH adapter owns trust. Features cannot open their own connection. |
| Missing is not zero; reports claim only their evidence | NFR-10, STA-05, PRG-05 | Rules are pure functions over immutable data, tested without files or windows. |
| Pages keep their work; playback is shared by three views | WRK-06, FLT-10, VIEW-14 | Shared state lives in application objects, and widgets only observe it. |
| Version 2 data opens unchanged | NFR-14 | File formats and data folder names are fixed contracts. |

## Layers

```
desktop      Tk pages and widgets. Shows state, forwards intent.            may import: application, domain
   |
application  What a user can do: use cases, session state, jobs, ports.     may import: domain
   |
domain       What is true about robots, recordings, logs and programs.      may import: numpy, stdlib
   ^
adapters     RTDE, SSH, files, PDF. Implements what application asks for.   may import: application, domain
```

`bootstrap.py` is the only module that sees all four. It builds the adapters, hands them to the services and opens the window.

Rules, enforced by `tests/rebuild/test_architecture.py` [NFR-15]:

1. Imports follow the arrows above.
2. `tkinter` is imported only in `desktop`. `paramiko`, `asyncssh` and `socket` only in `adapters`.
   `matplotlib` only in `desktop` and `adapters/pdf`.
3. `threading.Thread` and executors are created only in `application/jobs.py` and `adapters`.
4. Features (`flights`, `logs`, `programs`, `status`, `backups`, `checklist`, `live`) do not import each other's desktop
   modules. The shell wires pages together through `Services.navigate`.

## Package map

```
armchair/
  domain/        robots, tooling, model_catalog, telemetry, installation, live_channels, live_signals,
                 recording, recording_stats, recording_summary, recording_text, playback,
                 log_events, log_charts, checklist,
                 program_sources, program_values, program_motion, program_checks, program_review, program_findings,
                 incidents, matching, evidence, incident_review, event_classes, joint_status, arm_health,
                 program_areas, guidance
  application/   jobs, signals, ports, services, rendering, preferences, workspace, view_options, mountings, playback,
                 robot_link, live_stream, capture, robot_session, transfer_progress,
                 flights, logs, programs, backups, status, status_collection, saved_sources
  adapters/      files, meshes, rtde, recordings, recording_file, preferences_file, log_files, csv_file, checklist_file,
                 program_files, evidence_files, ssh/ (trust, session, fast, copy),
                 pdf/ (document, flight, program, follow_up, status, status_evidence)
  desktop/       shell, pages/ (one module per page), viewer/ (3D view, simulator panels, playback), charts/,
                 kit/ (theme, dialogs, page, widgets, table), program_panels, status_outline, help_content
  bootstrap.py   builds the adapters and services, opens the window
  smoke.py       offline check of a packaged build
```

## Four seams that carry the design

**`Jobs`** (`application/jobs.py`). A long task is a plain function `work(job)`. It calls `job.check()` at checkpoints,
`job.status(text)`, `job.progress(fraction)`, `job.emit(kind, value)` and `job.ask(kind, details, default)`, and returns its result.
The runner owns the thread, cancellation, timeouts on questions, redaction of secrets, and delivery on the UI thread.
A cancelled job never delivers a result. `jobs.running()` answers "what is still working?" for the whole application.
The UI calls `jobs.pump()` from one timer.

**`RobotLink`** (`application/robot_link.py`). Owns the connection: settings, live session, latest sample, installation,
model check, stream health. `credentials(typed)` returns the connected robot's identity or, offline, the typed one.
Pages subscribe to changes; none of them stores credentials for a connected robot.

**`RobotFiles`** (port in `application/ports.py`, implemented by `adapters/ssh`). `connect(credentials, job)` yields a verified
`Remote` with `stat`, `listdir`, `read`, `download` and `make_archive`. `RobotSession` keeps one open for many requests and
reconnects only to the same robot. Trust questions go through `job.ask`. The fast and the standard
engine are chosen inside. Feature code is a sequence of these calls, so it is tested with an in-memory `Remote`.

**`Workspace`** (`application/workspace.py`). The active project and its folders. It creates a folder only when something is
saved. Switching is refused while `jobs.running()` or a recording is active.

## Pages

A page is a frame that takes `Services` and nothing else. It may implement `shown()`, `project_changed()`,
`unsaved()` (a question to ask before closing, or `None`) and `closed()`. The shell keeps the registry, so adding a page is
one line there. Pages are built on first visit [NFR-08] and kept [WRK-06].

## Fixed contracts [NFR-14]

- Preferences: version 1 JSON in the `URMotionStudio` configuration folder.
- Projects: `Documents\UR Motion Studio\<project>` with the version 2 subfolder names and marker file.
- Recordings: UR flight-report ZIP (`files/realtimedata.csv`, `metadata.json`, `summary.log`).
- Download library: `robot-<id>/manifest.json`. Checklists: version 1 JSON.

## Traceability

Every scenario has an ID such as `@LOG-05`. A test names what it proves with `@proves('LOG-05')` from `tests/spec.py`.
`tests/rebuild/test_specification.py` fails for a scenario without a test and for a test that names an unknown scenario.

## Rebuild policy

- Orchestration, transfers, state, navigation and pages are written new against the specification.
- Domain rules with a numeric or documented basis (kinematics, SLERP, log-code meanings, URScript evaluation,
  severity rules) keep their verified formulas and tables. They are restructured into pure modules, not re-derived.
- While both packages exist, `tests/rebuild/test_parity_*.py` run old and new on the same recordings, logs and programs and
  compare results. `motionstudio/`, its tests in `tests/`, the parity tests, `scripts/benchmark_flight_listing.py` and the
  `scp` requirement are deleted together once version 3 has run against real robots. `tests/rebuild` then becomes `tests`.

## Decisions

| Decision | Reason | Rejected |
|---|---|---|
| Stay on Tk, Matplotlib and the current dependencies | Meets NFR-13 today; nothing new to install, package or license | Qt: better widgets, but a new dependency and a full visual redesign that no scenario asks for |
| Functions plus a `job` for transfers | Each use case reads top to bottom and tests without threads | Job class hierarchies with mixins |
| Simple `Signal` observers | Three views share one playback; a handful of events | An event bus: untyped and hard to trace |
| Own `@proves` check | 40 lines of standard library | A Gherkin runner: a new dependency, and step code that repeats the tests |
