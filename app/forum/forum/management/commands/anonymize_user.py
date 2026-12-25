import base64
import json
import lzma
import re

from django.core.cache import cache
from django.core.cache.utils import make_template_fragment_key
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.core.management.base import BaseCommand, CommandError
from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from forum.models import Post, Preview, Thread, UserMentions
from pm.models import Message
from user.models import (
    MENTION_USERS_KEY, Bookmark, CategoryTimeStamp, ForumUser, birthdays_key)

REMOVED = "[i]Message supprimé[/i]"
# Shorter unattributed quotes ("merci", "+1") could be anybody's
MIN_MATCH_LENGTH = 20

QUOTE_TAG = re.compile(r"\[(/?)quote((?:[\s=:][^\]]*)?)\]", re.IGNORECASE)
# "[b]@name a dit :[/b]", see QuotePost (older posts have no @), or
# "[bold][size=10]Message de name[/size][/bold]" in posts from CoolForum.
# The tags before it can't be another quote, whose header is not this one's.
QUOTE_HEADER = re.compile(
    r"\s*(?:\[(?!/?quote)[^\]]+\]\s*)*"
    r"(?:Message de ([^\s\[]+)\s*(?:\[/|\n)"
    r"|@?([^\s\[][^\n\[]*?)\s+a (?:dit|écrit)\s*:)", re.IGNORECASE)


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
    """Removes a member's quotes and @mentions from other members' texts."""

    def __init__(self, username, new_name, names=False):
        """`names`: also replace the name where it is plain text."""
        name = re.escape(username)
        self.username = username.casefold()
        self.new_name = new_name
        self.params = re.compile(name + r"(?![\w@+&-])", re.IGNORECASE)
        self.mention = re.compile(
            r"(?<![\w.@+&-])@" + name + r"(?![\w@+&-]|\.\w)", re.IGNORECASE)
        self.bare_name = re.compile(
            r"(?<!\w)" + name + r"(?!\w)", re.IGNORECASE)
        self.names = names
        self.url_or_name = re.compile(
            r"https?://[^\s\[\]]+|" + self.bare_name.pattern, re.IGNORECASE)
        self.quote = "[quote][b]{} a dit :[/b]\n{}[/quote]".format(
            new_name, REMOVED)

    def is_theirs(self, text, quote, own_posts):
        inner = text[quote.inner_start:quote.inner_end]
        if quote.params:
            return bool(self.params.match(quote.params))
        header = QUOTE_HEADER.match(inner)
        if header:
            return (header.group(1) or header.group(2)
                    ).casefold() == self.username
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
        new_text = self.mention.sub(self.new_name, new_text)
        if self.names:
            new_text = self.replace_names(new_text)
        return new_text, removed, ambiguous

    def replace_names(self, text):
        """Replace the plain-text name, except in links: they would break."""
        return self.url_or_name.sub(
            lambda m: m.group() if "://" in m.group() else self.new_name,
            text)


# Rows that only concern the member: deleted, and kept in the backup
MEMBER_ROWS = {
    "bookmarks": (Bookmark, "user"),
    "category_timestamps": (CategoryTimeStamp, "user"),
    "mentions": (UserMentions, "user"),
    "previews": (Preview, "author"),
}
MEMBER_LINKS = ("groups", "user_permissions", "pmReadCaret")


def clear_cache(user_pk, posts, messages, renamed_threads):
    """Drop every cached copy of the member and of the given texts."""
    threads = set(Thread.objects.filter(
        Q(author=user_pk) | Q(posts__author=user_pk)
    ).values_list("pk", flat=True))
    threads.update(renamed_threads)
    threads.update(Post.objects.filter(pk__in=posts)
                   .values_list("thread_id", flat=True))
    keys = [MENTION_USERS_KEY, birthdays_key(timezone.localdate()),
            f"user/{user_pk}", f"user/{user_pk}/is_online",
            f"bookmark/{user_pk}"]
    keys += [f"post/{pk}/html" for pk in posts]
    keys += [f"message/{pk}/html" for pk in messages]
    for pk in threads:  # Cached latest posts hold the post's text
        keys += [f"thread/{pk}/latest_post", f"thread/{pk}/contributors",
                 make_template_fragment_key("thread", [pk])]
    cache.delete_many(keys)


