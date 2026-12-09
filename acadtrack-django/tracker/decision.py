"""Decision support: ranks what a student should do next.

A logistic-regression model (scikit-learn) learns from the student's own past
requirements (finished vs missed) and estimates the chance of missing each
pending one. That risk is combined with how close the deadline is to give a
priority score. With too little history it falls back to simple rules.
"""
import math
import random
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.utils import timezone

from .models import Requirement, Subject

try:
    import numpy as np
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler
    ML_OK = True
except ImportError:
    ML_OK = False

MIN_HISTORY = 10      # past requirements needed before the model is used
SAMPLE = '[Sample] '  # prefix for demo subjects
HEAVY = ('report', 'project', 'exam', 'paper', 'thesis', 'defense', 'presentation',
         'proposal', 'research', 'case study', 'sprint', 'mockup', 'documentation', 'final')


# ---------- features ----------
def _heavy(title):
    t = title.lower()
    return 1.0 if any(w in t for w in HEAVY) else 0.0


def _features(reqs):
    """pk -> [subject finish rate, crowded deadlines, heavy title, notes length, weekend]"""
    stats = {}
    for r in reqs:
        if r.state != 'Pending':
            s = stats.setdefault(r.subject_id, [0, 0])
            s[1] += 1
            if r.state == 'Done':
                s[0] += 1
    dates = [(r.pk, r.due_date) for r in reqs]
    out = {}
    for r in reqs:
        done, total = stats.get(r.subject_id, [0, 0])
        if r.state != 'Pending':          # leave itself out so its own outcome does not leak
            total -= 1
            done -= 1 if r.state == 'Done' else 0
        rate = (done + 1) / (total + 2)   # smoothed finish rate
        crowd = sum(1 for pk, d in dates if pk != r.pk and abs((d - r.due_date).days) <= 3)
        out[r.pk] = [rate, float(crowd), _heavy(r.title), float(len(r.notes)),
                     1.0 if r.due_date.weekday() >= 5 else 0.0]
    return out


def _train(reqs, feats):
    rows = [r for r in reqs if r.state != 'Pending']
    y = [1 if r.state == 'Missing' else 0 for r in rows]
    info = (len(rows), y.count(0), y.count(1))
    if not ML_OK:
        return None, info, 'scikit-learn is not installed, so simple rules are used. Run: pip install scikit-learn'
    if len(rows) < MIN_HISTORY:
        return None, info, (f'Needs at least {MIN_HISTORY} finished or missed requirements to learn from. '
                            f'You have {len(rows)}. Using simple rules for now.')
    if min(info[1], info[2]) < 3:
        return None, info, ('Needs examples of both finished and missed requirements (at least 3 of each). '
                            'Using simple rules for now.')
    X = np.array([feats[r.pk] for r in rows])
    sc = StandardScaler().fit(X)
    clf = LogisticRegression(C=1.0, max_iter=500).fit(sc.transform(X), y)
    return (sc, clf), info, ''


def _rule_risk(f):
    p = (1 - f[0]) + min(f[1] * 0.05, 0.2) + 0.1 * f[2] + 0.05 * f[4]
    return min(max(p, 0.05), 0.95)


def _reasons(r, f, contrib):
    if contrib is None:
        contrib = [(0.5 - f[0]) * 2, f[1] * 0.4, f[2] * 0.5, f[3] / 255, f[4] * 0.3]
    texts = [
        f'Only {round(f[0] * 100)}% of your past {r.subject.name} requirements were finished',
        f'{int(f[1])} other deadline{"" if f[1] == 1 else "s"} fall within 3 days of this one',
        'The title suggests a bigger task (report, project, exam)',
        'It has long notes, which usually means more to do',
        'It is due on a weekend',
    ]
    valid = [f[0] < 0.75, f[1] >= 1, f[2] == 1, f[3] >= 60, f[4] == 1]
    order = sorted(range(5), key=lambda i: contrib[i], reverse=True)
    out = [texts[i] for i in order if valid[i] and contrib[i] > 0.1][:2]
    return out or ['Looks manageable based on your history']


