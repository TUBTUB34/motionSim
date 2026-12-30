"""Shared native desktop design tokens and controls from the URacle references.

The application uses dark, dense panels with fine borders and blue interaction
accents. PDF export deliberately keeps its separate print palette.
"""
import sys
import tkinter as tk
from tkinter import font as font_module, ttk
from PIL import Image, ImageDraw, ImageTk

PALETTES = {
    'dark': {
        'BACKGROUND': '#090e14', 'PANEL': '#101922', 'FIELD': '#0b1219',
        'BORDER': '#263744', 'INK': '#dce6ee', 'MUTED': '#91a9bb',
        'ACCENT': '#39a9ed', 'TARGET': '#99d74c', 'SELECTED': '#244156',
        'DANGER': '#f16b75', 'WARNING': '#e8b45d', 'HOVER': '#1a2c3b',
        'PRESSED': '#21435a', 'DISABLED': '#667b8c', 'ACCENT_HOVER': '#28516b',
        'SERIES_PURPLE': '#c795d8', 'SERIES_TEAL': '#73d4c5',
    },
    'light': {
        'BACKGROUND': '#f3f6f8', 'PANEL': '#e8eef3', 'FIELD': '#ffffff',
        'BORDER': '#b4c2ce', 'INK': '#172d3d', 'MUTED': '#4a6375',
        'ACCENT': '#006caa', 'TARGET': '#437617', 'SELECTED': '#cce4f5',
        'DANGER': '#b52d3b', 'WARNING': '#8c5409', 'HOVER': '#dbe7ef',
        'PRESSED': '#c6dfef', 'DISABLED': '#627787', 'ACCENT_HOVER': '#b8d8ee',
        'SERIES_PURPLE': '#805096', 'SERIES_TEAL': '#147566',
    },
}
MODE = 'dark'


def _select_palette(mode):
    global MODE, TEXT, ACTUAL, SUCCESS, CHART_SERIES
    MODE = mode
    # These are this module's public design tokens. Callers use ui_theme.TOKEN
    # so newly created widgets follow the current application palette.
    globals().update(PALETTES[mode])
    TEXT, ACTUAL, SUCCESS = INK, ACCENT, TARGET
    CHART_SERIES = (ACCENT, TARGET, WARNING, SERIES_PURPLE, DANGER, SERIES_TEAL)


_select_palette(MODE)
SPACING = (4, 8, 12, 16, 24)
RADIUS = 3
BORDER_WIDTH = 1
CONTROL_HEIGHT = 34
TYPE_SIZE = {'small': 9, 'body': 10, 'section': 9, 'title': 17, 'hero': 23}
# The references use borders and active outlines, not drop shadows.
SHADOW = None
TEXT_SCALE = 1.  # the Settings text size; every font below follows it
_FONTS = {}  # named font -> (designed size in points, weight, monospaced)
_FONT_ROOT = None


def font(size, weight='normal', mono=False):
    """Name of a shared font that follows the text-size setting; use it instead of a (family, size) tuple."""
    name = f'Studio{"Mono" if mono else ""}{size}{"Bold" if weight == "bold" else ""}'
    if name not in _FONTS:
        _FONTS[name] = (size, weight, mono)
        if _FONT_ROOT is not None:
            try:
                _configure_font(_FONT_ROOT, name)
            except tk.TclError:
                pass  # that window was closed; the next apply_theme creates every registered font
    return name


def _configure_font(root, name):
    size, weight, mono = _FONTS[name]
    family = (font_module.nametofont('TkFixedFont', root=root).actual('family') if mono
              else getattr(root, '_studio_font_family', 'TkDefaultFont'))
    options = ('-family', family, '-size', max(6, round(size * TEXT_SCALE)), '-weight', weight)
    # Created through Tcl so Tk owns the font: a tkinter Font object deletes its font when garbage-collected.
    exists = name in root.tk.splitlist(root.tk.call('font', 'names'))
    root.tk.call('font', 'configure' if exists else 'create', name, *options)


