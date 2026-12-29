import unittest

from armchair.desktop.kit.theme import PALETTES
from tests.spec import proves


def contrast(first, second):
    def luminance(color):
        channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
        red, green, blue = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in channels]
        return .2126 * red + .7152 * green + .0722 * blue
    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + .05) / (dark + .05)


class ThemeTests(unittest.TestCase):
    @proves('NFR-11')
    def test_text_is_readable_in_both_themes(self):
        for mode, colors in PALETTES.items():
            for text in ('INK', 'MUTED', 'ACCENT', 'TARGET', 'WARNING', 'DANGER'):
                for surface in ('BACKGROUND', 'PANEL', 'FIELD'):
                    with self.subTest(mode=mode, text=text, surface=surface):
                        self.assertGreaterEqual(contrast(colors[text], colors[surface]), 4.5)
