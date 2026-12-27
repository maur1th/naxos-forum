import datetime
from unittest import mock

from django.core.cache import cache
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from .forms import UpdateUserForm
from .models import ForumUser, birthdays_today

DATE = datetime.date


@override_settings(CACHES={'default': {
    'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
    'LOCATION': 'test-birthdays'}})
class BirthdayTests(TestCase):

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.set_today(DATE(2026, 5, 17))
        self.reader = ForumUser.objects.create_user('reader', 'r@test.com')

    def set_today(self, date):
        patcher = mock.patch.object(
            timezone, 'localdate', return_value=date)
        patcher.start()
        self.addCleanup(patcher.stop)

    def member(self, name, birthday, visible=True, **kwargs):
        return ForumUser.objects.create_user(
            name, f'{name}@test.com', birthday=birthday,
            birthdayVisible=visible, **kwargs)

    def names(self):
        return list(birthdays_today().values())

    def test_only_visible_birthdays_of_active_members_today(self):
        self.member('zoe', '05-17')
        self.member('Adam', '05-17')
        self.member('hidden', '05-17', visible=False)
        self.member('gone', '05-17', is_active=False)
        self.member('other_day', '05-18')
        self.member('other_month', '06-17')
        self.member('unset', '')
        self.assertEqual(self.names(), ['Adam', 'zoe'])

    def test_29_february(self):
        self.member('leap', '02-29')
        self.member('eve', '02-28')
        for today, expected in (
                (DATE(2026, 2, 28), ['eve', 'leap']),
                (DATE(2026, 3, 1), []),
                (DATE(2028, 2, 28), ['eve']),
                (DATE(2028, 2, 29), ['leap'])):
            with self.subTest(today=today):
                self.set_today(today)
                self.assertEqual(self.names(), expected)

    def test_cached_until_the_next_day(self):
        self.member('zoe', '05-18')
        self.assertEqual(self.names(), [])
        with self.assertNumQueries(0):  # An empty list is cached too
            self.assertEqual(self.names(), [])
        self.set_today(DATE(2026, 5, 18))
        self.assertEqual(self.names(), ['zoe'])

    def test_list_follows_member_changes(self):
        zoe = self.member('zoe', '')
        for changes, expected in (
                ({'birthday': '05-17'}, ['zoe']),
                ({'username': 'Zoe2'}, ['Zoe2']),
                ({'birthdayVisible': False}, []),
                ({'birthdayVisible': True}, ['Zoe2']),
                ({'is_active': False}, []),
                ({'is_active': True}, ['Zoe2']),
                ({'birthday': ''}, [])):
            with self.subTest(changes=changes):
                self.names()  # Fill the cache
                for field, value in changes.items():
                    setattr(zoe, field, value)
                zoe.save()
                self.assertEqual(self.names(), expected)
        with self.assertNumQueries(0):
            self.names()

        zoe.birthday = '05-17'
        zoe.save()
        self.assertEqual(self.names(), ['Zoe2'])
        zoe.delete()
        self.assertEqual(self.names(), [])

    def test_navbar(self):
        url = reverse('user:password')
        self.client.force_login(self.reader)
        self.assertNotContains(self.client.get(url), 'id="birthdays"')
        zoe = self.member('zoe', '05-17')
        self.member('adam', '05-17')
        response = self.client.get(url)
        self.assertContains(response, '<span class="badge">2</span>')
        self.assertContains(
            response, '<a href="{}">zoe</a>'.format(
                reverse('pm:new_conv', args=[zoe.pk])))
        with CaptureQueriesContext(connection) as ctx:
            self.client.get(url)
        self.assertFalse([q for q in ctx if 'birthday" IN' in q['sql']])

    def test_members_list_shows_visible_birthdays(self):
        self.member('zoe', '05-01')
        self.member('leap', '02-29', is_active=False)
        self.member('hidden', '08-23', visible=False)
        self.member('unset', '')
        self.client.force_login(self.reader)
        response = self.client.get(reverse('user:members'))
        self.assertContains(response, '1 mai')
        self.assertContains(response, '29 février')
        self.assertNotContains(response, '23 août')
        self.assertNotContains(response, 'None')

    def test_visitors_see_nothing(self):
        self.member('zoe', '05-17')
        self.assertNotContains(
            self.client.get(reverse('user:login')), 'zoe')

    def test_profile_sets_and_clears_birthday(self):
        self.client.force_login(self.reader)
        url = reverse('user:profile')
        self.assertFalse(self.reader.birthdayVisible)

        self.client.post(url, {
            'email': 'r@test.com', 'birthday_0': '17', 'birthday_1': '05',
            'birthdayVisible': 'on'})
        self.reader.refresh_from_db()
        self.assertEqual(self.reader.birthday, '05-17')
        self.assertTrue(self.reader.birthdayVisible)
        field = str(self.client.get(url).context['form']['birthday'])
        self.assertInHTML('<option value="17" selected>17</option>', field)
        self.assertInHTML('<option value="05" selected>mai</option>', field)

        self.client.post(url, {
            'email': 'r@test.com', 'birthday_0': '', 'birthday_1': ''})
        self.reader.refresh_from_db()
        self.assertEqual(self.reader.birthday, '')
        self.assertFalse(self.reader.birthdayVisible)

    def test_invalid_birthdays_are_rejected(self):
        for day, month, valid in (
                ('29', '02', True), ('30', '02', False), ('31', '04', False),
                ('17', '', False), ('', '05', False), ('32', '01', False)):
            with self.subTest(day=day, month=month):
                form = UpdateUserForm(
                    data={'email': 'r@test.com', 'birthday_0': day,
                          'birthday_1': month},
                    instance=self.reader, user=self.reader)
                self.assertEqual(form.is_valid(), valid)
                self.assertEqual('birthday' in form.errors, not valid)
