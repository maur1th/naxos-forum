"""Changes made by concurrent requests must survive (#173)."""
import datetime
from unittest import mock

from django.contrib.messages.storage.cookie import CookieStorage
from django.core.cache import cache
from django.db import connection
from django.test import RequestFactory, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from forum import views
from pm.models import Conversation
from pm.views import NewMessage, PMTopView
from user.models import ForumUser

from .models import Category, Post, Thread, UserMentions


class ConcurrencyTestCase(TestCase):

    def setUp(self):
        cache.clear()
        self.alice = ForumUser.objects.create_user(
            username='alice', email='alice@example.org', password='x')
        self.bob = ForumUser.objects.create_user(
            username='bob', email='bob@example.org', password='x')
        self.category = Category.objects.create(
            slug='general', title='General', subtitle='General chat')
        self.old = timezone.now() - datetime.timedelta(days=2)
        self.thread = self.make_thread('Hello')
        self.client.force_login(self.bob)

    def make_thread(self, title, **kwargs):
        thread = Thread.objects.create(
            title=title, author=self.alice, category=self.category,
            modified=self.old, **kwargs)
        Post.objects.create(thread=thread, author=self.alice,
                            content_plain='first', created=self.old)
        return thread

    def view_thread(self, thread):
        response = self.client.get(reverse('forum:thread', kwargs={
            'category_slug': 'general', 'thread_slug': thread.slug}))
        self.assertEqual(response.status_code, 200)
        return response


class ThreadConcurrencyTests(ConcurrencyTestCase):

    def test_reply_during_a_page_view_keeps_its_bump(self):
        newer = timezone.now()

        def reply_meanwhile(user):
            # PostView reads the bookmarks once it has loaded the thread
            Post.objects.create(
                thread=Thread.objects.get(pk=self.thread.pk),
                author=self.alice, content_plain='reply', created=newer)
            return {}

        with mock.patch.object(ForumUser, 'cached_bookmarks',
                               property(reply_meanwhile)):
            self.view_thread(self.thread)
        self.thread.refresh_from_db()
        self.assertEqual(self.thread.modified, newer)
        self.assertEqual(self.thread.viewCount, 1)

    def test_reply_keeps_views_and_deletion(self):
        stale = Thread.objects.get(pk=self.thread.pk)
        Thread.objects.filter(pk=self.thread.pk).update(
            viewCount=50, visible=False)
        Post.objects.create(
            thread=stale, author=self.bob, content_plain='reply')
        self.thread.refresh_from_db()
        self.assertEqual(self.thread.viewCount, 50)
        self.assertFalse(self.thread.visible)

    def test_page_view_only_updates_the_count(self):
        with CaptureQueriesContext(connection) as queries:
            self.view_thread(self.thread)
        on_thread = [q['sql'] for q in queries.captured_queries
                     if 'UPDATE "forum_thread"' in q['sql']
                     or 'FROM "forum_thread"' in q['sql']]
        self.assertEqual(len(on_thread), 2, on_thread)  # Load, increment
        self.assertIn('SET "viewCount" = ("forum_thread"."viewCount" + 1) '
                      'WHERE', on_thread[1])

    def test_page_view_keeps_the_slug(self):
        first, second = self.make_thread('Same'), self.make_thread('Same')
        slug = second.slug
        first.title = 'Other'
        first.save()
        self.view_thread(second)
        second.refresh_from_db()
        self.assertEqual(second.slug, slug)

    def test_thread_list_shows_the_new_count(self):
        # Only meaningful with a real cache, as in CI
        Thread.objects.filter(pk=self.thread.pk).update(viewCount=1233)
        url = reverse('forum:category', kwargs={'category_slug': 'general'})
        self.assertContains(self.client.get(url), '<small>1233</small>')
        self.view_thread(self.thread)
        self.assertContains(self.client.get(url), '<small>1234</small>')

    def test_delete_thread_keeps_concurrent_reply(self):
        thread = self.make_thread('Mine', personal=True)
        stale = Thread.objects.get(pk=thread.pk)
        newer = timezone.now()
        Thread.objects.filter(pk=thread.pk).update(modified=newer)
        request = RequestFactory().post('/')
        request.user = self.alice
        with mock.patch.object(views, 'get_object_or_404',
                               return_value=stale):
            views.DeleteThread.as_view()(request, pk=thread.pk)
        thread.refresh_from_db()
        self.assertFalse(thread.visible)
        self.assertEqual(thread.modified, newer)


