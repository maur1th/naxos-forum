from datetime import timedelta

from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.utils import timezone
from django.urls import reverse

from forum.models import BudgetRecord, Category, Thread
from .models import ForumUser


class AnonymousAccessTests(TestCase):
    """Every member-only page sends anonymous visitors to the login form."""

    def test_anonymous_users_are_redirected_to_login(self):
        urls = [
            reverse('user:profile'),
            reverse('user:password'),
            reverse('user:members'),
            reverse('user:top10'),
            reverse('user:budget'),
            reverse('user:new_budget_record'),
            reverse('user:funding'),
            reverse('forum:top'),
            reverse('forum:search'),
            reverse('forum:mentions'),
            reverse('pm:top'),
            reverse('pm:new_conv'),
        ]
        for url in urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertTrue(
                    response['Location'].startswith(reverse('user:login')),
                    response['Location'])


class LogoutTests(TestCase):

    def test_logout_form_in_navbar_logs_out(self):
        member = ForumUser.objects.create_user(
            username='leaver', email='leaver@test.com', password='top_secret')
        client = Client(enforce_csrf_checks=True)
        client.force_login(member)
        logout_url = reverse('user:logout')

        page = client.get(reverse('user:members'))
        self.assertContains(
            page, f'<form id="logout-form" method="post" action="{logout_url}"')
        # Django 5 answers 405 to GET, so no plain link may point there.
        self.assertNotContains(page, f'href="{logout_url}"')

        response = client.post(logout_url, {
            'csrfmiddlewaretoken': client.cookies['csrftoken'].value})
        self.assertRedirects(response, reverse('user:login'))
        self.assertNotIn('_auth_user_id', client.session)


class MemberPagesTests(TestCase):

    def setUp(self):
        self.member = ForumUser.objects.create_user(
            username='member', email='member@test.com', password='top_secret')
        self.client.force_login(self.member)

    def test_member_pages_render(self):
        for name in ('user:profile', 'user:password', 'user:members',
                     'user:top10'):
            with self.subTest(name=name):
                self.assertEqual(
                    self.client.get(reverse(name)).status_code, 200)

    def test_budget_is_restricted(self):
        self.assertEqual(
            self.client.get(reverse('user:budget')).status_code, 403)
        self.assertEqual(
            self.client.post(reverse('user:new_budget_record')).status_code,
            403)

    def test_funding_page_renders_without_records(self):
        response = self.client.get(reverse('user:funding'))
        self.assertContains(response, 'Aucune donnée')

    def test_funding_page_hides_donor_names(self):
        BudgetRecord.objects.create(amount=20, label='Jane Donor')
        BudgetRecord.objects.create(amount=-5.5, label='aws')
        response = self.client.get(reverse('user:funding'))
        self.assertContains(response, '14,50')
        self.assertNotContains(response, 'Jane')

    def test_funding_page_amortized_view(self):
        BudgetRecord.objects.create(amount=100, label='Jane Donor')
        BudgetRecord.objects.create(amount=-36, label='AWS reservation')
        url = reverse('user:funding')
        self.assertContains(self.client.get(url), '64,00')
        response = self.client.get(url, {'vue': 'lisse'})
        self.assertContains(response, '99,00')
        self.assertContains(response, '35,00 € déjà payés')

    def test_home_links_to_funding_page(self):
        self.assertContains(self.client.get(reverse('forum:top')),
                            f'href="{reverse("user:funding")}"')

    def test_password_change_keeps_member_logged_in(self):
        response = self.client.post(reverse('user:password'), {
            'old_password': 'top_secret',
            'new_password1': 'a-much-longer-passphrase-42',
            'new_password2': 'a-much-longer-passphrase-42',
        })
        self.assertEqual(response.status_code, 200)
        self.member.refresh_from_db()
        self.assertTrue(self.member.check_password(
            'a-much-longer-passphrase-42'))
        self.assertEqual(
            self.client.get(reverse('user:members')).status_code, 200)

    def test_top10_hides_deleted_threads(self):
        category = Category.objects.create(title='Cat', slug='cat')
        Thread.objects.create(
            title='Secret thread', slug='secret', category=category,
            author=self.member, visible=False)
        response = self.client.get(reverse('user:top10'))
        self.assertNotContains(response, 'Secret thread')


@override_settings(CACHES={'default': {
    'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class PingTests(TestCase):

    def setUp(self):
        cache.clear()
        self.member = ForumUser.objects.create_user(
            username='pinger', password='pw')

    def test_anonymous_is_refused(self):
        response = self.client.post(reverse('user:ping'))
        self.assertIn(response.status_code, (302, 403))
        self.assertFalse(ForumUser.objects.get(pk=self.member.pk).is_online)

    def test_get_is_refused(self):
        self.client.force_login(self.member)
        response = self.client.get(reverse('user:ping'))
        self.assertEqual(response.status_code, 405)

    def test_post_marks_user_online_and_sets_last_seen(self):
        self.client.force_login(self.member)
        response = self.client.post(reverse('user:ping'))
        self.assertEqual(response.status_code, 204)
        member = ForumUser.objects.get(pk=self.member.pk)
        self.assertTrue(member.is_online)
        self.assertIsNotNone(member.last_seen)

    def test_last_seen_is_not_rewritten_on_every_ping(self):
        recent = timezone.now() - timedelta(minutes=1)
        ForumUser.objects.filter(pk=self.member.pk).update(last_seen=recent)
        self.client.force_login(self.member)
        self.client.post(reverse('user:ping'))
        member = ForumUser.objects.get(pk=self.member.pk)
        self.assertEqual(member.last_seen, recent)

    def test_csrf_is_enforced(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.member)
        response = client.post(reverse('user:ping'))
        self.assertEqual(response.status_code, 403)
