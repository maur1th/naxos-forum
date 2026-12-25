import base64
import json
import lzma

from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from forum.models import Post, Thread
from pm.models import Message
from user.models import ForumUser
from .anonymize_user import MEMBER_LINKS, MEMBER_ROWS, clear_cache


class Command(BaseCommand):
    help = ("Undo anonymize_user from its backup file. Texts edited since "
            "then are left alone and listed.")

    def add_arguments(self, parser):
        parser.add_argument("backup", help="name given by anonymize_user")

    def handle(self, *args, **options):
        try:
            with storages["backups"].open(options["backup"]) as f:
                data = json.loads(lzma.decompress(f.read()))
        except (OSError, ValueError, lzma.LZMAError) as e:
            raise CommandError("Can't read the backup: {}".format(e))
        fields = data["user"]
        pk = fields.pop("id")

        with transaction.atomic():
            user = ForumUser.objects.select_for_update().filter(
                pk=pk, username=data["new_name"]).first()
            if user is None:
                raise CommandError("The anonymized account was not found.")
            if ForumUser.objects.filter(username=fields["username"]).exists():
                raise CommandError("The member's old name is taken.")
            for label, model, changes in (
                    ("posts", Post, data["posts"]),
                    ("private messages", Message, data["messages"])):
                self.restore_texts(label, model, changes)
            self.restore_titles(data["threads"])
            self.restore_rows(user, data)
            if data["logo"]:
                # The storage may pick another name if this one is taken
                fields["logo"] = ForumUser._meta.get_field("logo").storage\
                    .save(fields["logo"],
                          ContentFile(base64.b64decode(data["logo"])))
            # Not save(): see anonymize_user
            ForumUser.objects.filter(pk=pk).update(**fields)

        clear_cache(pk, [c["pk"] for c in data["posts"]],
                    [c["pk"] for c in data["messages"]],
                    [t["pk"] for t in data["threads"]])
        self.stdout.write(self.style.SUCCESS("Account restored."))

    def restore_texts(self, label, model, changes):
        skipped = [
            change["pk"] for change in changes
            if not model.objects.filter(
                pk=change["pk"], content_plain=change["new"]
            ).update(content_plain=change["old"])]
        self.report(label, changes, skipped)

    def report(self, label, changes, skipped):
        self.stdout.write("Restored {}: {}".format(
            label, len(changes) - len(skipped)))
        if skipped:
            self.stdout.write(
                "  Skipped, edited or deleted since. Ids: " +
                ", ".join(map(str, skipped)))

    def restore_titles(self, changes):
        skipped = []
        for change in changes:
            thread = Thread.objects.select_for_update().filter(
                pk=change["pk"], title=change["new"]).first()
            if thread is None:
                skipped.append(change["pk"])
                continue
            thread.title = change["old"]
            thread.save()  # Makes a slug, in case the old one is taken
            if not Thread.objects.filter(
                    category=thread.category_id, slug=change["old_slug"]
                    ).exclude(pk=thread.pk).exists():
                Thread.objects.filter(pk=thread.pk).update(
                    slug=change["old_slug"])
        self.report("thread titles", changes, skipped)

    def restore_rows(self, user, data):
        for name in MEMBER_LINKS:
            links = getattr(user, name)
            links.add(*links.model.objects.filter(pk__in=data["links"][name]))
        for name, (model, _) in MEMBER_ROWS.items():
            rows = data["rows"][name]
            for field in model._meta.fields:
                if field.is_relation:  # The thread or post may be gone
                    known = set(field.related_model.objects.filter(
                        pk__in=[row[field.attname] for row in rows]
                    ).values_list("pk", flat=True))
                    rows = [r for r in rows if r[field.attname] in known]
            model.objects.bulk_create(
                [model(**row) for row in rows], ignore_conflicts=True)
