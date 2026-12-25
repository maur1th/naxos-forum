import re

from django.core.cache import cache
from django.core.cache.utils import make_template_fragment_key
from django.core.management.base import BaseCommand, CommandError
from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.db.models import Q

from forum.models import Post, Preview, Thread, UserMentions
from user.models import (
    MENTION_USERS_KEY, Bookmark, CategoryTimeStamp, ForumUser)

REMOVED = "[i]Message supprimé[/i]"
# Shorter unattributed quotes ("merci", "+1") could be anybody's
MIN_MATCH_LENGTH = 20

QUOTE_TAG = re.compile(r"\[(/?)quote((?:[\s=:][^\]]*)?)\]", re.IGNORECASE)
# "[b]@name a dit :[/b]", see QuotePost (older posts have no @)
QUOTE_HEADER = re.compile(
    r"\s*(?:\[\w+\]\s*)*@?(\S[^\n]*?)\s+a (?:dit|écrit)\s*:", re.IGNORECASE)


class Quote:
    """A [quote] block. `end` is None when it is never closed."""

    def __init__(self, match):
        self.start = match.start()
        self.inner_start = match.end()
        self.params = match.group(2).strip(" =:\"'")
        self.inner_end = self.end = None
        self.children = []


def parse_quotes(text):
    """Return (top-level closed quotes, unclosed quotes)."""
    roots, stack = [], []
    for match in QUOTE_TAG.finditer(text):
        if not match.group(1):
            stack.append(Quote(match))
        elif stack:
            quote = stack.pop()
            quote.inner_end, quote.end = match.span()
            (stack[-1].children if stack else roots).append(quote)
    for quote in stack:
        roots.extend(quote.children)
    return sorted(roots, key=lambda q: q.start), stack


def replace_quotes(text, quotes, replace):
    """Rebuild text; `replace` returns a quote's new text or None to keep it."""
    out, position = [], 0

    def walk(quotes):
        nonlocal position
        for quote in quotes:
            new = replace(quote)
            if new is None:
                walk(quote.children)
            else:
                out.append(text[position:quote.start])
                out.append(new)
                position = quote.end

    walk(quotes)
    return "".join(out) + text[position:]


def normalize(text):
    """The text's own words: no quotes, tags, punctuation or case."""
    text = replace_quotes(text, parse_quotes(text)[0], lambda quote: " ")
    return " ".join(re.findall(r"\w+", re.sub(r"\[[^\]]*\]", " ", text))
                    ).casefold()


class Scrubber:
    """Removes a member's quotes and @mentions from other members' posts."""

    def __init__(self, username, new_name):
        name = re.escape(username)
        self.username = username.casefold()
        self.new_name = new_name
        self.params = re.compile(name + r"(?![\w@+&-])", re.IGNORECASE)
        self.mention = re.compile(
            r"(?<![\w.@+&-])@" + name + r"(?![\w@+&-]|\.\w)", re.IGNORECASE)
        self.bare_name = re.compile(
            r"(?<!\w)" + name + r"(?!\w)", re.IGNORECASE)
        self.quote = "[quote][b]{} a dit :[/b]\n{}[/quote]".format(
            new_name, REMOVED)

    def is_theirs(self, text, quote, own_posts):
        inner = text[quote.inner_start:quote.inner_end]
        if quote.params:
            return bool(self.params.match(quote.params))
        header = QUOTE_HEADER.match(inner)
        if header:
            return header.group(1).casefold() == self.username
        words = normalize(inner)
        return len(words) >= MIN_MATCH_LENGTH and \
            any(words in post for post in own_posts)

    def scrub(self, text, own_posts):
        """Return (new text, quotes removed, has an unclosed quote of theirs).
        """
        quotes, unclosed = parse_quotes(text)
        removed = 0

        def replace(quote):
            nonlocal removed
            if self.is_theirs(text, quote, own_posts):
                removed += 1
                return self.quote

        # Nobody can tell where an unclosed quote ends and the reply begins
        ambiguous = any(self.is_theirs(text, q, own_posts) for q in unclosed)
        new_text = replace_quotes(text, quotes, replace)
        return self.mention.sub(self.new_name, new_text), removed, ambiguous