class UserConcurrencyTests(ConcurrencyTestCase):

    def call(self, view, method='get', data=None, **kwargs):
        """Call the view with a user loaded before a profile change."""
        request = getattr(RequestFactory(), method)('/', data)
        request.user = ForumUser.objects.get(pk=self.bob.pk)
        request._messages = CookieStorage(request)
        ForumUser.objects.filter(pk=self.bob.pk).update(
            email='new@example.org', password='new-hash')
        view(request, **kwargs)
        self.bob.refresh_from_db()
        self.assertEqual(self.bob.email, 'new@example.org')
        self.assertEqual(self.bob.password, 'new-hash')

    def test_pm_list(self):
        ForumUser.objects.filter(pk=self.bob.pk).update(pmUnreadCount=3)
        self.call(PMTopView.as_view())
        self.assertEqual(self.bob.pmUnreadCount, 0)

    def test_mentions(self):
        ForumUser.objects.filter(pk=self.bob.pk).update(newMention=True)
        self.call(views.UserMentionsView.as_view())
        self.assertFalse(self.bob.newMention)

    def test_reset_bookmarks(self):
        before = timezone.now()
        self.call(views.ResetBookmarks.as_view(), 'post', pk=str(self.bob.pk))
        self.assertGreaterEqual(self.bob.resetDateTime, before)

    def test_new_message_increments_in_the_database(self):
        conversation = Conversation.objects.create()
        conversation.participants.add(self.alice, self.bob)
        request = RequestFactory().post('/', {'content_plain': 'hi'})
        request.user = self.bob
        with CaptureQueriesContext(connection) as queries:
            NewMessage(request, conversation.pk)
        updates = [q['sql'] for q in queries.captured_queries
                   if 'UPDATE "user_forumuser"' in q['sql']]
        self.assertEqual(len(updates), 1, updates)
        self.assertIn('SET "pmUnreadCount" = '
                      '("user_forumuser"."pmUnreadCount" + 1) WHERE',
                      updates[0])
        self.alice.refresh_from_db()
        self.bob.refresh_from_db()
        self.assertEqual(
            (self.alice.pmUnreadCount, self.bob.pmUnreadCount), (1, 0))


class BadgeTests(ConcurrencyTestCase):
    """The PM alert and the mention bell appear, then clear at once."""

    def test_pm_alert(self):
        conversation = Conversation.objects.create()
        conversation.participants.add(self.alice, self.bob)
        self.client.force_login(self.alice)
        self.client.post(reverse('pm:new_msg', args=[conversation.pk]),
                         {'content_plain': 'hi'})
        self.client.force_login(self.bob)
        home = reverse('forum:top')
        self.assertContains(self.client.get(home), 'Vous avez reçu 1')
        self.assertNotContains(
            self.client.get(reverse('pm:top')), 'Vous avez reçu')
        self.assertNotContains(self.client.get(home), 'Vous avez reçu')

    def test_mention_bell(self):
        Post.objects.create(
            thread=self.thread, author=self.alice, content_plain='hi @bob')
        self.assertTrue(UserMentions.objects.filter(user=self.bob).exists())
        home = reverse('forum:top')
        self.assertTrue(self.client.get(home).context['user'].newMention)
        page = self.client.get(reverse('forum:mentions'))
        self.assertFalse(page.context['user'].newMention)
        self.assertFalse(self.client.get(home).context['user'].newMention)