def _apply_fonts(root):
    global _FONT_ROOT
    _FONT_ROOT = root
    if not hasattr(root, '_studio_font_family'):
        available = set(font_module.families(root))
        root._studio_font_family = next((name for name in ('Segoe UI', 'Noto Sans', 'DejaVu Sans')
                                         if name in available), 'TkDefaultFont')
    body = max(6, round(TYPE_SIZE['body'] * TEXT_SCALE))
    for name in ('TkDefaultFont', 'TkTextFont'):
        font_module.nametofont(name, root=root).configure(family=root._studio_font_family, size=body)
    for name in _FONTS:
        _configure_font(root, name)


def _row_height(root):
    # Keeps the designed 30 px rows at 100 % and grows them with larger text.
    return max(30, font_module.nametofont('TkDefaultFont', root=root).metrics('linespace') + 12)


def set_text_scale(root, percent):
    """Resize every application font in place; open pages, documents and connections are kept."""
    global TEXT_SCALE
    root = root._root()
    TEXT_SCALE = percent / 100
    _apply_fonts(root)
    ttk.Style(root).configure('Treeview', rowheight=_row_height(root))


def _build_theme(root, style):
    """Create one palette's native styles and image elements exactly once."""
    style.configure('.', background=BACKGROUND, foreground=INK, font='TkDefaultFont',
                    bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER,
                    focuscolor=ACCENT, troughcolor=FIELD, selectbackground=SELECTED,
                    selectforeground=INK, insertcolor=INK)
    images = []

    def surface(fill, border, size=(40, CONTROL_HEIGHT), radius=RADIUS, stripe=False):
        scale = 3
        im = Image.new('RGBA', (size[0]*scale, size[1]*scale))
        draw = ImageDraw.Draw(im)
        draw.rounded_rectangle((1, 1, size[0]*scale-2, size[1]*scale-2), radius=radius*scale,
                               fill=fill, outline=border, width=scale)
        if stripe:
            draw.line((radius*scale, 2*scale, (size[0]-radius)*scale, 2*scale), fill=ACCENT, width=3*scale)
        photo = ImageTk.PhotoImage(im.resize(size, Image.Resampling.LANCZOS), master=root)
        images.append(photo)
        return photo

    def element(name, normal, *states, border=4):
        style.element_create(name, 'image', normal, *states, border=border, padding=0, sticky='nsew')

    disabled = surface(PANEL, BORDER)
    element('Studio.button', surface(FIELD, BORDER), ('disabled', disabled),
            ('pressed', surface(PRESSED, ACCENT)), ('focus', surface(FIELD, ACCENT)),
            ('active', surface(HOVER, ACCENT)))
    element('Studio.accent', surface(PRESSED, ACCENT), ('disabled', disabled),
            ('pressed', surface(SELECTED, INK)), ('focus', surface(PRESSED, INK)),
            ('active', surface(ACCENT_HOVER, ACCENT)))
    for name, background in (('TButton', 'Studio.button'), ('Accent.TButton', 'Studio.accent')):
        style.layout(name, [(background, {'sticky': 'nsew', 'children': [
            ('Button.padding', {'sticky': 'nsew', 'children': [('Button.label', {'sticky': 'nsew'})]})]})])
        style.configure(name, padding=(12, 6), borderwidth=0, anchor='center', background=BACKGROUND, foreground=INK)
        style.map(name, foreground=[('disabled', DISABLED)], background=[('!disabled', BACKGROUND)])
    # Top navigation: text tabs on the bar; the current page carries an accent underline.
    def tab(fill, underline=None, outline=None):
        scale, size = 3, (40, 46)
        im = Image.new('RGBA', (size[0]*scale, size[1]*scale), fill)
        draw = ImageDraw.Draw(im)
        if outline:
            draw.rounded_rectangle((scale, 6*scale, (size[0]-1)*scale, (size[1]-7)*scale), radius=3*scale,
                                   outline=outline, width=scale)
        if underline:
            draw.rectangle((6*scale, (size[1]-3)*scale, (size[0]-6)*scale, size[1]*scale), fill=underline)
        photo = ImageTk.PhotoImage(im.resize(size, Image.Resampling.LANCZOS), master=root)
        images.append(photo)
        return photo

    element('Studio.nav', tab(PANEL), ('pressed', tab(PRESSED)), ('focus', tab(PANEL, outline=ACCENT)),
            ('active', tab(HOVER)), border=8)
    element('Studio.navactive', tab(PANEL, ACCENT), ('focus', tab(PANEL, ACCENT, ACCENT)), border=8)
    for name, background, color in (('Nav.TButton', 'Studio.nav', MUTED), ('NavActive.TButton', 'Studio.navactive', INK)):
        style.layout(name, [(background, {'sticky': 'nsew', 'children': [
            ('Button.padding', {'sticky': 'nsew', 'children': [('Button.label', {'sticky': 'nsew'})]})]})])
        style.configure(name, padding=(13, 13), borderwidth=0, anchor='center', background=PANEL,
                        foreground=color, font=font(11, 'bold'))
        style.map(name, foreground=[('active', INK)], background=[('!disabled', PANEL)])
    # Card tabs choose the charted reading; the current one carries the accent stripe.
    element('Studio.cardtab', surface(PANEL, BORDER), ('disabled', disabled), ('pressed', surface(PRESSED, ACCENT)),
            ('focus', surface(PANEL, ACCENT)), ('active', surface(HOVER, MUTED)))
    element('Studio.cardtabactive', surface(FIELD, ACCENT, stripe=True), ('focus', surface(FIELD, INK, stripe=True)))
    for name, background, color in (('Tab.TButton', 'Studio.cardtab', MUTED), ('TabActive.TButton', 'Studio.cardtabactive', INK)):
        style.layout(name, [(background, {'sticky': 'nsew', 'children': [
            ('Button.padding', {'sticky': 'nsew', 'children': [('Button.label', {'sticky': 'nsew'})]})]})])
        style.configure(name, padding=(11, 7), borderwidth=0, anchor='center', background=BACKGROUND,
                        foreground=color, font=font(9, 'bold'))
        style.map(name, foreground=[('disabled', DISABLED), ('active', INK)], background=[('!disabled', BACKGROUND)])
    element('Studio.field', surface(FIELD, BORDER), ('disabled', disabled),
            ('invalid', surface(FIELD, DANGER)), ('focus', surface(FIELD, ACCENT)),
            ('active', surface(FIELD, MUTED)))
    style.layout('TEntry', [('Studio.field', {'sticky': 'nsew', 'children': [
        ('Entry.padding', {'sticky': 'nsew', 'children': [('Entry.textarea', {'sticky': 'nsew'})]})]})])
    style.configure('TEntry', padding=(9, 6), fieldbackground=FIELD, insertcolor=INK)
    style.map('TEntry', foreground=[('disabled', DISABLED)], fieldbackground=[('disabled', PANEL)])
    arrow = Image.new('RGBA', (16*3, 16*3))
    ImageDraw.Draw(arrow).line([(4*3, 6*3), (8*3, 10*3), (12*3, 6*3)], fill=MUTED, width=4)
    arrow = ImageTk.PhotoImage(arrow.resize((16, 16), Image.Resampling.LANCZOS), master=root)
    images.append(arrow)
    style.element_create('Studio.arrow', 'image', arrow)
    style.layout('TCombobox', [('Studio.field', {'sticky': 'nsew', 'children': [
        ('Combobox.padding', {'sticky': 'nsew', 'children': [
            ('Studio.arrow', {'side': 'right', 'sticky': ''}),
            ('Combobox.textarea', {'sticky': 'nsew'})]})]})])
    style.configure('TCombobox', padding=(9, 6), arrowsize=16, fieldbackground=FIELD)
    style.map('TCombobox', fieldbackground=[('disabled', PANEL), ('readonly', FIELD)],
              foreground=[('disabled', DISABLED), ('readonly', INK)],
              selectbackground=[('readonly', FIELD)], selectforeground=[('readonly', INK)])
    style.configure('TSpinbox', padding=(8, 6), fieldbackground=FIELD, arrowcolor=MUTED)
    style.map('TSpinbox', bordercolor=[('focus', ACCENT)], foreground=[('disabled', DISABLED)])
    style.configure('TMenubutton', background=FIELD, foreground=INK, arrowcolor=MUTED,
                    padding=(9, 6), borderwidth=1, bordercolor=BORDER)
    style.map('TMenubutton', background=[('pressed', PRESSED), ('active', HOVER)],
              foreground=[('disabled', DISABLED)], bordercolor=[('focus', ACCENT)])
    element('Studio.tab', surface(PANEL, BORDER), ('selected', surface(FIELD, ACCENT, stripe=True)),
            ('focus', surface(PANEL, ACCENT)), ('active', surface(HOVER, MUTED)))
    style.layout('TNotebook.Tab', [('Studio.tab', {'sticky': 'nsew', 'children': [
        ('Notebook.padding', {'sticky': 'nsew', 'children': [('Notebook.label', {'sticky': 'nsew'})]})]})])
    style.configure('TNotebook', borderwidth=0, tabmargins=(0, 0, 0, 0), background=BACKGROUND)
    style.configure('TNotebook.Tab', padding=(15, 8), foreground=MUTED, background=PANEL)
    style.map('TNotebook.Tab', foreground=[('disabled', DISABLED), ('selected', INK), ('focus', ACCENT)])
    for name in ('TCheckbutton', 'TRadiobutton'):
        style.configure(name, background=BACKGROUND, foreground=INK, padding=(2, 4),
                        indicatorbackground=FIELD, indicatorforeground=INK, indicatorsize=15,
                        indicatormargin=(0, 0, 8, 0), bordercolor=BORDER)
        style.map(name, background=[('active', PANEL)], foreground=[('disabled', DISABLED)],
                  indicatorbackground=[('disabled', PANEL), ('selected', ACCENT), ('!selected', FIELD)],
                  bordercolor=[('focus', ACCENT), ('active', ACCENT)])
    style.configure('TScale', background=MUTED, troughcolor=FIELD, bordercolor=BORDER,
                    lightcolor=MUTED, darkcolor=MUTED, sliderlength=18, sliderthickness=10)
    style.map('TScale', background=[('disabled', BORDER), ('active', ACCENT)],
              bordercolor=[('focus', ACCENT)])
    style.configure('Panel.TCheckbutton', background=PANEL)
    style.map('Panel.TCheckbutton', background=[('active', HOVER)])
    for name in ('TFrame', 'TLabel'):
        style.configure(name, background=BACKGROUND)
    for name in ('Panel.TFrame', 'Toolbar.TFrame'):
        style.configure(name, background=PANEL)
    style.configure('Card.TFrame', background=PANEL, borderwidth=1, relief='solid')
    style.configure('TLabelframe', background=BACKGROUND, borderwidth=1, relief='solid', bordercolor=BORDER)
    style.configure('TLabelframe.Label', background=BACKGROUND, foreground=MUTED, font=font(9, 'bold'))
    style.configure('Title.TLabel', font=font(TYPE_SIZE['title'], 'bold'), foreground=INK)
    style.configure('Hero.TLabel', font=font(TYPE_SIZE['hero'], 'bold'), foreground=INK)
    style.configure('Muted.TLabel', foreground=MUTED)
    style.configure('Hint.TLabel', background=FIELD, foreground=MUTED)
    style.map('Hint.TLabel', foreground=[('disabled', DISABLED)], background=[('disabled', PANEL)])  # as its TEntry
    style.configure('Section.TLabel', font=font(TYPE_SIZE['section'], 'bold'), foreground=MUTED)
    for base, color, size in (('', INK, 10), ('Muted.', MUTED, 10), ('Title.', INK, 17), ('Section.', MUTED, 9)):
        for name in {f'{base}Panel.TLabel', f'Panel.{base}TLabel'}:
            style.configure(name, background=PANEL, foreground=color,
                            font=font(size, 'bold' if base in ('Title.', 'Section.') else 'normal'))
    for name, color in (('Warning.TLabel', WARNING), ('Error.TLabel', DANGER), ('Success.TLabel', SUCCESS)):
        style.configure(name, foreground=color)
    style.configure('Treeview', background=FIELD, fieldbackground=FIELD,
                    foreground=INK, borderwidth=1, relief='solid', bordercolor=BORDER)
    style.map('Treeview', background=[('selected', SELECTED)], foreground=[('selected', INK)],
              bordercolor=[('focus', ACCENT)])
    style.configure('Treeview.Heading', padding=(9, 8), relief='flat', background=PANEL,
                    foreground=MUTED, font=font(9, 'bold'), borderwidth=1)
    style.map('Treeview.Heading', background=[('active', HOVER)], foreground=[('active', INK)])
    style.configure('TSeparator', background=BORDER)
    style.configure('TScrollbar', background=BORDER, troughcolor=FIELD, arrowcolor=MUTED,
                    borderwidth=0, arrowsize=12, relief='flat')
    style.map('TScrollbar', background=[('active', MUTED), ('pressed', ACCENT)], arrowcolor=[('disabled', BORDER)])
    element('Studio.trough', surface(FIELD, BORDER, (18, 8), 2), border=3)
    element('Studio.pbar', surface(ACCENT, ACCENT, (18, 8), 2), border=3)
    style.layout('Horizontal.TProgressbar', [('Studio.trough', {'sticky': 'nsew', 'children': [
        ('Studio.pbar', {'side': 'left', 'sticky': 'ns'})]})])
    style.configure('Horizontal.TProgressbar', borderwidth=0, thickness=8)
    return images


