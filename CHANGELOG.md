# Changelog

Versions follow `armchair/__init__.py` (`__version__`). Each release is tagged `v<version>` in git, and the
Windows build is `dist/ArmChair-v<version>.exe`.

## 3.0.0 (unreleased)

Rebuilt from the ground up from a written specification (`docs/spec`) on a new architecture (`docs/architecture.md`).
Settings, projects, recordings, downloads and checklists from version 2 open unchanged.

- Connect or change robot from any page with the robot panel at the top right. The chosen robot serves every page, with or
  without a live connection, and robots used in this session keep their login.
- Back up several robots at once: enter their IPs, and each address with a robot gets its own backup.
- Files are pulled one by one and packed on this computer. A dropped connection keeps everything that arrived, and
  nothing is written to the robot any more.
- Large files download over four connections at once, which helps on links that lose packets, and folders are listed side by
  side. A remote-access VPN that carries everything in one tunnel, such as Talk2M over TCP, keeps its own speed limit.
- One TAR per robot and day (`Project-IP-YYYY-MM-DD.tar`) holds programs, apps, logs and flight reports. Logs and Flight
  reports read it and add to it, so nothing is downloaded twice.
- Flight reports lists the recordings of the active project only, by day and robot, with time and program instead of
  file names.
- Removed: the folder choice in Flight reports (use **Open…**), and the project name and destination on the Backups page
  (backups go into the active project).
- PDF exports, program searches and log exports can be cancelled. Every running task is named in the footer.
- Playback, view options and mounting are shared by every 3D view. Playback continues while you use another page.
- Robot Status hot spots name the script lines where the robot stopped.
- Program Checker: advanced settings take the place of the results while open, so both fit a small window.
- A stalled download is reported after 60 seconds without data, not up to 30 seconds later.

Fixed:

- A recording saved after connecting to another robot was labelled with that robot's model, address and installation.
- Declining an unknown SSH key could ask again up to three times.
- A changed robot identity made every remaining download of a batch fail one by one.
- Local folder paths could appear in the client's Robot Status PDF.
- Recordings without telemetry are now listed in Robot Status instead of being left out silently.
- Program Check read the time argument of `speedj` and `speedl` as a velocity.
- Log CSV exports missed formulas that start with a space.
- Robot Status counted a code that stopped two joints at once for only one of them, so the other could be rated Good.
- Robot Status counted events twice when copies of one robot's log lay in different subfolders.
- Recordings from controllers set to a zone such as EST or PST never matched the log.
- Recordings from PolyScope 5.26 showed no robot, because the controller names its arm file differently.
- A log that grew while the robot archived it failed the whole backup.
- A full disk or a robot restart now ends a live recording with the reason.
- Dollar signs in program names or messages could break a PDF report.

## 2.1.0 (2026-11-20)

- Robot Status report rebuilt as an arm health report: overall status, headline numbers and top risks; a joint
  dashboard (Good / Monitor / Attention required / Critical with key metrics, event counts and trend); findings
  grouped by event type and joint with severity; where the program struggles, with Program Check cross-references;
  event timeline; recommendations split into program, maintenance, application and further data. Rating rules are
  printed in the report. Repeated text and incident-ID lists are gone.
- Program Check report follows the same layout: health score, severity-rated findings (P-01…) with a specific fix,
  observations to verify on the robot, and a prioritised action list.
- Robot Status runs Program Check on the program saved in each matched flight recording.
- All PDFs carry the APEX logo in the header.
- Flight recordings are now matched to log events on the controller clock (logs have no time zone), and recordings
  are no longer dropped by an over-strict memory limit.
- Collect & analyze reuses files the project already holds (backup tar, Flight reports, earlier Robot Status runs,
  Logs) and downloads only what is missing; with nothing saved it downloads one tar into Backups.
- Fixed the empty "Flight recordings:" collection warning. The footer and new live recordings show ArmChair.

## 2.0.2 (2026-11-20)

First numbered release.

- Settings page (Ctrl+,): working folder, projects, light/dark theme, text size (90–150 %), saved robots.
- Projects: everything saved (flight reports, robot programs, Robot Status, backups, logs, reports, checklists)
  goes into the active project in the working folder (default `Documents\UR Motion Studio`). Save and open dialogs
  start there. Files from earlier versions can be moved in from Settings; nothing is overwritten.
- The footer shows the active project; the theme switch moved to Settings.
- The app is now called ArmChair (window titles, dialogs, PDF author, recordings). Data folders keep their
  earlier names, so saved settings and projects are found as before.
- The version is shown in Settings and in the EXE's file properties.
