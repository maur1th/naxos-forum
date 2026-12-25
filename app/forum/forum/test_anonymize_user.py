from io import StringIO
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.urls import reverse

from pm.models import Conversation, Message
from user.models import ForumUser
from .management.commands.anonymize_user import REMOVED
from .models import Category, Post, Thread, UserMentions

LOCMEM = {'default': {
    'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}


@override_settings(CACHES=LOCMEM)
class AnonymizeUserTests(TestCase):

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.bob = ForumUser.objects.create_user(
            'Bob.42', 'bob@example.org', 'pw', quote='Hi',
            website='http://bob.example.org', emailVisible=True)
        self.eve = ForumUser.objects.create_user('eve', 'e@example.org', 'pw')
        self.cat = Category.objects.create(slug='g', title='G', subtitle='s')
        self.thread = Thread.objects.create(
            title='Hello', author=self.bob, category=self.cat)
        self.post = self.make_post(
            self.bob, 'My secret address is 1 Main Street, come by!')
        self.new_name = 'Utilisateur supprimé {}'.format(self.bob.pk)
        self.gone = '[quote][b]{} a dit :[/b]\n{}[/quote]'.format(
            self.new_name, REMOVED)

    def make_post(self, author, text, thread=None):
        return Post.objects.create(
            author=author, thread=thread or self.thread, content_plain=text)

    def run_command(self, *args):
        out = StringIO()
        call_command('anonymize_user', 'Bob.42', *args, stdout=out)
        return out.getvalue()

    def assertScrubbed(self, text, expected, thread=None):
        post = self.make_post(self.eve, text, thread)
        out = self.run_command('--apply')
        post.refresh_from_db()
        self.assertEqual(post.content_plain, expected)
        return out, post

    def test_dry_run_writes_nothing(self):
        reply = self.make_post(self.eve, '[quote][b]@Bob.42 a dit :[/b]\nx[/quote]')
        self.bob.refresh_from_db()  # The reply set newMention
        out = self.run_command()
        self.assertIn('Posts to blank: 1', out)
        self.assertIn('Quotes to remove: 1', out)
        self.assertIn('Dry run', out)
        for obj in (self.bob, self.post, reply):
            before = dict(obj.__dict__)
            obj.refresh_from_db()
            self.assertEqual(
                {k: v for k, v in before.items() if k[0] != '_'},
                {k: v for k, v in obj.__dict__.items() if k[0] != '_'})

    def test_account_and_posts_are_cleared(self):
        self.run_command('--apply')
        self.bob.refresh_from_db()
        self.post.refresh_from_db()
        self.assertEqual(self.bob.username, self.new_name)
        self.assertEqual(
            (self.bob.email, self.bob.quote, self.bob.website), ('', '', ''))
        self.assertFalse(self.bob.is_active)
        self.assertFalse(self.bob.emailVisible)
        self.assertFalse(self.bob.has_usable_password())
        self.assertEqual(self.post.content_plain, REMOVED)
        self.assertIsNone(self.post.modified)

    def test_avatar_file_is_deleted(self):
        ForumUser.objects.filter(pk=self.bob.pk).update(logo='logo/bob.png')
        with mock.patch('django.core.files.storage.FileSystemStorage.delete'
                        ) as delete:
            self.run_command()
            delete.assert_not_called()
            self.run_command('--apply')
        delete.assert_called_once_with('logo/bob.png')
        self.bob.refresh_from_db()
        self.assertFalse(self.bob.logo)

    def test_open_session_stops_working(self):
        self.client.force_login(self.bob)
        self.run_command('--apply')
        self.assertEqual(
            self.client.get(reverse('forum:top')).status_code, 302)

    def test_attributed_quotes(self):
        for header in ('@Bob.42', 'Bob.42', '@bob.42'):
            with self.subTest(header):
                text = 'a [quote][b]{} a dit :[/b]\nx[/quote] reply'
                post = self.make_post(self.eve, text.format(header))
                self.run_command_and_restore()
                post.refresh_from_db()
                self.assertEqual(
                    post.content_plain, 'a ' + self.gone + ' reply')

    def run_command_and_restore(self):
        self.run_command('--apply')
        ForumUser.objects.filter(pk=self.bob.pk).update(username='Bob.42')

    def test_quote_with_parameter(self):
        self.assertScrubbed('[quote=Bob.42]x[/quote] ok', self.gone + ' ok')

    def test_quotes_of_others_are_kept(self):
        text = '[quote][b]@Bob.421 a dit :[/b]\nx[/quote] [quote]y[/quote]'
        self.assertScrubbed(text, text)

    def test_nested_quotes(self):
        self.assertScrubbed(
            '[quote][b]@eve a dit :[/b]\n'
            '[quote][b]@Bob.42 a dit :[/b]\nx[quote]z[/quote][/quote]\n'
            'mine[/quote] reply',
            '[quote][b]@eve a dit :[/b]\n' + self.gone +
            '\nmine[/quote] reply')

    def test_unattributed_quote_matching_a_post(self):
        self.assertScrubbed(
            '[quote]my secret [b]address[/b] is 1 main street[/quote] ok',
            self.gone + ' ok')

    def test_unattributed_quote_in_another_thread_is_kept(self):
        other = Thread.objects.create(
            title='Other', author=self.eve, category=self.cat)
        text = '[quote]My secret address is 1 Main Street[/quote]'
        self.assertScrubbed(text, text, other)

    def test_quote_of_someone_they_quoted_is_kept(self):
        words = 'some long sentence written by eve'
        self.make_post(self.bob, '[quote]' + words + '[/quote] agreed')
        text = '[quote]' + words + '[/quote] yes I said that'
        self.assertScrubbed(text, text)

    def test_unclosed_quote_is_reported_not_cut(self):
        out, post = self.assertScrubbed(
            '[quote][b]@Bob.42 a dit :[/b]\nx\nmy reply',
            '[quote][b]{} a dit :[/b]\nx\nmy reply'.format(self.new_name))
        self.assertIn('unclosed quote of this member: 1\n  post ids: {}'
                      .format(post.pk), out)

    def test_mentions_and_bare_names(self):
        out, post = self.assertScrubbed(
            'Thanks @Bob.42. Not @Bob.42x, a@bob.42 but Bob.42 yes',
            'Thanks {}. Not @Bob.42x, a@bob.42 but Bob.42 yes'
            .format(self.new_name))
        self.assertIn('name still written in the text: 1\n  post ids: {}'
                      .format(post.pk), out)

    def test_editing_posts_notifies_nobody(self):
        self.make_post(self.bob, 'Hello @eve')
        self.make_post(self.eve, '@Bob.42 and @eve')
        UserMentions.objects.all().delete()
        ForumUser.objects.update(newMention=False)
        self.run_command('--apply')
        self.eve.refresh_from_db()
        self.assertFalse(self.eve.newMention)
        self.assertFalse(UserMentions.objects.exists())

    def test_private_messages_are_kept(self):
        conversation = Conversation.objects.create()
        conversation.participants.add(self.bob, self.eve)
        message = Message.objects.create(
            author=self.bob, conversation=conversation, content_plain='hi')
        self.run_command('--apply')
        message.refresh_from_db()
        self.assertEqual(message.content_plain, 'hi')

    def test_pages_show_no_cached_trace(self):
        self.make_post(self.eve, '[quote][b]@Bob.42 a dit :[/b]\n'
                                 'My secret address[/quote] ok')
        self.make_post(self.bob, 'Another secret')
        self.client.force_login(self.eve)
        urls = [reverse('forum:category', args=[self.cat.slug]),
                reverse('forum:thread', args=[self.cat.slug,
                                              self.thread.slug]),
                reverse('user:members')]
        for url in urls:  # Fill the cache
            self.assertContains(self.client.get(url), 'Bob.42')
        self.run_command('--apply')
        for url in urls:
            response = self.client.get(url)
            self.assertNotContains(response, 'Bob.42')
            self.assertNotContains(response, 'secret')
            self.assertContains(response, self.new_name)

    def test_refusals(self):
        with self.assertRaises(CommandError):
            call_command('anonymize_user', 'nobody', stdout=StringIO())
        ForumUser.objects.filter(pk=self.bob.pk).update(is_staff=True)
        with self.assertRaises(CommandError):
            self.run_command('--apply')
