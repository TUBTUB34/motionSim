"""Temporary: the new Program check gives the results of the old one on real programs. Removed with motionstudio/."""
import dataclasses
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from armchair.adapters.program_files import discover_programs, load_program
from armchair.domain.program_findings import program_report
from armchair.domain.program_review import CB_E_SERIES, OTHER, review_program
from motionstudio.programs import check as old_check, findings as old_findings
from tests.spec import proves

FLIGHTS = Path(__file__).resolve().parents[2] / 'assets/flightreports'
LIMITS = {'joint_velocity': 1., 'tcp_velocity': .2, 'joint_acceleration': 2., 'tcp_acceleration': .5}
# Motion that the supplied programs do not use.
SCRIPT = '''def program():
  global target=p[0,0,0,0,0,0]
  set_tcp(p[0,0,.247,0,d2r(179.99),0])
  set_target_payload(LOAD.M, LOAD.COG, [.1,.1,.1,0,0,0], transition_time=1.5) # full, "tray"
  movel(target, a=3, v=.5, r=.01)
  movel(pose_trans(target, p[0,.02,0,0,0,0]), r=radius)
  movec(p[0,.1,0,0,0,0], p[.1,.1,0,0,0,0], 3, .5, .1)
  movep([1,2,3], 1.2, .25, .02)
  speedl([.3,.4,0,0,0,1], 2, aRot=-1); speedj([0,-2,0,0,0,0], fast)
  optimovej(q, a=1.2, v=.5)
  optimovel(target, a=.5, v=-2, r=-1)
  servoj(q, a=999, v=999)
  while (input):
    movej(get_inverse_kin(target), a=fast, t=2)
    textmsg("movej(q)")
  end
  position_deviation_warning(True, .4)
  socket_open("192.0.2.1", 1)
  set_payload(-1, [0,0])
  LOAD=struct(M=6.3,COG=[0,-.01,.1])
  radius=.025
  fast=12
end
'''


def plain(items):
    return [dataclasses.asdict(item) if dataclasses.is_dataclass(item) else item for item in items]


class ProgramParityTests(unittest.TestCase):
    def compare(self, new_pair, old_pair, profile, limits):
        program = load_program(new_pair)
        new, old = review_program(program, profile, limits), old_check.review_program(old_pair, profile, limits)
        self.assertEqual(plain(new.findings), plain(old.findings))
        self.assertEqual((new.counts, new.checklist, new.profile, new.script_lines),
                         (old.counts, old.checklist, old.profile, old.script_lines))
        self.assertEqual(program.hashes, old.hashes)
        self.assertEqual((program.installation_source, program.installation_note),
                         (old.metadata.get('reviewInstallation', ''), old.metadata.get('reviewInstallationNote', '')))
        new_report, old_report = program_report(new), old_findings.program_report(old)
        self.assertEqual((new_report.score, new_report.actions()), (old_report.score, old_report.actions()))
        for name in ('findings', 'observations', 'values'):
            self.assertEqual(plain(getattr(new_report, name)), plain(getattr(old_report, name)), name)
        return len(new.findings)

    def compare_all(self, path):
        new_pairs, old_pairs = discover_programs(path), old_check.discover_programs(path)
        self.assertEqual([(pair.name, pair.origin.identity) for pair in new_pairs],
                         [(pair.name, (pair.urp or pair.script).identity) for pair in old_pairs])
        return sum(self.compare(new, old, profile, limits) for new, old in zip(new_pairs, old_pairs)
                   for profile, limits in ((CB_E_SERIES, None), (OTHER, LIMITS), ('Auto (URP version)', None)))

    @proves('PRG-03', 'PRG-08')
    def test_supplied_programs(self):
        archives = sorted(FLIGHTS.glob('*.zip'))
        if not archives:
            self.skipTest('the recordings are not distributed with the source')
        self.assertGreater(sum(map(self.compare_all, archives[-2:])), 1000)

    @proves('PRG-03', 'PRG-05')
    def test_every_motion_command(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        (folder / 'demo.script').write_text(SCRIPT, encoding='utf-8')
        self.assertGreater(self.compare_all(folder), 100)
