"""Qualities every page must have, checked on the real pages rather than page by page."""
import ast
from pathlib import Path
import tkinter as tk
from tkinter import ttk
import unittest

from armchair.desktop.kit import dialogs
from armchair.desktop.kit.theme import ScrollableFrame
from armchair.desktop.shell import PAGES
from tests.rebuild.fakes import needs_window, open_shell, run_window
from tests.spec import proves

DESKTOP = Path(dialogs.__file__).resolve().parents[1]
HARMLESS = {'Save robot logs?'}  # questions whose "Yes" replaces and discards nothing
ACTIONS = (ttk.Button, ttk.Entry, ttk.Combobox, ttk.Checkbutton, ttk.Radiobutton)


def visible_actions(widget):
    """Controls that should be on screen now; what scrolls or sits on another tab is reachable by other means."""
    for child in widget.winfo_children():
        if isinstance(child, (tk.Toplevel, ScrollableFrame)) or not child.winfo_manager():
            continue
        if isinstance(widget, ttk.Notebook) and widget.select() != str(child):
            continue
        if isinstance(child, ACTIONS):
            yield child
        yield from visible_actions(child)


class DialogDefaultTests(unittest.TestCase):
    @proves('NFR-11')
    def test_questions_that_replace_or_discard_default_to_no(self):
        for path in DESKTOP.rglob('*.py'):
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                if (isinstance(node, ast.Call) and getattr(node.func, 'attr', '') == 'askyesno'
                        and getattr(node.args[0], 'value', '') not in HARMLESS):
                    default = next((keyword.value.value for keyword in node.keywords if keyword.arg == 'default'), None)
                    self.assertEqual(default, 'no', f'{path.name}:{node.lineno}')


@needs_window
class UsabilityTests(unittest.TestCase):
    def setUp(self):
        self.shell = self.enterContext(open_shell())

    @proves('NFR-11')
    def test_actions_fit_the_minimum_window_and_take_keyboard_focus(self):
        root = self.shell.root
        root.geometry('1120x740')
        for name, *_rest in PAGES:
            with self.subTest(page=name):
                page = self.shell.show(name)
                run_window(self.shell, lambda: page.winfo_width() > 1000, timeout=2)
                problems = []
                for control in visible_actions(self.shell):
                    label = f'{control.winfo_class()} {control.cget("text") if "text" in control.keys() else control}'
                    right = control.winfo_rootx() - root.winfo_rootx() + control.winfo_width()
                    bottom = control.winfo_rooty() - root.winfo_rooty() + control.winfo_height()
                    if not control.winfo_ismapped() or right > root.winfo_width() or bottom > root.winfo_height():
                        problems.append(f'{label}: outside the window')
                    elif isinstance(control, ttk.Button) and control.winfo_width() < control.winfo_reqwidth():
                        problems.append(f'{label}: label cut off')
                    if not control.instate(['disabled']) and str(control.cget('takefocus')) == '0':
                        problems.append(f'{label}: not reachable by keyboard')
                self.assertEqual(problems, [])

    @proves('NFR-11', 'CON-12')
    def test_escape_declines_a_question(self):
        root = self.shell.root
        root.after(100, lambda: root.grab_current().event_generate('<Escape>'))
        self.assertFalse(dialogs.askyesno('Replace?', 'Replace the file?', parent=root, default='no'))
        root.after(100, lambda: root.grab_current().default_button.invoke())
        self.assertFalse(dialogs.askyesno('Replace?', 'Replace the file?', parent=root, default='no'))