def _configure_defaults(root):
    # Options affect widgets created after this switch, including native Tk
    # file dialogs. Existing widgets are updated separately without rebuilding.
    options = {'background': PANEL, 'foreground': INK, 'activeBackground': HOVER,
               'activeForeground': INK, 'disabledForeground': DISABLED,
               'selectBackground': SELECTED, 'selectForeground': INK,
               'highlightBackground': BORDER, 'highlightColor': ACCENT,
               'insertBackground': INK, 'troughColor': FIELD}
    for option, value in options.items():
        root.option_add('*'+option, value)
    for klass in ('Text', 'Entry', 'Listbox', 'Spinbox'):
        root.option_add(f'*{klass}.background', FIELD)
        root.option_add(f'*{klass}.selectBackground', SELECTED)
        root.option_add(f'*{klass}.selectForeground', INK)
    root.option_add('*TCombobox*Listbox.background', FIELD)
    root.option_add('*TCombobox*Listbox.foreground', INK)
    root.option_add('*TCombobox*Listbox.selectBackground', SELECTED)
    root.option_add('*TCombobox*Listbox.selectForeground', INK)
    root.option_add('*Menu.tearOff', False)
    root.configure(background=BACKGROUND)


def make_root():
    """Create the Tk root drawn one-to-one in screen pixels on every platform.

    Windows otherwise stretches the whole window by the display scale (1.75× larger and
    blurred at 175 %), because the process is not DPI-aware. The layout is sized in
    pixels, so text also stays at 96 DPI instead of growing out of its controls.
    """
    if sys.platform != 'win32':
        return tk.Tk()
    import ctypes
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per monitor, version 2
    except (AttributeError, OSError):
        pass  # Before Windows 10 1703: Windows keeps stretching the window.
    root = tk.Tk()
    root.tk.call('tk', 'scaling', 96 / 72)
    return root