class Command(BaseCommand):
    help = ("Anonymize a member: clear and disable the account, blank all "
            "their posts and private messages, and remove their quotes and "
            "@mentions from other members' posts and from the private "
            "messages they received. Dry run unless --apply is given. "
            "What is removed is first saved to the backups storage, for "
            "restore_user. Polls are kept, and so are thread titles unless "
            "--names is given.")

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("--apply", action="store_true",
                            help="write the changes")
        parser.add_argument("--names", action="store_true",
                            help="also replace the name where other members "
                                 "wrote it as plain text, except in links, and in "
                                 "thread titles, whose addresses change")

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

            scrubber = Scrubber(user.username, new_name, options["names"])
            posts = self.scrub(
                scrubber, user, "posts", Post.objects, "thread_id")
            messages = self.scrub(
                scrubber, user, "private messages",
                Message.objects.filter(
                    conversation__in=user.conversation_set.values("pk")),
                "conversation_id")
            threads = self.rename_threads(scrubber, user) \
                if options["names"] else []
            self.report("CHECK BY HAND, uploaded images are not deleted",
                        user.uploaded_images.values_list("pk", flat=True))
            if self.apply:
                # A failed upload rolls everything back
                backup = self.write_backup(
                    user, new_name, posts, messages, threads)
                for model, changes in ((Post, posts), (Message, messages)):
                    for change in changes:
                        # Not save(): it would notify members again
                        model.objects.filter(pk=change["pk"]).update(
                            content_plain=change["new"])
                self.clear_account(user, new_name)

        if not self.apply:
            self.stdout.write("Dry run: nothing written. Use --apply.")
            return
        # Only once committed, so that nothing stale is cached again
        clear_cache(user.pk, [c["pk"] for c in posts],
                    [c["pk"] for c in messages], [t["pk"] for t in threads])
        if user.logo:
            user.logo.delete(save=False)
        self.stdout.write(self.style.SUCCESS(
            "Done: the account is now {!r}.".format(new_name)))
        self.stdout.write(
            "To revert: manage.py restore_user {}".format(backup))

    def scrub(self, scrubber, user, label, queryset, group):
        """Return the changes to make, as [{pk, old, new}].

        `group` is the thread or conversation in which unattributed quotes
        are compared with the member's own texts.
        """
        if self.apply:
            queryset = queryset.select_for_update()
        changes, own_texts = [], {}
        own = Message.objects if queryset.model is Message else Post.objects
        if self.apply:
            own = own.select_for_update()
        for pk, key, text in own.filter(author=user)\
                .values_list("pk", group, "content_plain"):
            changes.append({"pk": pk, "old": text, "new": REMOVED})
            own_texts.setdefault(key, []).append(normalize(text))
        self.stdout.write("Own {} to blank: {}".format(label, len(changes)))

        candidates = queryset.exclude(author=user).filter(
            Q(content_plain__icontains=user.username) |
            Q(content_plain__icontains="[quote",
              **{group + "__in": list(own_texts)}))
        edited, quotes, ambiguous, named = [], 0, [], []
        for item in candidates.only("content_plain", group).iterator():
            text, removed, unclosed = scrubber.scrub(
                item.content_plain, own_texts.get(getattr(item, group), []))
            quotes += removed
            if unclosed:
                ambiguous.append(item.pk)
            if scrubber.bare_name.search(text):
                named.append(item.pk)
            if text != item.content_plain:
                edited.append(item.pk)
                changes.append(
                    {"pk": item.pk, "old": item.content_plain, "new": text})
        self.stdout.write("  Quotes to remove: {}".format(quotes))
        self.report("Other members' {} to edit".format(label), edited)
        self.report("CHECK BY HAND, unclosed quote of this member", ambiguous)
        self.report("CHECK BY HAND, name still written in the text", named)
        return changes

    def rename_threads(self, scrubber, user):
        """Return the changes, as [{pk, old, new, old_slug, new_slug}]."""
        threads = Thread.objects.filter(title__icontains=user.username)
        if self.apply:
            threads = threads.select_for_update(of=("self",))
        changes = []
        for thread in threads.select_related("category").order_by("pk"):
            old, old_slug = thread.title, thread.slug
            thread.title = scrubber.replace_names(old)[
                :Thread._meta.get_field("title").max_length]
            if thread.title == old:
                continue
            if self.apply:
                thread.save()  # Also makes the new slug
            changes.append({"pk": thread.pk, "old": old, "new": thread.title,
                            "old_slug": old_slug, "new_slug": thread.slug})
        self.report("Thread titles to change", [c["pk"] for c in changes])
        return changes

    def report(self, label, pks):
        self.stdout.write("  {}: {}".format(label, len(pks)))
        if pks:
            self.stdout.write("    ids: " + ", ".join(map(str, pks)))

    def write_backup(self, user, new_name, posts, messages, threads):
        logo = None
        if user.logo:
            try:
                with user.logo.open("rb") as f:
                    logo = base64.b64encode(f.read()).decode()
            except FileNotFoundError:
                self.stderr.write("The avatar file is missing: not saved.")
        data = {
            "new_name": new_name,
            "user": ForumUser.objects.filter(pk=user.pk).values().get(),
            "logo": logo,
            "links": {name: list(getattr(user, name)
                                 .values_list("pk", flat=True))
                      for name in MEMBER_LINKS},
            "rows": {name: list(model.objects.filter(**{field: user})
                                .values())
                     for name, (model, field) in MEMBER_ROWS.items()},
            "posts": posts,
            "messages": messages,
            "threads": threads,
        }
        content = lzma.compress(json.dumps(
            data, ensure_ascii=False, default=str).encode())
        storage = storages["backups"]
        name = storage.save(
            "member-{}-{:%Y-%m-%dT%H-%M-%S}.json.xz".format(
                user.pk, timezone.now()),
            ContentFile(content))
        with storage.open(name) as f:
            if f.read() != content:
                raise CommandError("The backup is corrupt, nothing changed.")
        return name

    def clear_account(self, user, new_name):
        # Not save(): it handles the avatar file, which must outlive a rollback
        # last_login can't be NULL in the production database, unlike the model
        ForumUser.objects.filter(pk=user.pk).update(
            username=new_name, first_name="", last_name="", email="",
            password=make_password(None), is_active=False, emailVisible=False,
            birthday="", birthdayVisible=False,
            logo="", quote="", website="", last_login=F("date_joined"),
            last_seen=None, pmUnreadCount=0, newMention=False)
        for name in MEMBER_LINKS:
            getattr(user, name).clear()
        for model, field in MEMBER_ROWS.values():
            model.objects.filter(**{field: user}).delete()
