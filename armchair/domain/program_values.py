"""What URScript expressions evaluate to, as far as the source proves it. Nothing is executed.

``resolve`` evaluates a small numeric subset. ``source_contexts`` says which values are certain at each call,
``source_definitions`` which initial values may be used for estimates that are labelled as such (PRG-05).
"""
import ast
from dataclasses import dataclass
import math
import operator
import re

from armchair.domain.program_sources import masked, without_comments

OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
             ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
FUNCTIONS = {'sqrt': math.sqrt, 'sin': math.sin, 'cos': math.cos, 'tan': math.tan, 'atan2': math.atan2, 'abs': abs,
             'floor': math.floor, 'ceil': math.ceil, 'd2r': math.radians, 'r2d': math.degrees}
PURE_CALLS = {*FUNCTIONS, 'struct', 'pose_add', 'pose_trans'}
MOVE_STATEMENT = re.compile(r'^(movej|movel|movep|movec|optimovej|optimovel)\s*\(')
FUNCTION_NAMES = re.compile(r'^\s*def\s+([A-Za-z_]\w*)\s*\(', re.M)
MAX_LENGTH, MAX_NODES, MAX_DEPTH, MAX_ELEMENTS, MAX_EXPONENT, MAX_VALUE = 8192, 200, 32, 64, 32, 1e100


@dataclass(frozen=True)
class Pose:
    values: tuple


@dataclass(frozen=True)
class Record:
    """A numeric URScript struct, never a Python object exposed to attributes."""
    fields: dict


def scalar(value):
    return type(value) in (int, float) and math.isfinite(value)


def resolve(expression, values):
    """A number, tuple, Pose or Record; None for anything that depends on runtime input or is not supported."""
    if not expression or len(expression) > MAX_LENGTH:
        return None
    try:
        tree = ast.parse(expression.strip().replace('\n', ' '), mode='eval')
        if sum(1 for _ in ast.walk(tree)) > MAX_NODES:
            return None
        return _evaluate(tree.body, values, 0)
    except (ValueError, TypeError, SyntaxError, OverflowError, ZeroDivisionError, IndexError, RecursionError,
            MemoryError):
        return None


def _evaluate(node, values, depth):
    if depth > MAX_DEPTH:
        raise ValueError('Expression too deep')
    result = _node_value(node, values, lambda child: _evaluate(child, values, depth + 1))
    if isinstance(result, (Pose, Record, tuple)):
        return result
    return result if scalar(result) and abs(result) <= MAX_VALUE else None


def _node_value(node, values, evaluate):
    match node:
        case ast.Constant() if scalar(node.value):
            return float(node.value)
        case ast.Name():
            return values.get(node.id)
        case ast.List() | ast.Tuple() if len(node.elts) <= MAX_ELEMENTS:
            items = tuple(evaluate(item) for item in node.elts)
            return items if all(map(scalar, items)) else None
        case ast.UnaryOp(op=ast.UAdd() | ast.USub()):
            value = evaluate(node.operand)
            return (value if isinstance(node.op, ast.UAdd) else -value) if scalar(value) else None
        case ast.BinOp():
            left, right, operation = evaluate(node.left), evaluate(node.right), OPERATORS.get(type(node.op))
            if operation is None or not scalar(left) or not scalar(right):
                return None
            return None if operation is operator.pow and abs(right) > MAX_EXPONENT else operation(left, right)
        case ast.Subscript(value=ast.Name(id='p'), slice=ast.Tuple()):
            parts = evaluate(node.slice)
            return Pose(parts) if parts is not None and len(parts) == 6 else None
        case ast.Subscript():
            vector, index = evaluate(node.value), evaluate(node.slice)
            vector = vector.values if isinstance(vector, Pose) else vector
            return vector[int(index)] if isinstance(vector, tuple) and scalar(index) and index == int(index) else None
        case ast.Attribute():
            record = evaluate(node.value)
            return record.fields.get(node.attr) if isinstance(record, Record) else None
        case ast.Call(func=ast.Name(id=name)) if name not in values:  # a program may define its own sqrt()
            if name == 'struct':
                return _struct(node, evaluate)
            arguments = [evaluate(argument) for argument in node.args]
            if name in FUNCTIONS and not node.keywords and all(map(scalar, arguments)):
                return FUNCTIONS[name](*arguments)
    return None


def _struct(node, evaluate):
    if node.args or len(node.keywords) > MAX_ELEMENTS or any(item.arg is None for item in node.keywords):
        return None
    fields = {item.arg: evaluate(item.value) for item in node.keywords}
    return Record(fields) if None not in fields.values() else None


def statements(script):
    """(first line, last line, text) of each logical statement; a statement continues inside brackets and strings."""
    source = without_comments(script) + '\n'
    start, first, line, depth = 0, 1, 1, 0
    for index, (char, structure) in enumerate(zip(source, masked(source))):
        depth += (structure in '([{') - (structure in ')]}')
        if structure in '\n;' and depth == 0:
            text = source[start:index].strip()
            if text:
                yield first, line, text
            start, first = index + 1, line + (char == '\n')
        line += char == '\n'


