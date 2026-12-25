from .models import birthdays_today


def birthdays(request):
    """Gives base.html today's birthdays.

    The function itself is passed, so nothing is looked up until a template
    uses it: not for visitors, nor for pages without the navbar.
    """
    return {'birthdays_today': birthdays_today}
