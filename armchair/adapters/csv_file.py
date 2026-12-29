"""CSV tables that a spreadsheet can open without running anything."""
import csv

from armchair.adapters.files import atomic_file


def _cell(value):
    """Quoting alone does not stop a spreadsheet from treating imported text as a formula."""
    text = str(value)
    unsafe = text.lstrip().startswith(('=', '+', '-', '@')) or text.startswith(('\t', '\r', '\n'))
    return "'" + text if unsafe else text


def write_csv(destination, rows, check=lambda: None):
    """Write ``rows``, header included. The byte order mark lets Excel read accents correctly."""
    with atomic_file(destination, 'w', check=check, encoding='utf-8-sig', newline='') as stream:
        csv.writer(stream).writerows([_cell(value) for value in row] for row in rows)