def register_theme_callback(widget, callback):
    """Register an in-place repaint for a widget that owns non-Tk rendering.

    The callback receives no arguments and runs once after each actual palette
    change. Destroyed widgets disappear with their normal Tk widget lifecycle.
    """
    widget._studio_theme_callback = callback


def _retheme_widgets(root, old, new):
    replacements = {old[key].lower(): new[key] for key in old if key in new}
    colors = ('background', 'foreground', 'activebackground', 'activeforeground',
              'disabledforeground', 'selectbackground', 'selectforeground',
              'highlightbackground', 'highlightcolor', 'insertbackground',
              'troughcolor', 'selectcolor', 'readonlybackground', 'disabledbackground')
    callbacks = []

    def walk(widget):
        for option in colors:
            try:
                value = str(widget.cget(option)).lower()
                if value in replacements:
                    widget.configure(**{option: replacements[value]})
            except tk.TclError:
                pass  # ttk widgets intentionally do not expose all Tk options.
        if isinstance(widget, tk.Text):
            for tag in widget.tag_names():
                for option in ('foreground', 'background'):
                    value = str(widget.tag_cget(tag, option)).lower()
                    if value in replacements:
                        widget.tag_configure(tag, **{option: replacements[value]})
        elif isinstance(widget, ttk.Treeview):
            for tag in widget.tk.call(widget, 'tag', 'names'):
                for option in ('foreground', 'background'):
                    value = str(widget.tag_configure(tag, option)).lower()
                    if value in replacements:
                        widget.tag_configure(tag, **{option: replacements[value]})
        elif isinstance(widget, tk.Canvas):
            for item in widget.find_all():
                for option in ('fill', 'outline'):
                    try:
                        value = str(widget.itemcget(item, option)).lower()
                        if value in replacements:
                            widget.itemconfigure(item, **{option: replacements[value]})
                    except tk.TclError:
                        pass
        elif isinstance(widget, ttk.Combobox):
            # A previously opened popdown is a Tcl-owned window, not a Python
            # child. Preserve its selection and scroll position while recoloring.
            popup = str(widget) + '.popdown.f.l'
            if widget.tk.call('winfo', 'exists', popup):
                widget.tk.call(popup, 'configure', '-background', FIELD, '-foreground', INK,
                               '-selectbackground', SELECTED, '-selectforeground', INK)
        callback = getattr(widget, '_studio_theme_callback', None)
        if callback is not None:
            callbacks.append(callback)
        for child in widget.winfo_children():
            walk(child)

    walk(root)
    for callback in callbacks:
        callback()


