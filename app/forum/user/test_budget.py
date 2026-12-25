from datetime import date, datetime, timezone

from django.test import SimpleTestCase

from forum.models import BudgetRecord
from .budget import summarize


def record(day, amount, label):
    return BudgetRecord(
        date=datetime(*day, 12, tzinfo=timezone.utc), amount=amount, label=label)


class SummarizeTests(SimpleTestCase):

    def setUp(self):
        # Not in date order: records are listed as they were added
        self.summary = summarize([
            record((2025, 2, 3), -6, 'AWS'),
            record((2024, 11, 5), 30, 'someone'),
            record((2024, 12, 1), -12, 'domaine ovh'),
            record((2025, 2, 10), 4, 'patreon 2025'),
            record((2025, 2, 11), -1, 'bill'),
        ], today=date(2025, 4, 15))

    def test_no_records(self):
        self.assertIsNone(summarize([]))

    def test_months_are_continuous_and_balance_accumulates(self):
        self.assertEqual(
            [(m['label'], m['balance']) for m in self.summary['months']],
            [('11/2024', 30), ('12/2024', 18), ('01/2025', 18),
             ('02/2025', 15), ('03/2025', 15), ('04/2025', 15)])

    def test_quarters(self):
        self.assertEqual(self.summary['quarters'], [
            {'label': 'T4 2024', 'income': 30, 'expense': 12},
            {'label': 'T1 2025', 'income': 4, 'expense': 7},
            {'label': 'T2 2025', 'income': 0, 'expense': 0}])

    def test_categories_by_year(self):
        rows = self.summary['income_rows'] + self.summary['expense_rows']
        self.assertEqual({r['name']: r['years'] for r in rows}, {
            'Dons directs': [30, 0], 'Patreon': [0, 4],
            'Hébergement (AWS)': [0, 6], 'Nom de domaine': [12, 0],
            'Autres dépenses': [0, 1]})
        self.assertEqual(self.summary['net'], {'years': [18, -3], 'total': 15})

    def test_months_left(self):
        self.assertAlmostEqual(self.summary['monthly_cost'], 19 / 6)
        self.assertEqual(self.summary['months_left'], 4)

    def test_amortized_reservation(self):
        records = [record((2024, 12, 5), 100, 'someone'),
                   record((2025, 2, 12), -72, 'AWS reservation'),
                   record((2025, 3, 2), -5, 'aws')]
        cash = summarize(records, today=date(2025, 4, 15))
        self.assertEqual([m['expense'] for m in cash['months']],
                         [0, 0, 72, 5, 0])
        self.assertEqual((cash['balance'], cash['prepaid']), (23, 0))

        smooth = summarize(records, today=date(2025, 4, 15), amortize=True)
        self.assertEqual([m['expense'] for m in smooth['months']],
                         [0, 0, 2, 7, 2])
        # Cash in hand plus what is already paid for the 33 months to come
        self.assertEqual((smooth['balance'], smooth['prepaid']), (89, 66))

        ended = summarize(records, today=date(2028, 3, 1), amortize=True)
        self.assertAlmostEqual(ended['balance'], 23)
        self.assertEqual(ended['prepaid'], 0)

    def test_records_use_paris_dates(self):
        summary = summarize([BudgetRecord(
            date=datetime(2024, 12, 31, 23, 30, tzinfo=timezone.utc),
            amount=1, label='x')], today=date(2025, 1, 2))
        self.assertEqual(summary['years'], [2025])
