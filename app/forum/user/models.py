from django.db import models
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db.models.functions import Lower
from django.db.models.signals import m2m_changed, post_delete, post_save
from django.dispatch import receiver
from django.core.cache import cache
from django.core.cache.utils import make_template_fragment_key
from django.utils import timezone

from forum.util import keygen

import calendar
import datetime

FORUM_INIT = timezone.make_aware(datetime.datetime(2013, 1, 1))
# Cached list of "@username" of active members (mention autocomplete)
MENTION_USERS_KEY = 'mention_users'
BIRTHDAYS_TIMEOUT = 24 * 60 * 60  # seconds; the key changes every day


def validate_birthday(value):
    """Accept "MM-DD", 29 February included."""
    try:
        date = datetime.datetime.strptime(f'2000-{value}', '%Y-%m-%d')
    except ValueError:
        date = None
    if date is None or f'{date:%m-%d}' != value:
        raise ValidationError("Cette date n'existe pas.")


# Model classes
class ForumUser(AbstractUser):

    """Custom user model"""
    emailVisible = models.BooleanField(
        default=False,
        verbose_name='E-mail visible')
    showSmileys = models.BooleanField(
        default=False,
        verbose_name='Affichage des smileys par defaut')
    fullscreen = models.BooleanField(
        default=False,
        verbose_name='Utilisation de la largeur de l\'écran')
    showLogosOnSmartphone = models.BooleanField(
        default=True,
        verbose_name='Afficher les logos sur smartphone')
    logo = models.ImageField(
        upload_to="logo",
        blank=True)
    quote = models.CharField(
        max_length=50,
        blank=True,
        verbose_name='Citation')
    website = models.URLField(
        blank=True,
        verbose_name='Site web')
    birthday = models.CharField(  # "MM-DD": the year is not stored
        max_length=5,
        blank=True,
        validators=[validate_birthday],
        verbose_name='Anniversaire')
    birthdayVisible = models.BooleanField(
        default=False,
        verbose_name='Annoncer mon anniversaire aux autres membres')
    pmReadCaret = models.ManyToManyField('pm.Message', blank=True)
    pmUnreadCount = models.IntegerField(default=0)
    newMention = models.BooleanField(default=False)
    resetDateTime = models.DateTimeField(default=FORUM_INIT)
    last_seen = models.DateTimeField(blank=True, null=True)

    class Meta:
        ordering = ["pk"]

    @property
    def birthday_date(self):
        """The birthday as a date in a leap year, for display, or None."""
        if not self.birthday:
            return None
        return datetime.date.fromisoformat(f'2000-{self.birthday}')

    @property
    def is_online(self):
        key = f"user/{self.pk}/is_online"
        return bool(cache.get(key))

    @property
    def cached_bookmarks(self):
        "Return user's bookmarks as a dict thread:timestamp"
        bookmarks = cache.get('bookmark/{}'.format(self.pk))
        if not bookmarks:
            bookmarks = dict(self.bookmarks.values_list(
                             'thread', 'timestamp'))
            cache.set('bookmark/{}'.format(self.pk), bookmarks, None)
        return bookmarks

    def save(self, *args, **kwargs):
        # Delete old logo
        try:
            this = ForumUser.objects.get(pk=self.pk)
            if this.logo != self.logo:
                this.logo.delete()
        except:
            pass
        super().save(*args, **kwargs)


class Bookmark(models.Model):
    user = models.ForeignKey(
        ForumUser,
        related_name='bookmarks',
        on_delete=models.CASCADE)
    thread = models.ForeignKey(
        'forum.Thread',
        related_name='bookmarks',
        on_delete=models.CASCADE)
    timestamp = models.DateTimeField()

    def save(self, *args, **kwargs):
        self.timestamp = timezone.now()
        super().save(*args, **kwargs)

    class Meta:
        unique_together = ("user", "thread")
        indexes = [models.Index(fields=["user", "thread"])]
        get_latest_by = 'timestamp'

    def __str__(self):
        return "{} {} {}".format(self.user, self.thread, self.timestamp)


