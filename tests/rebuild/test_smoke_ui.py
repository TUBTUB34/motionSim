import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from armchair import smoke
from armchair.adapters.ssh import fast
from tests.rebuild.fakes import needs_window, open_shell
from tests.spec import proves

ROOT = Path(__file__).resolve().parents[2]


@needs_window
class SmokeTests(unittest.TestCase):
    @proves('NFR-13')
    def test_the_packaging_check_passes_offline(self):
        with open_shell() as shell, patch.object(fast, 'available', return_value=True):
            smoke.check(shell)

    @proves('NFR-13')
    def test_a_missing_part_exits_1_and_leaves_no_settings_behind(self):
        with tempfile.TemporaryDirectory() as home:
            code = 'import sys; sys.argv.append("--smoke-test"); import armchair.smoke as s, armchair.bootstrap as b; ' \
                   's.ADAPTERS["missing"] = "files:nothing"; b.main()'
            result = subprocess.run([sys.executable, '-c', code], cwd=ROOT, capture_output=True, text=True, timeout=90,
                                    env={**os.environ, 'MOTIONSIM_PREFERENCES_PATH': str(Path(home) / 'p.json'),
                                         'MOTIONSIM_WORKSPACE': str(Path(home) / 'Projects')})
            self.assertEqual((result.returncode, list(Path(home).iterdir())), (1, []), result.stderr)
            self.assertIn('nothing', result.stderr)
