"""Filters incidents and counts them into a bounded, zero-filled number of time bins."""
from collections import Counter
from datetime import date, timedelta
from itertools import accumulate

MAX_BINS = 366
MAX_SERIES = 18
OTHER = 'Other series'
ALL_SOURCES, ALL_CODES, ALL_INCIDENTS = 'All sources', 'All codes', 'All incidents'


def select_events(events, joint=ALL_SOURCES, code=ALL_CODES, category=ALL_INCIDENTS, start='', end=''):
    for value in filter(None, (start, end)):
        try:
            valid = date.fromisoformat(value).isoformat() == value
        except ValueError:
            valid = False
        if not valid:
            raise ValueError('Use dates in YYYY-MM-DD format.')
    if start and end and start > end:
        raise ValueError('Start date must be on or before end date.')
    return [event for event in events
            if joint in (ALL_SOURCES, event['joint']) and code in (ALL_CODES, event['code'])
            and category in (ALL_INCIDENTS, event['category'])
            and (not start or event['date'] >= start) and (not end or event['date'] <= end)]


def chart_series(events, period='Day', start='', end='', split_code=False, aggregate=False):
    """(bin start dates, {series name: counts}, description of the bins). ``aggregate`` makes each a running total."""
    if not events:
        return [], {}, period
    first = date.fromisoformat(start or min(event['date'] for event in events))
    last = date.fromisoformat(end or max(event['date'] for event in events))
    labels, bin_of, description = (_month_bins if period == 'Month' else _day_bins)(first, last, period)
    counts = Counter((bin_of(date.fromisoformat(event['date'])),
                      event['joint'] + (f' · {event["code"]}' if split_code else '')) for event in events)
    series = _bounded_series(counts, len(labels))
    if aggregate:
        series = {name: list(accumulate(values)) for name, values in series.items()}
    return labels, series, description


def _month_bins(first, last, _period):
    start = first.year * 12 + first.month - 1
    months = last.year * 12 + last.month - start
    step = -(-months // MAX_BINS)
    labels = [date(month // 12, month % 12 + 1, 1) for month in range(start, start + months, step)]
    return (labels, lambda day: (day.year * 12 + day.month - 1 - start) // step,
            'Calendar months' if step == 1 else f'{step}-month bins')


def _day_bins(first, last, period):
    unit = 7 if period == 'Week' else 1
    if period == 'Week':
        first -= timedelta(days=first.weekday())
    span = (last - first).days + 1
    step = unit * -(-span // (MAX_BINS * unit))
    labels = [first + timedelta(days=offset) for offset in range(0, span, step)]
    return (labels, lambda day: (day - first).days // step,
            'Calendar weeks · Monday' if period == 'Week' and step == 7 else f'{step}-day bins')


def _bounded_series(counts, length):
    """Keep every incident, but combine a long tail of series into one labelled series."""
    totals = Counter()
    for (_, name), count in counts.items():
        totals[name] += count
    names = sorted(totals)
    if len(names) > MAX_SERIES:
        keep = {name for name, _ in totals.most_common(MAX_SERIES - 1)}
        reduced = Counter()
        for (index, name), count in counts.items():
            reduced[index, name if name in keep else OTHER] += count
        counts, names = reduced, [*sorted(keep), OTHER]
    return {name: [counts[index, name] for index in range(length)] for name in names}