class Command(BaseCommand):
    help = ("Anonymize a member: clear and disable the account, blank all "
            "their posts, and remove their quotes and @mentions from other "
            "members' posts. Dry run unless --apply is given. Irreversible: "
            "back up the database first. Private messages, thread titles and "
            "polls are kept.")

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("--apply", action="store_true",
                            help="write the changes")

    def handle(self, *args, **options):
        self.apply = options["apply"]
        with transaction.atomic():
            try:
                user = ForumUser.objects.select_for_update().get(
                    username=options["username"])
            except ForumUser.DoesNotExist:
                raise CommandError("No such user.")
            if user.is_staff or user.is_superuser:
                raise CommandError("Refusing to anonymize a staff account.")
            new_name = "Utilisateur supprimé {}".format(user.pk)
            if user.username == new_name:
                raise CommandError("This account is already anonymized.")
            if ForumUser.objects.filter(username=new_name).exists():
                raise CommandError(
                    "The name {!r} is taken.".format(new_name))

            threads = set(Thread.objects.filter(
                Q(author=user) | Q(posts__author=user)
            ).values_list("pk", flat=True))
            posts = self.scrub_posts(user, new_name)
            if self.apply:
                self.clear_account(user, new_name)

        if self.apply:
            # Only once committed, so that nothing stale is cached again
            self.clear_cache(user, threads, posts)
            if user.logo:
                user.logo.delete(save=False)
            self.stdout.write(self.style.SUCCESS(
                "Done: the account is now {!r}.".format(new_name)))
        else:
            self.stdout.write("Dry run: nothing written. Use --apply.")

    def scrub_posts(self, user, new_name):
        """Return the pks of the posts that change."""
        scrubber = Scrubber(user.username, new_name)
        own, own_posts = [], {}
        for pk, thread, content in Post.objects.filter(author=user)\
                .values_list("pk", "thread_id", "content_plain"):
            own.append(pk)
            own_posts.setdefault(thread, []).append(normalize(content))

        candidates = Post.objects.exclude(author=user).filter(
            Q(content_plain__icontains=user.username) |
            Q(content_plain__icontains="[quote", thread__in=list(own_posts)))
        if self.apply:
            candidates = candidates.select_for_update()
        changed, quotes, ambiguous, named = [], 0, [], []
        for post in candidates.only("content_plain", "thread_id").iterator():
            text, removed, unclosed = scrubber.scrub(
                post.content_plain, own_posts.get(post.thread_id, []))
            quotes += removed
            if unclosed:
                ambiguous.append(post.pk)
            if scrubber.bare_name.search(text):
                named.append(post.pk)
            if text != post.content_plain:
                changed.append(post.pk)
                if self.apply:
                    # update() skips save(), which would notify members again
                    Post.objects.filter(pk=post.pk).update(content_plain=text)
        if self.apply:
            Post.objects.filter(author=user).update(content_plain=REMOVED)

        self.stdout.write("Posts to blank: {}".format(len(own)))
        self.stdout.write("Quotes to remove: {}".format(quotes))
        self.report("Other members' posts to edit", changed)
        self.report("CHECK BY HAND, unclosed quote of this member", ambiguous)
        self.report("CHECK BY HAND, name still written in the text", named)
        return own + changed

    def report(self, label, pks):
        self.stdout.write("{}: {}".format(label, len(pks)))
        if pks:
            self.stdout.write("  post ids: " + ", ".join(map(str, pks)))

    def clear_account(self, user, new_name):
        # Not save(): it handles the avatar file, which must outlive a rollback
        ForumUser.objects.filter(pk=user.pk).update(
            username=new_name, first_name="", last_name="", email="",
            password=make_password(None), is_active=False, emailVisible=False,
            logo="", quote="", website="", last_login=None, last_seen=None,
            pmUnreadCount=0, newMention=False)
        user.groups.clear()
        user.user_permissions.clear()
        user.pmReadCaret.clear()
        for model in (Bookmark, CategoryTimeStamp, UserMentions):
            model.objects.filter(user=user).delete()
        Preview.objects.filter(author=user).delete()

    def clear_cache(self, user, threads, posts):
        # Cached latest posts hold the post's text
        threads = threads | set(Post.objects.filter(pk__in=posts)
                                .values_list("thread_id", flat=True))
        keys = [MENTION_USERS_KEY, f"user/{user.pk}",
                f"user/{user.pk}/is_online", f"bookmark/{user.pk}"]
        keys += [f"post/{pk}/html" for pk in posts]
        for pk in threads:
            keys += [f"thread/{pk}/latest_post", f"thread/{pk}/contributors",
                     make_template_fragment_key("thread", [pk])]
        cache.delete_many(keys)
