import calendar
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.http import url_has_allowed_host_and_scheme

from . import otp
from .models import Requirement, Subject

STATUSES = ['Pending', 'Done', 'Missing']


TESTER_EMAIL = 'tester@gmail.com'


def is_blocked(user):
    """Blocked by an admin. (Never signed in and inactive just means not verified yet.)"""
    return not user.is_active and user.last_login is not None


def start_code_step(request, user):
    """Send a code and move to the code page. Returns None if the email could not be sent."""
    result = otp.send_code(user)
    if result == 'failed':
        return None
    request.session['pending_user'] = user.pk
    if result == 'sent':
        messages.success(request, f'We sent a 6-digit code to {user.email}.')
    else:
        messages.success(request, f'A code was just sent to {user.email}. Please check your inbox.')
    return redirect('code')


def landing(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    return render(request, 'landing.html')


def login_view(request):
    if request.user.is_authenticated:
        return redirect('dashboard')
    err = ''
    if request.method == 'POST':
        email = request.POST.get('email', '').strip().lower()
        pw = request.POST.get('password', '')
        user = User.objects.filter(username=email).first()
        if user and user.check_password(pw):
            if is_blocked(user):
                return render(request, 'login.html', {'err': 'This account is blocked. Please contact the admin.'})
            if user.is_active:                  # already verified: no code needed
                login(request, user)
                return redirect('dashboard')
            response = start_code_step(request, user)    # sign-up was never finished
            if response:
                return response
            err = 'We could not send your code right now. Please try again later.'
        else:
            err = 'Wrong email or password.'
    return render(request, 'login.html', {'err': err})


def code_view(request):
    user = User.objects.filter(pk=request.session.get('pending_user')).first()
    if not user or is_blocked(user):
        return redirect('login')
    err = ''
    if request.method == 'POST':
        if request.POST.get('action') == 'resend':
            result = otp.send_code(user)
            if result == 'sent':
                messages.success(request, 'A new code was sent.')
                return redirect('code')
            err = ('Please wait a minute before asking for another code.' if result == 'wait'
                   else 'We could not send the email right now. Please try again later.')
        else:
            err = otp.check_code(user, request.POST.get('code', '').strip())
            if not err:
                if not user.is_active:
                    user.is_active = True
                    user.save()
                del request.session['pending_user']
                login(request, user)
                return redirect('dashboard')
    return render(request, 'code.html', {'err': err, 'email': user.email})


def register(request):
    err = ''
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        email = request.POST.get('email', '').strip().lower()
        pw = request.POST.get('password', '')
        try:
            validate_email(email)
            valid = bool(name)
        except ValidationError:
            valid = False
        if not valid:
            err = 'Enter your name and a valid email.'
        elif email.split('@')[1] not in settings.ALLOWED_EMAIL_DOMAINS:
            err = 'Please use your ' + ' or '.join('@' + d for d in settings.ALLOWED_EMAIL_DOMAINS) + ' address.'
        elif len(pw) < 6:
            err = 'Password must be at least 6 characters.'
        elif User.objects.filter(username=email).exists():
            err = 'That email is already registered. If it is yours, log in to get a code.'
        else:
            user = User.objects.create_user(username=email, email=email, password=pw, first_name=name, is_active=False)
            response = start_code_step(request, user)
            if response:
                return response
            user.delete()
            err = 'We could not send the code. Check the address and try again.'
    return render(request, 'register.html', {'err': err})


def logout_view(request):
    logout(request)
    return redirect('login')


def tester(request):
    """Demo login: creates the tester account with sample data the first time."""
    if request.method != 'POST':
        return redirect('login')
    user, new = User.objects.get_or_create(username=TESTER_EMAIL,
                                           defaults={'email': TESTER_EMAIL, 'first_name': 'Tester'})
    if new:
        user.set_password('tester123')
        user.save()
        t = timezone.localdate()
        data = {
            'Software Engineering 2': [('System proposal draft', -5, 'Done', 'Submitted on the class portal'),
                                       ('UI mockup submission', 2, 'Pending', 'Upload as PDF'),
                                       ('Sprint 1 report', -3, 'Pending', '')],
            'Networking': [('Subnetting worksheet', -4, 'Done', ''), ('Lab activity 3', 6, 'Pending', 'Bring laptop')],
            'Data Structures': [('Linked list exercise', 1, 'Pending', ''),
                                ('Stack and queue quiz', 9, 'Pending', 'Chapters 4 and 5')],
        }
        for name, items in data.items():
            s = Subject.objects.create(user=user, name=name)
            for title, off, st, notes in items:
                Requirement.objects.create(subject=s, title=title, due_date=t + timedelta(days=off), status=st, notes=notes)
    if is_blocked(user):
        return redirect('login')
    login(request, user)
    return redirect('dashboard')


@login_required
def dashboard(request):
    if request.method == 'POST' and request.POST.get('name', '').strip():
        Subject.objects.create(user=request.user, name=request.POST['name'].strip())
        messages.success(request, 'Subject added.')
        return redirect('dashboard')
    today = timezone.localdate()
    soon = today + timedelta(days=7)
    reqs = list(Requirement.objects.filter(subject__user=request.user).select_related('subject'))
    remind = [r for r in reqs if r.state == 'Pending' and r.due_date <= today + timedelta(days=3)]
    subjects = list(Subject.objects.filter(user=request.user).annotate(
        total=Count('requirements'), done=Count('requirements', filter=Q(requirements__status='Done'))))
    for s in subjects:
        s.pct = round(s.done / s.total * 100) if s.total else 0
    return render(request, 'dashboard.html', {
        'week': sum(1 for r in reqs if r.status == 'Pending' and today <= r.due_date <= soon),
        'missing': sum(1 for r in reqs if r.state == 'Missing'),
        'remind': remind,
        'subjects': subjects,
        'today': today,
    })


@login_required
def mark_done(request, pk):
    r = get_object_or_404(Requirement, pk=pk, subject__user=request.user)
    if request.method == 'POST':
        r.set_status('Done')
        r.save()
        messages.success(request, f'Marked "{r.title}" as done.')
    nxt = request.POST.get('next', '')
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
        return redirect(nxt)
    return redirect('dashboard')


@login_required
def subject_detail(request, pk):
    sub = get_object_or_404(Subject, pk=pk, user=request.user)
    if request.method == 'POST':
        a = request.POST.get('action')
        title = request.POST.get('title', '').strip()
        due = parse_date(request.POST.get('due', '') or '')
        notes = request.POST.get('notes', '').strip()[:255]
        rid = request.POST.get('rid', '')
        r = sub.requirements.filter(pk=rid).first() if rid.isdigit() else None
        if a == 'add' and title and due:
            Requirement.objects.create(subject=sub, title=title, due_date=due, notes=notes)
            messages.success(request, 'Requirement added.')
        elif a == 'edit' and r and title and due:
            r.title, r.due_date, r.notes = title, due, notes
            r.save()
            messages.success(request, 'Requirement updated.')
        elif a == 'status' and r and request.POST.get('status') in STATUSES:
            r.set_status(request.POST['status'])
            r.save()
            messages.success(request, 'Status updated.')
        elif a == 'delete_req' and r:
            r.delete()
            messages.success(request, 'Requirement deleted.')
        elif a == 'delete_subject':
            sub.delete()
            messages.success(request, 'Subject deleted.')
            return redirect('dashboard')
        return redirect('subject', pk=pk)
    edit_id = request.GET.get('edit', '')
    edit = sub.requirements.filter(pk=edit_id).first() if edit_id.isdigit() else None
    return render(request, 'subject.html', {'sub': sub, 'reqs': sub.requirements.all(), 'edit': edit, 'statuses': STATUSES})


@login_required
def all_requirements(request):
    q = request.GET.get('q', '').strip()
    sid = request.GET.get('subject', '')
    st = request.GET.get('status', '')
    rows = [r for r in Requirement.objects.filter(subject__user=request.user).select_related('subject')
            if (not st or r.state == st) and (not sid or str(r.subject_id) == sid)
            and (not q or q.lower() in (r.title + ' ' + r.notes).lower())]
    return render(request, 'all.html', {
        'rows': rows, 'q': q, 'sid': sid, 'st': st, 'statuses': STATUSES,
        'subjects': Subject.objects.filter(user=request.user)})


@login_required
def calendar_view(request):
    try:
        y, m = map(int, request.GET.get('m', '').split('-'))
        first = timezone.localdate().replace(year=y, month=m, day=1)
    except ValueError:
        first = timezone.localdate().replace(day=1)
    today = timezone.localdate()
    weeks = calendar.Calendar(firstweekday=6).monthdatescalendar(first.year, first.month)
    by = {}
    for r in Requirement.objects.filter(subject__user=request.user,
                                        due_date__range=(weeks[0][0], weeks[-1][-1])).select_related('subject'):
        by.setdefault(r.due_date, []).append(r)
    grid = [[{'day': d, 'off': d.month != first.month, 'today': d == today,
              'items': [] if d.month != first.month else by.get(d, [])} for d in w] for w in weeks]
    return render(request, 'calendar.html', {
        'grid': grid, 'first': first, 'weekdays': ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'],
        'prev': (first - timedelta(days=1)).strftime('%Y-%m'),
        'next': (first + timedelta(days=32)).replace(day=1).strftime('%Y-%m')})


@login_required
def summary(request):
    subjects = list(Subject.objects.filter(user=request.user).annotate(
        total=Count('requirements'), done=Count('requirements', filter=Q(requirements__status='Done'))))
    for s in subjects:
        s.pct = round(s.done / s.total * 100) if s.total else 0
    return render(request, 'summary.html', {'subjects': subjects})