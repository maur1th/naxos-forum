"""Aggregates behind the public funding page. Never exposes labels: they
contain donors' names."""
from datetime import date

from django.utils import timezone

# The AWS reservation is paid upfront for three years
RESERVATION_MONTHS = 36
INCOME_CATEGORIES = ('Dons directs', 'Patreon')
EXPENSE_CATEGORIES = ('Hébergement (AWS)', 'Nom de domaine', 'Autres dépenses')


def category(record):
    label = record.label.lower()
    if record.amount >= 0:
        return 'Patreon' if 'patreon' in label else 'Dons directs'
    if 'aws' in label:
        return 'Hébergement (AWS)'
    if 'domaine' in label or 'ovh' in label:
        return 'Nom de domaine'
    return 'Autres dépenses'


def spread(paid_on, amount, months):
    """Equal shares of an upfront payment, one per month from its own month."""
    start = paid_on.year * 12 + paid_on.month - 1
    for index in range(start, start + months):
        year, month = divmod(index, 12)
        yield date(year, month + 1, 1), amount / months


def _add(bucket, amount):
    bucket['income' if amount >= 0 else 'expense'] += abs(amount)


def summarize(records, today=None, amortize=False):
    """Totals by month, quarter, year and category, up to the current month.

    With amortize, the server reservation counts month by month instead of
    when it was paid; the part still to come is returned as 'prepaid'."""
    today = today or timezone.localdate()
    dated, prepaid = [], 0
    for record in records:
        paid_on = timezone.localtime(record.date).date()
        name = category(record)
        label = record.label.lower()
        if amortize and record.amount < 0 and (
                'reservation' in label or 'réservation' in label):
            for day, share in spread(paid_on, record.amount, RESERVATION_MONTHS):
                if (day.year, day.month) <= (today.year, today.month):
                    dated.append((day, share, name))
                else:
                    prepaid -= share
        else:
            dated.append((paid_on, record.amount, name))
    dated.sort()
    if not dated:
        return None

    # Every month is listed, even without any record, to keep the time axis true
    first, last = dated[0][0], max(dated[-1][0], today)
    months = {}
    for index in range(first.year * 12 + first.month - 1,
                       last.year * 12 + last.month):
        year, month = divmod(index, 12)
        months[year, month + 1] = {'income': 0, 'expense': 0}
    years = sorted({year for year, _ in months})
    categories = {name: dict.fromkeys(years, 0)
                  for name in INCOME_CATEGORIES + EXPENSE_CATEGORIES}
    for day, amount, name in dated:
        _add(months[day.year, day.month], amount)
        categories[name][day.year] += abs(amount)

    balance = 0
    month_rows, quarters = [], {}
    for (year, month), row in months.items():
        balance += row['income'] - row['expense']
        month_rows.append({
            'label': f'{month:02d}/{year}', 'income': round(row['income'], 2),
            'expense': round(row['expense'], 2), 'balance': round(balance, 2)})
        quarter = quarters.setdefault(
            f'T{(month + 2) // 3} {year}', {'income': 0, 'expense': 0})
        quarter['income'] += row['income']
        quarter['expense'] += row['expense']

    def rows(names):
        return [{'name': name, 'years': list(categories[name].values()),
                 'total': sum(categories[name].values())}
                for name in names if any(categories[name].values())]

    def totals(names):
        by_year = [sum(categories[name][year] for name in names)
                   for year in years]
        return {'years': by_year, 'total': sum(by_year)}

    income, expense = totals(INCOME_CATEGORIES), totals(EXPENSE_CATEGORIES)
    recent = month_rows[-12:]
    monthly_cost = sum(row['expense'] for row in recent) / len(recent)
    return {
        'years': years,
        'income_rows': rows(INCOME_CATEGORIES),
        'expense_rows': rows(EXPENSE_CATEGORIES),
        'income': income,
        'expense': expense,
        'net': {'years': [i - e for i, e in zip(income['years'],
                                                expense['years'])],
                'total': income['total'] - expense['total']},
        'balance': balance,
        'prepaid': prepaid,
        'monthly_cost': monthly_cost,
        'months_left': (int(balance / monthly_cost)
                        if monthly_cost and balance > 0 else 0),
        'months': month_rows,
        'quarters': [{'label': label, 'income': round(q['income'], 2),
                      'expense': round(q['expense'], 2)}
                     for label, q in quarters.items()],
    }
