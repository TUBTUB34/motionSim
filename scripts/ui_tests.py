"""Run UI tests from WSL on hidden Windows desktops, never on the visible one.

    .venv/bin/python scripts/ui_tests.py [--stage NAME] [--jobs N] [test module ...]

Copies the sources to %TEMP%\\armchair-rebuild\\NAME, then runs each test module in its own process, desktop and
user folder. Without modules it runs every tests file that opens windows. ARMCHAIR_WINDOWS_PYTHON names the
python.exe to use; it needs the packages in requirements.txt.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ('armchair', 'tests', 'assets/robots', 'assets/flightreports', 'samples', 'scripts', 'docs/spec', 'main.py')
MODULE_TIMEOUT = 240


def output(*command):
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout.strip()


def windows_temp():
    path = output('cmd.exe', '/c', 'echo %TEMP%').splitlines()[-1].strip()
    return Path(output('wslpath', '-u', path)) / 'armchair-rebuild'


def stage(name):
    target = windows_temp() / name
    (target / 'assets').mkdir(parents=True, exist_ok=True)
    (target / 'docs').mkdir(exist_ok=True)
    for source in SOURCES:
        path = ROOT / source
        if path.exists():
            slash = '/' if path.is_dir() else ''
            subprocess.run(['rsync', '-rt', '--delete', '--exclude=__pycache__', f'{path}{slash}', f'{target / source}{slash}'], check=True)
    return target


def run(python, target, module):
    home = target / 'home' / module
    home.mkdir(parents=True, exist_ok=True)
    paths = {'USERPROFILE': home, 'LOCALAPPDATA': home, 'MOTIONSIM_WORKSPACE': home / 'Projects',
             'MOTIONSIM_PREFERENCES_PATH': home / 'preferences.json'}
    flags = {'MOTIONSIM_UI_TESTS': '1', 'PYTHONDONTWRITEBYTECODE': '1'}
    environment = {**os.environ, **{key: str(value) for key, value in paths.items()}, **flags,
                   'WSLENV': ':'.join([f'{key}/p' for key in paths] + list(flags))}
    started = time.monotonic()
    try:
        result = subprocess.run([python, 'scripts/run_hidden.py', output('wslpath', '-w', python), '-m', 'unittest', module],
                                cwd=target, env=environment, capture_output=True, text=True, errors='replace', timeout=MODULE_TIMEOUT)
        code, text = result.returncode, (result.stdout + result.stderr).strip()
    except subprocess.TimeoutExpired as error:
        code, text = 1, f'TIMED OUT after {MODULE_TIMEOUT} s\n{(error.stderr or b"").decode(errors="replace")[-3000:]}'
    return module, code, text, time.monotonic() - started


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('modules', nargs='*')
    parser.add_argument('--stage', default='main')
    parser.add_argument('--jobs', type=int, default=4)
    options = parser.parse_args()
    python = os.environ.get('ARMCHAIR_WINDOWS_PYTHON')
    if not python:
        sys.exit('Set ARMCHAIR_WINDOWS_PYTHON to a Windows python.exe that has the packages in requirements.txt.')
    modules = options.modules or ['.'.join(path.relative_to(ROOT).with_suffix('').parts)
                                  for path in sorted((ROOT / 'tests').rglob('test_*.py'))
                                  if '@needs_window' in path.read_text(encoding='utf-8')]
    target = stage(options.stage)
    failed = False
    with ThreadPoolExecutor(options.jobs) as pool:
        for module, code, text, seconds in pool.map(lambda module: run(python, target, module), modules):
            failed |= code != 0
            print(f'{"FAILED" if code else "ok":6} {module} ({seconds:.0f} s)  {text.splitlines()[-1] if text else ""}', flush=True)
            if code:
                print(text[-6000:])
    sys.exit(failed)


if __name__ == '__main__':
    main()
