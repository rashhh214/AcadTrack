"""Six-digit codes emailed to the user to finish signing in."""
import secrets
from datetime import timedelta

from django.contrib.auth.hashers import check_password, make_password
from django.core.mail import send_mail
from django.db.models import F
from django.utils import timezone

from .models import EmailCode

LIFETIME = timedelta(minutes=10)
RESEND_WAIT = timedelta(seconds=60)
MAX_ATTEMPTS = 5


def send_code(user):
    """Email a new code. Returns 'sent', 'wait' (one was just sent) or 'failed'."""
    now = timezone.now()
    old = EmailCode.objects.filter(user=user).first()
    if old and now - old.sent_at < RESEND_WAIT:
        return 'wait'
    code = f'{secrets.randbelow(10 ** 6):06d}'
    try:
        send_mail(
            f'{code} is your AcadTrack code',
            f'Hi {user.first_name},\n\nYour AcadTrack code is {code}\n\n'
            'It works once and expires in 10 minutes. If you did not try to sign in, '
            'change your password.',
            None, [user.email])
    except Exception:       # wrong Gmail settings, no internet, bad address...
        return 'failed'
    EmailCode.objects.update_or_create(
        user=user, defaults={'code_hash': make_password(code), 'sent_at': now, 'attempts': 0})
    return 'sent'


def check_code(user, code):
    """Returns '' if the code is right, otherwise the reason it was refused."""
    row = EmailCode.objects.filter(user=user).first()
    if not row or timezone.now() - row.sent_at > LIFETIME:
        return 'That code has expired. Request a new one.'
    # count the try before checking it, so parallel guesses cannot skip the limit
    if not EmailCode.objects.filter(pk=row.pk, attempts__lt=MAX_ATTEMPTS).update(attempts=F('attempts') + 1):
        return 'Too many wrong tries. Request a new code.'
    if not check_password(code, row.code_hash):
        return 'That code is not correct.'
    row.delete()
    return ''