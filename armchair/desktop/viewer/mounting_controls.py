"""PolyScope-style mounting buttons: a display-only correction shared by every view of the same robot."""
import math
import tkinter as tk
from tkinter import ttk

from armchair.application.mountings import LIVE
from armchair.desktop.kit import theme
from armchair.desktop.kit.widgets import observe

STEP = 45  # degrees, as PolyScope's Installation → Mounting arrows


class MountingControls(ttk.Frame):
    """Adjusts the robot last passed to ``show``. ``compact`` stacks the controls for a narrow column."""

    def __init__(self, parent, services, compact=False):
        super().__init__(parent, padding=(0, 4) if compact else (12, 0, 12, 8), style='Toolbar.TFrame')
        self._mountings = services.mountings
        self.key, self.installation = LIVE, None
        self.angles = tk.StringVar(), tk.StringVar()
        self.state_text = tk.StringVar()
        self._drawn = None

        def row():
            if not compact:
                return self
            line = ttk.Frame(self, style='Toolbar.TFrame')
            line.pack(fill='x', pady=(0, 4))
            return line
        heading = row()
        ttk.Label(heading, text='Mounting', style='Panel.TLabel',
                  font=theme.font(10, 'bold') if compact else None).pack(side='left', padx=(0, 10))
        for index, name in enumerate(('Base', 'Tilt')):
            self._build_angle(row(), index, name, compact)
        self.reset = ttk.Button(heading, text='Use saved', command=lambda: self._mountings.set(self.key, None))
        self.reset.pack(side='right' if compact else 'left')
        ttk.Label(row(), textvariable=self.state_text, style='Muted.Panel.TLabel').pack(
            side='left', padx=(0 if compact else 12, 0))
        observe(self, self._mountings.changed, lambda key: key == self.key and self._refresh())
        self._refresh()

    def _build_angle(self, line, index, name, compact):
        ttk.Label(line, text=name, style='Muted.Panel.TLabel', width=5 if compact else 0).pack(side='left', padx=(0, 6))
        for text, delta in (('− 45°', -STEP), ('+ 45°', STEP)):
            ttk.Button(line, text=text, width=5, command=lambda: self.step(index, delta)).pack(side='left', padx=(0, 4))
        entry = ttk.Entry(line, textvariable=self.angles[index], width=6, justify='right')
        entry.pack(side='left')
        for event in ('<Return>', '<FocusOut>'):
            entry.bind(event, lambda _event: self.apply())
        ttk.Label(line, text='°', style='Panel.TLabel').pack(side='left', padx=(3, 14))

    def show(self, key, installation):
        """Adjust this robot from now on: LIVE or a recording_key, with its saved installation or None."""
        self.key, self.installation = key, installation
        self._refresh()

    def _shown(self):
        """Base and tilt being drawn, in degrees: the correction, else the saved mounting, else upright."""
        saved = self.installation.mounting if self.installation else None
        return [round(math.degrees(angle), 6) % 360 for angle in self._mountings.get(self.key) or saved or (0., 0.)]

    def _refresh(self, restore=False):
        drawn = [f'{angle:g}' for angle in self._shown()]
        if drawn != self._drawn or restore:  # an unrelated change leaves a half-typed angle alone
            self._drawn = drawn
            for variable, text in zip(self.angles, drawn):
                variable.set(text)
        adjusted, data = self._mountings.get(self.key) is not None, self.installation
        self.reset.configure(state='normal' if adjusted else 'disabled')
        if adjusted:
            self.state_text.set('Adjusted · display only · every view of this robot')
        elif data is None or data.mounting is None:
            self.state_text.set('No saved mounting · shown upright')
        else:
            saved = data.mounting_source == 'saved installation'
            self.state_text.set('Saved installation' if saved else f'From the {data.mounting_source}')

    def step(self, index, delta):
        angles = self._shown()
        angles[index] += delta
        self._adjust(angles)

    def apply(self):
        """Use the typed angles; text that is not a number is put back."""
        texts = [variable.get().strip() for variable in self.angles]
        if texts == self._drawn:
            return
        try:
            angles = [float(text) for text in texts]
        except ValueError:
            angles = [math.nan]
        if all(map(math.isfinite, angles)):
            self._adjust(angles)
        else:
            self._refresh(restore=True)

    def _adjust(self, angles):
        self._mountings.set(self.key, [math.radians(angle % 360) for angle in angles])