def apply_theme(root, mode=None):
    """Apply dark/light colors in place, preserving documents and connections.

    Omitting mode preserves an existing window's choice. Each interpreter caches
    only two image-backed ttk themes, so repeated toggles do not leak images.
    PDF palettes and Matplotlib global settings are intentionally untouched.
    """
    root = root._root()
    previous = getattr(root, '_studio_theme_mode', None)
    if previous is None:
        _apply_fonts(root)
    mode = mode or previous or 'dark'
    if mode not in PALETTES:
        raise ValueError('Choose dark or light appearance.')
    style = ttk.Style(root)
    _select_palette(mode)
    if previous == mode:
        return style
    themes = getattr(root, '_studio_themes', {})
    name = 'studio-' + mode
    if mode not in themes:
        style.theme_create(name, parent='clam')
        style.theme_use(name)
        themes[mode] = _build_theme(root, style)
    else:
        style.theme_use(name)
    # Style options belong to one ttk theme, so the other palette gets the current text size here.
    style.configure('Treeview', rowheight=_row_height(root))
    root._studio_themes = themes
    root._studio_theme_images = themes[mode]
    root._studio_theme_mode = mode
    root._studio_theme_applied = True
    _configure_defaults(root)
    if previous is not None:
        _retheme_widgets(root, PALETTES[previous], PALETTES[mode])
    return style


