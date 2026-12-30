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
                 robot_link, live_stream, capture, robot_session, archives, robot_pull,
                 flights, logs, programs, backups, status, status_collection
  adapters/      files, meshes, rtde, recordings, recording_file, preferences_file, log_files, csv_file, checklist_file,
                 program_files, evidence_files, ssh/ (trust, session, fast, copy),
                 pdf/ (document, flight, program, follow_up, status, status_evidence)
  desktop/       shell, robot_panel, pages/ (one module per page), viewer/ (3D view, simulator panels, playback), charts/,
                 kit/ (theme, dialogs, page, widgets, table), program_panels, status_outline, help_content
  bootstrap.py   builds the adapters and services, opens the window
  smoke.py       offline check of a packaged build
```

## Five seams that carry the design

**`Jobs`** (`application/jobs.py`). A long task is a plain function `work(job)`. It calls `job.check()` at checkpoints,
`job.status(text)`, `job.progress(fraction)`, `job.emit(kind, value)` and `job.ask(kind, details, default)`, and returns its result.
The runner owns the thread, cancellation, timeouts on questions, redaction of secrets, and delivery on the UI thread.
A cancelled job never delivers a result. `jobs.running()` answers "what is still working?" for the whole application.
The UI calls `jobs.pump()` from one timer.

**`RobotLink`** (`application/robot_link.py`). Owns the connection: settings, live session, latest sample, installation,
model check, stream health. It holds the one chosen robot, connected or not, and the logins used in this session.
`credentials()` returns the chosen robot's identity or raises `Refused`; a page then opens the robot panel through
`Services.choose_robot`. No page has login fields, except Backups for robots that were not used before [CON-06, BAK-06].

**`RobotFiles`** (port in `application/ports.py`, implemented by `adapters/ssh`). `connect(credentials, job)` yields a verified
`Remote` with `stat`, `listdir`, `readlink`, `read` and `download`. It has no way to write to the robot or to run a
command there [NFR-01]. `RobotSession` keeps one open for many requests and
reconnects only to the same robot. Trust questions go through `job.ask`. The fast and the standard
engine are chosen inside. Feature code is a sequence of these calls, so it is tested with an in-memory `Remote`.

**`Archives` and `RobotPull`** (`application/archives.py`, `robot_pull.py`). A project holds one TAR per robot and backup
day, and every download (backup, logs, flight reports, Robot Status) goes through the same two steps. `RobotPull` lists
what the robot has, asks `Archives` what the project already holds, and downloads the rest file by file into a part file.
`Archives.store` then packs the part file and the local copies into the robot's TAR, also after a lost connection.
The robot's identity and the backup's coverage are JSON in the TAR's own comment header, so a file can be moved freely.
Files inside a TAR are addressed as paths below it and opened with `open_saved`, so readers of logs and recordings do not
need to know where a file lives. `archives.changed` tells the pages to look again.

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
- Download library of version 2, read only: `robot-<id>/manifest.json`. Backups of version 2: any TAR with absolute paths. Checklists: version 1 JSON.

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
| One TAR per robot and day, packed on this computer | Files that arrived survive a dropped link; logs and reports are not downloaded twice | `tar` on the robot: writes to its disk, and a drop loses everything. A folder per robot: the user asked for the TAR |
| Same path, size and time means the same file | One listing decides what is new, without reading files on the robot | Checksums: SFTP has none, so every file would be read again |
| Simple `Signal` observers | Three views share one playback; a handful of events | An event bus: untyped and hard to trace |
| Own `@proves` check | 40 lines of standard library | A Gherkin runner: a new dependency, and step code that repeats the tests |