# ---------- ranking ----------
def rank(user):
    today = timezone.localdate()
    reqs = list(Requirement.objects.filter(subject__user=user).select_related('subject'))
    feats = _features(reqs)
    model, (n, n_done, n_miss), why = _train(reqs, feats)

    items = []
    for r in reqs:
        if r.status == 'Done':
            continue
        f = feats[r.pk]
        days = (r.due_date - today).days
        overdue = days < 0 or r.status == 'Missing'
        if overdue and days < -14:       # missed long ago: kept as history for the model, not shown
            continue
        if model:
            sc, clf = model
            xs = sc.transform(np.array([f]))
            risk = float(clf.predict_proba(xs)[0][1])
            contrib = list(xs[0] * clf.coef_[0])
        else:
            risk, contrib = _rule_risk(f), None

        if overdue:
            score, action, level = 100, 'Do now', 'now'
            reasons = ['Past its due date. Finish it or talk to your instructor.']
            when = (f'Overdue by {-days} day{"" if days == -1 else "s"}' if days < 0 else 'Marked as missing')
        else:
            urgency = math.exp(-days / 4)
            score = round(100 * (0.6 * urgency + 0.4 * risk))
            action, level = (('Start today', 'high') if score >= 55 else
                             ('Do this week', 'mid') if score >= 30 else ('Can wait', 'low'))
            reasons = _reasons(r, f, contrib)
            when = 'Due today' if days == 0 else 'Due tomorrow' if days == 1 else f'Due in {days} days'
        items.append({'r': r, 'days': days, 'overdue': overdue, 'score': score, 'risk': round(risk * 100),
                      'action': action, 'level': level, 'reasons': reasons, 'when': when})

    items.sort(key=lambda i: (-i['score'], i['r'].due_date))
    return {'items': items, 'crunches': _crunches(items), 'ml': model is not None,
            'n': n, 'n_done': n_done, 'n_miss': n_miss, 'why': why}


def _crunches(items):
    """Warn when 3 or more deadlines land within 4 days of each other."""
    pend = sorted((i['r'] for i in items if not i['overdue']), key=lambda r: r.due_date)
    groups, cur = [], []
    for r in pend:
        if cur and (r.due_date - cur[0].due_date).days > 3:
            groups.append(cur)
            cur = []
        cur.append(r)
    if cur:
        groups.append(cur)
    return [{'count': len(g), 'start': g[0].due_date, 'end': g[-1].due_date, 'titles': [r.title for r in g]}
            for g in groups if len(g) >= 3]


# ---------- demo data ----------
def _make_sample(user):
    rnd = random.Random(42)
    today = timezone.localdate()
    light = ['Quiz', 'Worksheet', 'Lab activity', 'Exercise', 'Reading']
    heavy = ['Project report', 'Midterm exam', 'Research paper', 'Case study', 'Presentation']
    base = {'Networking': 0.50, 'Data Structures': 0.15, 'Software Engineering': 0.30}
    for name, b in base.items():
        s = Subject.objects.create(user=user, name=SAMPLE + name)
        for n in range(1, 15):
            is_heavy = rnd.random() < 0.4
            due = today - timedelta(days=rnd.randint(4, 110))
            p = b + (0.25 if is_heavy else 0) + (0.10 if due.weekday() >= 5 else 0)
            status = 'Pending' if rnd.random() < p else 'Done'   # past + Pending counts as missed
            notes = 'Check the instructions on the class portal' if is_heavy and rnd.random() < 0.5 else ''
            Requirement.objects.create(subject=s, title=f'{rnd.choice(heavy if is_heavy else light)} {n}',
                                       due_date=due, status=status, notes=notes)
        for k in range(2):
            Requirement.objects.create(subject=s, title=f'{rnd.choice(light + heavy)} {15 + k}',
                                       due_date=today + timedelta(days=rnd.randint(1, 12)))


# ---------- views ----------
@login_required
def focus_view(request):
    ctx = rank(request.user)
    ctx['has_sample'] = Subject.objects.filter(user=request.user, name__startswith=SAMPLE).exists()
    return render(request, 'focus.html', ctx)


@login_required
def sample_view(request):
    if request.method == 'POST':
        if Subject.objects.filter(user=request.user, name__startswith=SAMPLE).exists():
            messages.error(request, 'Sample history is already loaded.')
        else:
            _make_sample(request.user)
            messages.success(request, 'Sample history loaded. The model can now learn from it.')
    return redirect('focus')


@login_required
def clear_view(request):
    if request.method == 'POST':
        Subject.objects.filter(user=request.user, name__startswith=SAMPLE).delete()
        messages.success(request, 'Sample history removed.')
    return redirect('focus')