def style_text(widget):
    """Use the same bordered text surface for scripts, details, and messages."""
    widget.configure(background=FIELD, foreground=INK, insertbackground=INK,
                     selectbackground=SELECTED, selectforeground=INK, relief='flat',
                     borderwidth=0, highlightthickness=1, highlightbackground=BORDER,
                     highlightcolor=ACCENT, padx=8, pady=8)
    # ScrolledText owns a classic Tk frame/scrollbar outside the Text widget.
    if hasattr(widget, 'frame'):
        widget.frame.configure(background=FIELD)
        widget.vbar.configure(background=BORDER, troughcolor=FIELD, activebackground=MUTED,
                              highlightbackground=BORDER, borderwidth=0)
    return widget


def style_tree(tree):
    tree.tag_configure('odd', background=FIELD)
    tree.tag_configure('even', background=PANEL)
    tree.tag_configure('group', background=SELECTED, foreground=INK, font=font(10, 'bold'))
    tree.tag_configure('unavailable', foreground=MUTED)
    return tree


def style_toolbar(toolbar):
    """Style Matplotlib's classic widgets without replacing its interactions."""
    toolbar.configure(background=PANEL, borderwidth=0, highlightthickness=0)
    for widget in toolbar.winfo_children():
        try:
            widget.configure(background=PANEL)
            if isinstance(widget, (tk.Button, tk.Checkbutton)):
                widget.configure(foreground=MUTED, activebackground=HOVER, activeforeground=INK,
                                 disabledforeground=DISABLED, relief='flat', borderwidth=0,
                                 highlightthickness=1, highlightbackground=PANEL,
                                 highlightcolor=ACCENT, takefocus=True)
                if isinstance(widget, tk.Checkbutton):
                    widget.configure(selectcolor=SELECTED)
                if hasattr(widget, '_image_file'):
                    toolbar._set_image_for_button(widget)
            elif isinstance(widget, tk.Label):
                widget.configure(foreground=MUTED)
        except tk.TclError:
            pass
    if not hasattr(toolbar, '_studio_subplots_original'):
        toolbar._studio_subplots_original = toolbar.configure_subplots

        def configure_subplots(*args):
            tool = toolbar._studio_subplots_original(*args)
            _style_subplot_tool(tool)
            return tool

        toolbar.configure_subplots = configure_subplots
        subplot_button = getattr(toolbar, '_buttons', {}).get('Subplots')
        if subplot_button is not None:
            subplot_button.configure(command=configure_subplots)
    tool = getattr(toolbar, 'subplot_tool', None)
    if tool is not None:
        window = getattr(tool.figure.canvas.manager, 'window', None)
        try:
            if window is not None and window.winfo_exists():
                _style_subplot_tool(tool)
        except tk.TclError:
            pass  # Matplotlib retains the tool object after its window closes.
    register_theme_callback(toolbar, lambda: style_toolbar(toolbar))
    return toolbar