class CategoryTimeStamp(models.Model):
    """A table to record when a user has visited a category"""
    user = models.ForeignKey(
        ForumUser,
        related_name='categoryTimeStamps',
        on_delete=models.CASCADE)
    category = models.ForeignKey('forum.Category', on_delete=models.CASCADE)
    timestamp = models.DateTimeField()

    def save(self, *args, **kwargs):
        self.timestamp = timezone.now()
        super().save(*args, **kwargs)

    class Meta:
        unique_together = ("user", "category")
        indexes = [models.Index(fields=["user", "category"])]

    def __str__(self):
        return "{} {} {}".format(self.user, self.category, self.timestamp)


class TokenPool(models.Model):
    "Contains tokens for user creation"
    token = models.CharField(unique=True, max_length=50)

    def save(self, *args, **kwargs):
        queryset = self.__class__.objects.all()
        self.token = keygen()
        while queryset.filter(token=self.token).exists():
            self.token = keygen()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.token


# Birthdays
def birthdays_key(date):
    return f"birthdays/{date.isoformat()}"


def celebrated_days(date):
    """The "MM-DD" birthdays celebrated on this date.

    Those of 29 February are celebrated on the 28th in common years.
    """
    days = [f'{date:%m-%d}']
    if days == ['02-28'] and not calendar.isleap(date.year):
        days.append('02-29')
    return days


def birthdays_today():
    """Return {pk: username} of members who show a birthday that is today."""
    today = timezone.localdate()
    birthdays = cache.get(birthdays_key(today))
    if birthdays is None:
        birthdays = dict(
            ForumUser.objects
            .filter(birthday__in=celebrated_days(today),
                    birthdayVisible=True, is_active=True)
            .order_by(Lower('username')).values_list('pk', 'username'))
        cache.set(birthdays_key(today), birthdays, BIRTHDAYS_TIMEOUT)
    return birthdays


# Model signal handlers
@receiver(post_save, sender=ForumUser)
def update_user_cache(instance, **kwargs):
    cache.set('user/{}'.format(instance.pk), instance, None)


@receiver(post_save, sender=ForumUser)
def update_mention_users_cache(instance, created, **kwargs):
    """Drop the mention list when a member joins, leaves or comes back."""
    users = cache.get(MENTION_USERS_KEY)
    if users is not None and \
            (f"@{instance.username}" in users) != instance.is_active:
        cache.delete(MENTION_USERS_KEY)


@receiver(post_delete, sender=ForumUser)
def delete_mention_users_cache(instance, **kwargs):
    cache.delete(MENTION_USERS_KEY)


@receiver(post_save, sender=ForumUser)
def update_birthdays_cache(instance, **kwargs):
    """Drop today's birthdays when this member's entry is out of date."""
    today = timezone.localdate()
    birthdays = cache.get(birthdays_key(today))
    if birthdays is None:
        return
    shown = instance.is_active and instance.birthdayVisible \
        and instance.birthday in celebrated_days(today)
    if birthdays.get(instance.pk) != (instance.username if shown else None):
        cache.delete(birthdays_key(today))


@receiver(post_delete, sender=ForumUser)
def delete_birthdays_cache(instance, **kwargs):
    cache.delete(birthdays_key(timezone.localdate()))


@receiver(post_save, sender=Bookmark)
def delete_status_cache(instance, **kwargs):
    key = make_template_fragment_key(
        'thread_star',
        [instance.thread.pk, instance.user.pk, instance.user.resetDateTime])
    cache.delete(key)


@receiver(post_save, sender=Bookmark)
def cache_bookmarks(instance, **kwargs):
    bookmarks = dict(instance.user.bookmarks.values_list(
                     'thread', 'timestamp'))
    cache.set('bookmark/{}'.format(instance.user.pk), bookmarks, None)