def _unknown_functions(script):
    """Functions the script defines itself: their results stay unknown, even when they are named like a built-in."""
    return dict.fromkeys(FUNCTION_NAMES.findall(script))


def source_contexts(script, calls):
    """{call: (certain values, block)}. Moves in the same block follow each other without runtime flow in between."""
    contexts, values, block = {}, {}, 0
    remaining = list(reversed(calls))
    lines = script.splitlines()
    threaded = bool(re.search(r'^\s*thread\b|\brun\s+[A-Za-z_]\w*\s*\(', script, re.M))  # may change any global
    shadowed = {name: None for name in _unknown_functions(script) if name in PURE_CALLS}
    known = (PURE_CALLS - shadowed.keys()) | {call.name for call in calls}
    for first, last, text in statements(script):
        if re.match(r'^(def|sec|thread|if|elif|else|while|for|end|return|break|continue)\b', text):
            values, block = {}, block + 1
            continue
        while remaining and remaining[-1].line < first:
            remaining.pop()
        current = []
        while remaining and remaining[-1].line <= last:
            current.append(remaining.pop())
        if any(name not in known for name in re.findall(r'\b([A-Za-z_]\w*)\s*\(', text)):
            values, block = {}, block + 1  # an unknown helper can change globals and move the robot
        several = any(';' in line for line in lines[first - 1:last])
        for call in current:
            contexts[call] = ({}, -call.line) if several else ({**({} if threaded else values), **shadowed}, block)
        assignment = re.match(r'^(?:(?:local|global)\s+)?([A-Za-z_]\w*)(\[[^=]*\])?\s*=\s*(.*)$', text, re.S)
        if assignment:
            name, indexed, expression = assignment.groups()
            value = None if indexed else resolve(expression, {**values, **shadowed})
            if indexed or (value is None and '(' in expression):
                values = {}
            values = {**values, name: value}
            block += 1  # a named target can change between adjacent moves
        elif not (current and MOVE_STATEMENT.match(text)):
            # Waits, configuration changes and speed or servo moves interrupt the provable waypoint chain.
            block += 1
            if not current:
                values = {}
    return contexts


def source_definitions(script):
    """{name: (value, line)} of globals that are set exactly once, unconditionally, at the start of the program.

    These are not runtime facts: a helper may run before the initialization, and external code can change globals.
    Callers must say so, as ``definition_estimate`` does.
    """
    logical = list(statements(script))
    wrapped = _is_wrapped(logical)
    definitions, writes, blocked, stack = {}, {}, set(), []
    for first, _last, text in logical:
        header = re.match(r'^(def|sec|thread)\s+\w+\s*\((.*?)\)', text, re.S)
        if header:
            blocked.update(re.findall(r'\b[A-Za-z_]\w*\b', header.group(2)))  # parameters shadow globals
            stack.append(header.group(1))
        elif re.match(r'^(if|while|for)\b', text):
            stack.append('flow')
        elif re.match(r'^end\b', text):
            del stack[-1:]
        elif assignment := re.match(r'^(?:(local|global)\s+)?([A-Za-z_]\w*)([\[.][^=]*)?\s*=\s*(.*)$', text, re.S):
            scope, name, indexed, expression = assignment.groups()
            writes[name] = writes.get(name, 0) + 1
            if indexed or scope == 'local' or stack and not (wrapped and stack in (['def'], ['sec'])):
                blocked.add(name)
            else:
                definitions[name] = (expression, first)
    unknown = _unknown_functions(script)
    resolved = {}
    for name, (expression, line) in definitions.items():
        # In source order: a later initializer cannot have set an earlier value.
        if writes[name] == 1 and name not in blocked:
            value = resolve(expression, {**{key: known for key, (known, _line) in resolved.items()}, **unknown})
            if value is not None:
                resolved[name] = (value, line)
    for match in FUNCTION_NAMES.finditer(script):
        resolved[match.group(1)] = (None, script.count('\n', 0, match.start()) + 1)
    return resolved


def _is_wrapped(logical):
    """Whether one def or sec holds the whole script, as PolyScope generates it."""
    depth = 0
    for index, (_first, _last, text) in enumerate(logical):
        if re.match(r'^(def|sec|thread|if|while|for)\b' if index else r'^(def|sec)\b', text):
            depth += 1
        elif index and re.match(r'^end\b', text):
            depth -= 1
        if depth == 0:
            return bool(index) and index == len(logical) - 1
    return False


def definition_estimate(expression, definitions):
    """(value, the assumptions behind it). The note is '' when the value does not depend on any definition."""
    value = resolve(expression, {name: known for name, (known, _line) in definitions.items()})
    names = sorted(set(re.findall(r'\b[A-Za-z_]\w*\b', expression or '')) & definitions.keys())
    if value is None or not names:
        return value, ''

    def describe(name):
        known, line = definitions[name]
        return f'{name}={known:.9g} (line {line})' if scalar(known) else f'{name} (line {line})'
    return value, ('Source-definition estimate using ' + ', '.join(map(describe, names)) +
                   '. Initialization order, runtime changes and execution are not proven. ')
