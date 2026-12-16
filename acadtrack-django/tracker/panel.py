"""Admin side: staff accounts manage every user, subject and requirement."""
from functools import wraps

from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import validate_email
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.dateparse import parse_date

from .models import EmailCode, Requirement, Subject
from .views import STATUSES, TESTER_EMAIL


def staff_only(view):
    @login_required
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        # the tester account skips the email code, so it can never be an admin
        if not request.user.is_staff or request.user.username == TESTER_EMAIL:
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapper


@staff_only
def users(request):
    q = request.GET.get('q', '').strip()
    rows = User.objects.annotate(subjects=Count('subject', distinct=True),
                                 reqs=Count('subject__requirements', distinct=True)).order_by('first_name', 'username')
    if q:
        rows = rows.filter(Q(first_name__icontains=q) | Q(username__icontains=q))
    return render(request, 'panel.html', {
        'rows': rows, 'q': q,
        'n_users': User.objects.count(),
        'n_subjects': Subject.objects.count(),
        'n_reqs': Requirement.objects.count(),
        'n_missing': sum(1 for r in Requirement.objects.all() if r.state == 'Missing'),
    })


def _save_account(request, person):
    name = request.POST.get('name', '').strip()[:150]
    email = request.POST.get('email', '').strip().lower()
    pw = request.POST.get('password', '')
    try:
        validate_email(email)
    except ValidationError:
        email = ''
    if not name or not email:
        messages.error(request, 'Enter a name and a valid email.')
    elif User.objects.filter(username=email).exclude(pk=person.pk).exists():
        messages.error(request, 'That email is already used by another account.')
    elif pw and len(pw) < 6:
        messages.error(request, 'Password must be at least 6 characters.')
    else:
        person.first_name, person.username, person.email = name, email, email
        if pw:
            person.set_password(pw)
        person.save()
        EmailCode.objects.filter(user=person).delete()
        if pw and person == request.user:
            update_session_auth_hash(request, person)    # stay signed in
        messages.success(request, 'Account updated.')


@staff_only
def user_detail(request, pk):
    person = get_object_or_404(User, pk=pk)
    me = person == request.user
    if request.method == 'POST':
        a = request.POST.get('action')
        name = request.POST.get('name', '').strip()[:120]
        sid = request.POST.get('sid', '')
        sub = Subject.objects.filter(user=person, pk=sid).first() if sid.isdigit() else None
        if a == 'account':
            _save_account(request, person)
        elif a == 'add_subject' and name:
            Subject.objects.create(user=person, name=name)
            messages.success(request, 'Subject added.')
        elif a == 'rename_subject' and sub and name:
            sub.name = name
            sub.save()
            messages.success(request, 'Subject renamed.')
        elif a == 'delete_subject' and sub:
            sub.delete()
            messages.success(request, 'Subject deleted.')
        elif a == 'block' and not me and person.last_login:
            person.is_active = not person.is_active
            person.save()
            messages.success(request, 'Account unblocked.' if person.is_active else 'Account blocked.')
        elif a == 'admin' and not me and person.username != TESTER_EMAIL:
            person.is_staff = not person.is_staff
            if not person.is_staff:
                person.is_superuser = False
            person.save()
            messages.success(request, 'Admin access updated.')
        elif a == 'delete' and not me:
            person.delete()
            messages.success(request, 'Account deleted.')
            return redirect('panel')
        return redirect('panel_user', pk=pk)
    return render(request, 'panel_user.html', {
        'person': person, 'me': me, 'tester': person.username == TESTER_EMAIL,
        'subjects': person.subject_set.annotate(total=Count('requirements'))})


@staff_only
def subject(request, pk):
    sub = get_object_or_404(Subject.objects.select_related('user'), pk=pk)
    if request.method == 'POST':
        a = request.POST.get('action')
        title = request.POST.get('title', '').strip()[:160]
        due = parse_date(request.POST.get('due', '') or '')
        notes = request.POST.get('notes', '').strip()[:255]
        status = request.POST.get('status')
        rid = request.POST.get('rid', '')
        r = sub.requirements.filter(pk=rid).first() if rid.isdigit() else None
        if a == 'save' and title and due:
            r = r or Requirement(subject=sub)
            r.title, r.due_date, r.notes = title, due, notes
            r.save()
            messages.success(request, 'Requirement saved.')
        elif a == 'status' and r and status in STATUSES:
            r.set_status(status)
            r.save()
            messages.success(request, 'Status updated.')
        elif a == 'delete' and r:
            r.delete()
            messages.success(request, 'Requirement deleted.')
        return redirect('panel_subject', pk=pk)
    edit_id = request.GET.get('edit', '')
    edit = sub.requirements.filter(pk=edit_id).first() if edit_id.isdigit() else None
    return render(request, 'panel_subject.html', {
        'sub': sub, 'reqs': sub.requirements.all(), 'edit': edit, 'statuses': STATUSES})


@staff_only
def requirements(request):
    q = request.GET.get('q', '').strip()
    st = request.GET.get('status', '')
    rows = [r for r in Requirement.objects.select_related('subject__user')
            if (not st or r.state == st)
            and (not q or q.lower() in f'{r.title} {r.subject.name} {r.subject.user.username}'.lower())]
    return render(request, 'panel_reqs.html', {'rows': rows, 'q': q, 'st': st, 'statuses': STATUSES})