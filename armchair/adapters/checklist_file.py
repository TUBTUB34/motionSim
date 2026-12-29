"""Checklist files: version 1 JSON to continue later, and CSV to share."""
import json

from armchair.adapters.csv_file import write_csv
from armchair.adapters.files import read_bounded, write_text
from armchair.domain.checklist import record_table, validate_record

MAX_FILE_BYTES = 1024 * 1024


def load_checklist(path):
    data = read_bounded(path, MAX_FILE_BYTES, 'Checklist files must be smaller than 1 MiB.')
    try:
        value = json.loads(data)
    except (ValueError, RecursionError):
        raise ValueError('The selected file is not valid checklist JSON.') from None
    return validate_record(value)


def save_checklist(path, record):
    write_text(path, json.dumps(validate_record(record), ensure_ascii=False, indent=2) + '\n')


def export_checklist_csv(path, record):
    write_csv(path, record_table(record))
