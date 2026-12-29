"""Links tests to the scenarios in docs/spec. See docs/architecture.md, "Traceability"."""
import ast
from pathlib import Path
import re

TESTS = Path(__file__).resolve().parent
FEATURES = TESTS.parent / 'docs' / 'spec'
SCENARIO_ID = re.compile(r'@([A-Z]{3,4}-\d+)\b')


def proves(*_ids):
    """Mark a test (or a TestCase) with the scenarios it proves."""
    return lambda test: test


def scenario_ids():
    return {match for path in FEATURES.glob('*.feature') for match in SCENARIO_ID.findall(path.read_text(encoding='utf-8'))}


def proven_ids():
    """{scenario ID: [test file, ...]}, read from the source so UI tests count even where they are skipped."""
    found = {}
    for path in sorted(TESTS.rglob('test_*.py')):
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Call) and getattr(node.func, 'id', None) == 'proves':
                for argument in node.args:
                    found.setdefault(argument.value, []).append(path.name)
    return found