def _style_subplot_tool(tool):
    """Restyle this one Matplotlib tool without changing global PDF rcParams."""
    from matplotlib.text import Text
    figure = tool.figure
    figure.set_facecolor(BACKGROUND)
    for axes in figure.axes:
        axes.set_facecolor(PANEL)
        for spine in axes.spines.values():
            spine.set_edgecolor(BORDER)
    for text in figure.findobj(match=Text):
        text.set_color(INK)
    for name in ('left', 'bottom', 'right', 'top', 'wspace', 'hspace'):
        slider = getattr(tool, 'slider'+name)
        slider.track.set_facecolor(FIELD)
        slider.poly.set_facecolor(ACCENT)
    tool.buttonreset.color = FIELD
    tool.buttonreset.hovercolor = HOVER
    tool.buttonreset.ax.set_facecolor(FIELD)
    tool.buttonreset.label.set_color(INK)
    window = getattr(figure.canvas.manager, 'window', None)
    if window is not None:
        window.configure(background=BACKGROUND)
        register_theme_callback(window, lambda: _style_subplot_tool(tool))
    figure.canvas.draw_idle()


def status_color(text):
    """Shared semantic status colors; wording remains the source of state."""
    value = str(text).lower()
    if any(word in value for word in ('failed', 'failure', 'error', 'could not', 'rejected')):
        return DANGER
    if any(word in value for word in ('stale', 'slow link', 'reconnecting', 'cancel', 'warning', 'unavailable')):
        return WARNING
    if any(word in value for word in ('loading', 'finding', 'fetching', 'exporting', 'connecting')):
        return ACCENT
    return MUTED


def flow(frame, gap=6):
    """Place a frame's children left to right, wrapping onto new rows as its width changes.

    Call the returned function after adding or removing children, or after setting a
    child's ``flow_hidden`` attribute to hide it; it re-arranges once Tk is idle.
    """
    def arrange(event=None):
        width = event.width if event is not None else frame.winfo_width()
        x = y = row_height = 0
        for child in frame.winfo_children():
            if getattr(child, 'flow_hidden', False):
                child.place_forget()
                continue
            need, height = child.winfo_reqwidth(), child.winfo_reqheight()
            if x and x + need > width:
                x, y, row_height = 0, y + row_height + gap, 0
            child.place(x=x, y=y)
            x += need + gap
            row_height = max(row_height, height)
        if int(frame.cget('height')) != y + row_height:
            frame.configure(height=y + row_height)
    pending = []

    def run():
        pending.clear()
        arrange()

    def schedule():
        if not pending:
            pending.append(frame.after_idle(run))

    def cancel(event):
        # A queued call to a destroyed frame would fail as an unknown Tcl command.
        if event.widget is frame and pending:
            frame.after_cancel(pending.pop())

    frame.bind('<Configure>', lambda event: arrange(event) if event.widget is frame else None, add='+')
    frame.bind('<Destroy>', cancel, add='+')
    schedule()
    return schedule


