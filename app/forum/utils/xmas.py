from django.utils import timezone


def is_xmas(date):
    """True from December 1st to January 6th, both included."""
    return date.month == 12 or (date.month == 1 and date.day <= 6)


def xmas(request):
    """Context processor: tells base.html when to load xmas.css."""
    return {'xmas': is_xmas(timezone.localdate())}
