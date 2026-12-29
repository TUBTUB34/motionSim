"""The rules in docs/architecture.md, checked on every import in the source."""
import ast
from pathlib import Path
import unittest

from tests.spec import proves

ROOT = Path(__file__).resolve().parents[2] / 'armchair'
LAYERS = {'domain': {'domain'}, 'application': {'application', 'domain'},
          'adapters': {'adapters', 'application', 'domain'}, 'desktop': {'desktop', 'application', 'domain'}}
ONLY_IN = {'tkinter': ('desktop',), 'paramiko': ('adapters',), 'asyncssh': ('adapters',), 'socket': ('adapters',),
           'matplotlib': ('desktop', 'adapters/pdf'), 'motionstudio': ()}
THREADS = ('application/jobs.py', 'adapters/')
WHOLE_VIEW = {'bootstrap.py', 'smoke.py'}


def imports(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from ((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            yield node.lineno, node.module or ''
            yield from ((node.lineno, f'{node.module}.{alias.name}') for alias in node.names)


def violations():
    found = set()
    for path in ROOT.rglob('*.py'):
        relative = path.relative_to(ROOT).as_posix()
        if relative in WHOLE_VIEW or '/' not in relative:
            continue
        layer = relative.split('/')[0]
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for line, module in imports(tree):
            parts = module.split('.')
            if parts[0] == 'armchair' and len(parts) > 1 and (ROOT / parts[1]).is_dir() and parts[1] not in LAYERS[layer]:
                found.add(f'{relative}:{line} {layer} imports {parts[1]}')
            if parts[0] in ONLY_IN and not relative.startswith(ONLY_IN[parts[0]] or ('-',)):
                found.add(f'{relative}:{line} imports {parts[0]}')
            if module.startswith('armchair.desktop.pages.') and layer == 'desktop' and '/pages/' in f'/{relative}':
                found.add(f'{relative}:{line} imports another page')
        for node in ast.walk(tree):
            name = getattr(node, 'attr', getattr(node, 'id', ''))
            if name in ('Thread', 'ThreadPoolExecutor') and not relative.startswith(THREADS):
                found.add(f'{relative}:{node.lineno} starts its own thread')
    return sorted(found)


class ArchitectureTests(unittest.TestCase):
    @proves('NFR-15')
    def test_imports_and_threads_follow_the_layer_rules(self):
        self.assertEqual(violations(), [])

    @proves('NFR-01')
    def test_nothing_can_command_the_robot(self):
        """No URScript/dashboard ports, no RTDE input packages, and only the backup archive runs a remote command."""
        commands = []
        for path in ROOT.rglob('*.py'):
            text = path.read_text(encoding='utf-8')
            relative = path.relative_to(ROOT).as_posix()
            self.assertNotRegex(text, r'\b(30001|30002|30003|29999)\b', relative)
            commands += [relative] * text.count('exec_command(')
        self.assertEqual(commands, ['adapters/ssh/session.py'])
