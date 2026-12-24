import datetime
import os
import re
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from .xmas import is_xmas

STATIC = settings.STATICFILES_DIRS[0]


class XmasPeriodTests(SimpleTestCase):

    def test_bounds(self):
        for month, day, expected in [
                (11, 30, False), (12, 1, True), (12, 31, True),
                (1, 1, True), (1, 6, True), (1, 7, False), (7, 6, False)]:
            with self.subTest(month=month, day=day):
                self.assertIs(
                    is_xmas(datetime.date(2026, month, day)), expected)


class XmasStylesheetTests(SimpleTestCase):

    def test_one_rule_per_xmas_smiley(self):
        with open(os.path.join(STATIC, 'css', 'xmas.css')) as f:
            rules = re.findall(
                r'\[src\$="/img/smileys/(.+?)"\] '
                r'{ content: url\("\.\./img/xmas/smileys/(.+?)"\); }',
                f.read())
        files = os.listdir(os.path.join(STATIC, 'img', 'xmas', 'smileys'))
        self.assertCountEqual(rules, [(name, name) for name in files])


class XmasPageTests(TestCase):

    def get_login_page(self, *date):
        now = datetime.datetime(*date, tzinfo=datetime.timezone.utc)
        with mock.patch.object(timezone, 'now', return_value=now):
            return self.client.get(reverse('user:login'))

    def test_stylesheet_is_loaded_in_season_only(self):
        self.assertContains(self.get_login_page(2026, 12, 24), 'css/xmas.css')
        self.assertNotContains(self.get_login_page(2026, 7, 1), 'css/xmas.css')

    def test_season_starts_at_midnight_in_paris(self):
        self.assertContains(
            self.get_login_page(2026, 11, 30, 23, 30), 'css/xmas.css')
