import os
import tempfile
from io import StringIO
from unittest import mock

from django.conf import settings
from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from pm.models import Conversation, Message
from user.models import Bookmark, ForumUser
from .management.commands.anonymize_user import REMOVED
from .models import Category, Post, Thread, UserMentions

LOCMEM = {'default': {
    'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}


@override_settings(CACHES=LOCMEM)
class AnonymizeUserTests(TestCase):

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        settings_ = override_settings(STORAGES={
            **settings.STORAGES, 'backups': {
                'BACKEND': 'django.core.files.storage.FileSystemStorage',
                'OPTIONS': {'location': self.folder}}})
        settings_.enable()
        self.addCleanup(settings_.disable)
        self.bob = ForumUser.objects.create_user(
            'Bob.42', 'bob@example.org', 'pw', quote='Hi',
            website='http://bob.example.org', emailVisible=True,
            birthday=f'{timezone.localdate():%m-%d}', birthdayVisible=True)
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
        call_command('anonymize_user', 'Bob.42', *args, stdout=out,
                     stderr=StringIO())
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
        self.assertIn('Own posts to blank: 1', out)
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
        self.assertEqual(self.bob.birthday, '')
        self.assertFalse(self.bob.birthdayVisible)
        self.assertFalse(self.bob.has_usable_password())
        self.assertEqual(self.post.content_plain, REMOVED)
        self.assertIsNone(self.post.modified)

    def test_last_login_column_that_refuses_null(self):
        # As in the production database
        ForumUser.objects.update(last_login=timezone.now())
        with connection.cursor() as cursor:
            cursor.execute('ALTER TABLE user_forumuser '
                           'ALTER COLUMN last_login SET NOT NULL')
        self.run_command('--apply')
        self.bob.refresh_from_db()
        self.assertEqual(self.bob.last_login, self.bob.date_joined)
        self.restore()
        self.bob.refresh_from_db()
        self.assertEqual(self.bob.username, 'Bob.42')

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

    def test_quote_from_coolforum(self):
        header = '[bold][size=10]Message de {}[/size][/bold]\n\n'
        other = '[quote]' + header.format('Bob.421') + 'x[/quote]'
        self.assertScrubbed(
            '[quote]' + header.format('Bob.42') + 'x[/quote] ok ' + other,
            self.gone + ' ok ' + other)

    def test_quote_starting_with_their_quote(self):
        self.assertScrubbed(
            '[quote][quote][b]@Bob.42 a dit :[/b]\nx[/quote]mine[/quote] ok',
            '[quote]' + self.gone + 'mine[/quote] ok')

    def test_names_option(self):
        post = self.make_post(
            self.eve, 'bob.42 :Bob.42: Bob.421 http://x.org/bob.42 '
                      '[url=http://x.org/Bob.42]Bob.42[/url]')
        self.run_command('--apply', '--names')
        post.refresh_from_db()
        self.assertEqual(post.content_plain, (
            '{0} :{0}: Bob.421 http://x.org/bob.42 '
            '[url=http://x.org/Bob.42]{0}[/url]').format(self.new_name))

    def test_thread_titles(self):
        def make(title):
            return Thread.objects.create(
                title=title, author=self.eve, category=self.cat)
        thread, other = make('HEY BOB.42 !'), make('Bob.421')
        long = make('x' * 130 + ' Bob.42')
        for t in (thread, other, long):
            self.make_post(self.eve, 'text', t)
        Thread.objects.filter(pk=thread.pk).update(slug='odd-old-slug')
        self.client.force_login(self.eve)
        top = reverse('forum:category', args=[self.cat.slug])
        self.client.get(top)  # Fill the cache

        def state():
            return list(Thread.objects.order_by('pk').values(
                'title', 'slug', 'author', 'modified', 'cessionToken'))
        before = state()
        self.assertIn('Thread titles to change: 2', self.run_command('--names'))
        self.assertEqual(state(), before)
        self.run_command('--apply', '--names')
        for t in (thread, other, long):
            t.refresh_from_db()
        self.assertEqual(thread.title, 'HEY {} !'.format(self.new_name))
        self.assertEqual(
            thread.slug, 'hey-utilisateur-supprime-{}'.format(self.bob.pk))
        self.assertEqual(other.title, 'Bob.421')
        self.assertEqual(len(long.title), 140)
        self.assertNotContains(self.client.get(top), 'BOB.42 ')
        self.assertContains(self.client.get(reverse(
            'forum:thread', args=[self.cat.slug, thread.slug])), 'HEY Util')
        self.restore()
        self.assertEqual(state(), before)
        self.assertContains(self.client.get(top), 'HEY BOB.42 !')

    def test_restore_when_a_thread_address_is_taken(self):
        thread = Thread.objects.create(
            title='Hey Bob.42', author=self.eve, category=self.cat)
        slug = thread.slug
        self.run_command('--apply', '--names')
        new = Thread.objects.create(
            title='Hey Bob.42', author=self.eve, category=self.cat)
        self.assertEqual(new.slug, slug)
        self.restore()
        thread.refresh_from_db()
        self.assertEqual(thread.title, 'Hey Bob.42')
        self.assertNotEqual(thread.slug, slug)

    def test_titles_are_kept_without_names_option(self):
        thread = Thread.objects.create(
            title='Hey Bob.42', author=self.eve, category=self.cat)
        self.run_command('--apply')
        thread.refresh_from_db()
        self.assertEqual(thread.title, 'Hey Bob.42')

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
        self.assertIn('unclosed quote of this member: 1\n    ids: {}'
                      .format(post.pk), out)

    def test_mentions_and_bare_names(self):
        out, post = self.assertScrubbed(
            'Thanks @Bob.42. Not @Bob.42x, a@bob.42 but Bob.42 yes',
            'Thanks {}. Not @Bob.42x, a@bob.42 but Bob.42 yes'
            .format(self.new_name))
        self.assertIn('name still written in the text: 1\n    ids: {}'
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

    def make_messages(self):
        conversation = Conversation.objects.create()
        conversation.participants.add(self.bob, self.eve)
        return [Message.objects.create(
            author=author, conversation=conversation, content_plain=text)
            for author, text in (
                (self.bob, 'my private words, quite long'),
                (self.eve, '[quote]my private words, quite long[/quote] ok'),
                (self.eve, 'hi @Bob.42'))]

    def contents(self, items):
        return [type(i).objects.get(pk=i.pk).content_plain for i in items]

    def test_private_messages(self):
        messages = self.make_messages()
        modified = messages[0].conversation.modified
        self.client.force_login(self.eve)
        url = reverse('pm:msg', args=[messages[0].conversation_id])
        self.assertContains(self.client.get(url), 'private words')
        self.run_command('--apply')
        self.assertEqual(self.contents(messages), [
            REMOVED, self.gone + ' ok', 'hi ' + self.new_name])
        self.assertNotContains(self.client.get(url), 'private words')
        self.assertEqual(Conversation.objects.get().modified, modified)

    def test_messages_between_others_are_untouched(self):
        dan = ForumUser.objects.create_user('dan', 'd@example.org', 'pw')
        conversation = Conversation.objects.create()
        conversation.participants.add(dan, self.eve)
        message = Message.objects.create(
            author=dan, conversation=conversation, content_plain='@Bob.42')
        self.run_command('--apply')
        self.assertEqual(self.contents([message]), ['@Bob.42'])

    def test_login_is_refused(self):
        self.assertTrue(self.client.login(username='Bob.42', password='pw'))
        self.client.logout()
        self.run_command('--apply')
        for name in ('Bob.42', self.new_name):
            self.assertFalse(self.client.login(username=name, password='pw'))

    def test_nothing_changes_when_the_backup_fails(self):
        with mock.patch('django.core.files.storage.FileSystemStorage.save',
                        side_effect=OSError), self.assertRaises(OSError):
            self.run_command('--apply')
        self.assertEqual(self.contents([self.post]),
                         [self.post.content_plain])
        self.assertTrue(ForumUser.objects.filter(
            username='Bob.42', is_active=True).exists())

    def test_dry_run_makes_no_backup(self):
        self.run_command()
        self.assertEqual(os.listdir(self.folder), [])

    def restore(self):
        out = StringIO()
        backup, = os.listdir(self.folder)
        call_command('restore_user', backup, stdout=out)
        return out.getvalue()

    def test_restore_brings_everything_back(self):
        with tempfile.TemporaryDirectory() as media, \
                override_settings(MEDIA_ROOT=media):
            storage = ForumUser._meta.get_field('logo').storage
            name = storage.save('logo/bob.png', ContentFile(b'avatar'))
            reply = self.make_post(
                self.eve, '[quote][b]@Bob.42 a dit :[/b]\nx[/quote] ok')
            messages = self.make_messages()
            self.bob.refresh_from_db()
            ForumUser.objects.filter(pk=self.bob.pk).update(logo=name)
            self.bob.pmReadCaret.add(messages[1])

            def state():
                return (
                    ForumUser.objects.filter(pk=self.bob.pk).values().get(),
                    list(self.bob.pmReadCaret.values_list('pk', flat=True)),
                    list(Bookmark.objects.order_by('pk').values()),
                    list(UserMentions.objects.order_by('pk').values()),
                    list(Post.objects.values()),
                    list(Message.objects.order_by('pk').values()))
            before = state()
            self.assertTrue(before[2] and before[3])
            self.run_command('--apply')
            self.assertNotEqual(state(), before)
            self.assertFalse(storage.exists(name))
            self.restore()
            self.assertEqual(state(), before)
            with storage.open(name) as f:
                self.assertEqual(f.read(), b'avatar')
        self.assertTrue(self.client.login(username='Bob.42', password='pw'))
        self.client.force_login(self.eve)
        self.assertContains(self.client.get(reverse(
            'forum:thread', args=[self.cat.slug, self.thread.slug])),
            'secret address')
        with self.assertRaises(CommandError):  # Already restored
            self.restore()
        self.assertEqual(self.contents([reply]), [reply.content_plain])

    def test_restore_keeps_later_edits(self):
        reply = self.make_post(self.eve, 'hi @Bob.42')
        self.run_command('--apply')
        Post.objects.filter(pk=reply.pk).update(content_plain='edited')
        self.assertIn('Ids: {}'.format(reply.pk), self.restore())
        self.assertEqual(self.contents([reply, self.post]),
                         ['edited', self.post.content_plain])

    def test_restore_when_a_thread_is_gone(self):
        other = Thread.objects.create(
            title='Other', author=self.eve, category=self.cat)
        for thread in (self.thread, other):
            Bookmark.objects.update_or_create(user=self.bob, thread=thread)
        self.run_command('--apply')
        other.delete()
        self.restore()
        self.assertEqual(
            [b.thread for b in self.bob.bookmarks.all()], [self.thread])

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