class ScrollableFrame(ttk.Frame):
    """A vertically scrolling native form that keeps keyboard focus visible.

    Add children to ``content``. The inner frame follows the viewport width;
    there is no horizontal scroll range. Wheel bindings are local to this form,
    and controls with their own scrolling retain their normal wheel behavior.
    """
    def __init__(self, parent, *, style='TFrame', padding=0, **kwargs):
        super().__init__(parent, style=style, **kwargs)
        background = ttk.Style(self).lookup(style, 'background') or BACKGROUND
        self.canvas = tk.Canvas(self, background=background, borderwidth=0,
                                highlightthickness=0, width=1, height=1, takefocus=False)
        self.scrollbar = ttk.Scrollbar(self, orient='vertical', command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self._scroll_changed)
        self.canvas.grid(row=0, column=0, sticky='nsew')
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.content = ttk.Frame(self.canvas, style=style, padding=padding)
        # Pin the initial window size until the viewport receives its Configure
        # event. Natural-size wrapping can otherwise oscillate before Tk maps
        # the root, starving geometry negotiation and even timer callbacks.
        self._window = self.canvas.create_window(0, 0, anchor='nw', window=self.content, width=1, height=1)
        self._bound = set()
        self._pending = None
        self._destroying = False
        self.canvas.bind('<Configure>', self._resize)
        self.content.bind('<Configure>', self._content_changed)
        for event in ('<MouseWheel>', '<Button-4>', '<Button-5>'):
            self.canvas.bind(event, self._wheel, add='+')

    def _scroll_changed(self, first, last):
        self.scrollbar.set(first, last)
        needed = float(first) > .0001 or float(last) < .9999
        if needed and not self.scrollbar.winfo_manager():
            self.scrollbar.grid(row=0, column=1, sticky='ns')
        elif not needed and self.scrollbar.winfo_manager():
            self.scrollbar.grid_remove()

    def _resize(self, event):
        self.canvas.itemconfigure(self._window, width=event.width,
                                  height=max(event.height, self.content.winfo_reqheight()))
        self.canvas.configure(scrollregion=self.canvas.bbox('all'))

    def _content_changed(self, _event=None):
        self.canvas.itemconfigure(self._window, height=max(self.canvas.winfo_height(),
                                                          self.content.winfo_reqheight()))
        self.canvas.configure(scrollregion=self.canvas.bbox('all'))
        self._bind_children(self.content)

    def _bind_children(self, widget):
        if str(widget) not in self._bound:
            self._bound.add(str(widget))
            widget.bind('<FocusIn>', lambda event: self.reveal(event.widget), add='+')
            for event in ('<Configure>', '<Destroy>', '<Map>', '<Unmap>'):
                widget.bind(event, self._schedule_content, add='+')
            # Text, data tables, selectors and sliders have their own gestures.
            if not isinstance(widget, (tk.Text, tk.Listbox, ttk.Treeview, ttk.Combobox,
                                       ttk.Spinbox, ttk.Scale, tk.Scale, ttk.Scrollbar)):
                for event in ('<MouseWheel>', '<Button-4>', '<Button-5>'):
                    widget.bind(event, self._wheel, add='+')
        for child in widget.winfo_children():
            self._bind_children(child)

    def _schedule_content(self, _event=None):
        if not self._destroying and self._pending is None:
            self._pending = self.after_idle(self._update_content)

    def _update_content(self):
        self._pending = None
        if not self._destroying:
            self._content_changed()

    def destroy(self):
        self._destroying = True
        if self._pending is not None:
            self.after_cancel(self._pending)
            self._pending = None
        super().destroy()

    def _wheel(self, event):
        if not self.scrollbar.winfo_manager():
            return None
        if getattr(event, 'num', None) in (4, 5):
            units = -3 if event.num == 4 else 3
        else:
            delta = getattr(event, 'delta', 0)
            if not delta:
                return None
            units = int(-delta / 120) or (-1 if delta > 0 else 1)
        self.canvas.yview_scroll(units, 'units')
        return 'break'

    def reveal(self, widget):
        """Scroll the focused descendant fully into view, without taking focus."""
        if not widget.winfo_ismapped():
            return
        y = widget.winfo_rooty() - self.content.winfo_rooty()
        bottom = y + widget.winfo_height()
        top = self.canvas.canvasy(0)
        height = self.canvas.winfo_height()
        total = max(1, self.content.winfo_height())
        if y < top:
            self.canvas.yview_moveto(max(0, y-4) / total)
        elif bottom > top + height:
            self.canvas.yview_moveto((bottom-height+4) / total)
