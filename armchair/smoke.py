"""Offline check of a packaged build: everything imported late or bundled as data must be there and work."""
from importlib import import_module
from pathlib import Path
import time

from armchair.bootstrap import ADAPTERS

LOG = '3.5 :: 1s :: 2026-04-01 12:00:00 :: 110 :: C153A0:6 :: Smoke test\n'
RECORDING = 'Timestamp [s],Actual position j0 [rad]\n1,0.1\n1.002,0.2\n'
SCRIPT = ('set_payload(1, [0,0,.1])\nmovel(p[0,0,0,0,0,0], a=3, v=1)\nmovel(p[.03,.04,0,0,0,0], a=3, v=1)\n')
TIMEOUT = 60


def check(shell):
    """``shell`` runs on a temporary folder. Raises on the first thing that is missing."""
    from armchair.desktop.shell import PAGES
    services = shell.services
    assert shell.active == 'home' and not services.link.active, 'The start must not connect to a robot'
    for target in ADAPTERS.values():
        module, _, name = target.partition(':')
        assert getattr(import_module(f'armchair.adapters.{module}'), name), target
    from armchair.adapters.ssh import fast
    assert fast.available(), 'AsyncSSH is missing; downloads would fall back to paramiko'
    for name, *_rest in PAGES:
        shell.show(name)
        shell.root.update()
    services.preferences.set_theme('light')
    services.workspace.switch('Smoke project', create=True)
    folder = services.workspace.prepare(services.workspace.path('reports'))
    _run(shell, lambda job: _evidence(services.adapters, folder, job))
    _render(shell)
    services.preferences.set_theme('dark')
    shell.show_help()
    shell.root.update()


def _run(shell, work):
    """Run ``work(job)`` as the application would and wait for its result."""
    outcome = []
    shell.services.jobs.start('Smoke test', work, done=lambda _result: outcome.append(None), failed=outcome.append)
    deadline = time.monotonic() + TIMEOUT
    while not outcome and time.monotonic() < deadline:
        shell.root.update()
        time.sleep(.01)
    assert outcome == [None], outcome or 'The smoke job did not finish'


def _evidence(adapters, folder, job):
    """Read one file of each kind and write each PDF, without private recordings or a robot."""
    from armchair.application.status import analyze_folder
    from armchair.domain.program_review import review_program
    log, recording, script = (Path(folder) / name for name in ('log_history.txt', 'flight.csv', 'smoke.script'))
    for path, text in ((log, LOG), (recording, RECORDING), (script, SCRIPT)):
        adapters.write_text(path, text)
    assert len(adapters.load_logs([log]).events) == 1, 'The log parser found no incident'
    review = review_program(adapters.load_program(adapters.discover_programs(script)[0]))
    assert review.findings, 'The program review found nothing'
    for name, export, data in (('flight', adapters.export_flight_pdf, adapters.load_recording(recording)),
                               ('program', adapters.export_program_pdf, review),
                               ('status', adapters.export_status_pdf, analyze_folder(adapters, folder, job))):
        path = Path(folder) / f'{name}.pdf'
        export(data, path, job)
        assert path.read_bytes().startswith(b'%PDF-'), f'{name} PDF'
    from armchair.adapters.pdf.document import logo
    assert logo().size, 'The PDF logo is missing'


def _render(shell):
    """Every robot model loads and one is drawn, which also compiles the rasterizer."""
    from armchair.application.live_stream import RobotSample
    from armchair.desktop.viewer.robot_view import RobotView
    from armchair.domain.robots import MODELS
    for model in MODELS:
        assert len(shell.services.adapters.load_robot_mesh(model)) == 7, f'Mesh missing: {model}'
    page = shell.show('home')
    view = RobotView(page, shell.services, 'UR15', mounting_key='smoke')
    view.place(relwidth=1, relheight=1)
    shell.root.update()
    view.update_robot(RobotSample(1, (0, -1, 1, 0, 0, 0), (.3, -.2, .7, 0, 0, 0), time.monotonic()), None)
    assert view.rendered_triangles > 100, 'The renderer drew no robot'
    view.destroy()
