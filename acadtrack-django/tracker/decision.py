"""Decision support: ranks what a student should do next.

A logistic-regression model (scikit-learn) learns from the student's own past
requirements (finished on time vs missed or late). Its estimate of the chance of
missing each pending one is blended with simple rules, and that risk is combined
with how close the deadline is to give a priority score.

How much the model counts is chosen by cross-validation on the student's own
history: 0% (rules only), 25%, 50%, 75% or 100%, whichever predicts requirements
it has not seen best. So it takes over gradually, only as far as it helps.
"""
import hashlib
import math
import random
import re
from bisect import bisect_left, bisect_right
from datetime import timedelta
from itertools import groupby

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.shortcuts import redirect, render
from django.utils import timezone

from .models import Requirement, Subject

try:
    import numpy as np
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import StratifiedKFold
    from sklearn.preprocessing import StandardScaler
    ML_OK = True
except ImportError:
    ML_OK = False

MIN_HISTORY = 10        # past requirements needed before the model is used
MIN_EACH = 3            # examples needed of both finished and missed
BLEND = (0.0, 0.25, 0.5, 0.75, 1.0)   # share given to the model, tried by cross-validation
HALF_LIFE = 120         # days: older history counts for less (habits change)
RECENT_N = 5            # how many earlier requirements make up "recent form"
PRIOR = 2               # smoothing strength for finish rates
C_GRID = (0.03, 0.1, 0.3, 1.0)           # regularisation strengths tried by cross-validation
CACHE_SECONDS = 3600
SAMPLE = '[Sample] '    # prefix for demo subjects
HEAVY = ('report', 'project', 'exam', 'paper', 'thesis', 'defense', 'presentation',
         'proposal', 'research', 'case study', 'sprint', 'mockup', 'documentation', 'final')

# Order of the numbers in each feature list (see _features).
SUBJECT, RECENT, CROWD, HEAVY_TITLE, NOTES, WEEKEND = range(6)


# ---------- features ----------
def _heavy(title):
    # whole words only, so "example" is not read as "exam"
    return 1.0 if re.search(r'\b(' + '|'.join(HEAVY) + r')s?\b', title.lower()) else 0.0


def _features(reqs):
    """pk -> [subject finish rate, recent finish rate, crowded deadlines,
    heavy title, notes length, weekend].

    History is time-aware: a requirement only "knows" about requirements that
    were due BEFORE it, exactly like when the model predicts a pending one.
    (Leave-one-out rates look similar but leak the answer backwards: inside a
    subject, finished items always get a lower rate than missed ones, which
    teaches the model the opposite of the truth.)

    Finish rates are smoothed toward the student's overall rate, so a subject
    with little history borrows from the rest instead of starting at 50%.
    """
    resolved = sorted((r for r in reqs if r.state != 'Pending'), key=lambda r: (r.due_date, r.pk))
    res_dates = [r.due_date for r in resolved]
    all_dates = sorted(r.due_date for r in reqs)

    subj = {}                 # subject id -> [finished, resolved] among requirements due earlier
    tot = [0, 0]              # the same for all subjects together
    out = {}
    for due, day in groupby(sorted(reqs, key=lambda r: (r.due_date, r.pk)), key=lambda r: r.due_date):
        day = list(day)
        for r in day:
            done, total = subj.get(r.subject_id, (0, 0))
            overall = (tot[0] + 1) / (tot[1] + 2)
            subject_rate = (done + PRIOR * overall) / (total + PRIOR)

            i = bisect_left(res_dates, due)
            earlier = resolved[max(0, i - RECENT_N):i]
            recent_rate = (sum(1 for e in earlier if not e.missed) + PRIOR * overall) / (len(earlier) + PRIOR)

            lo = bisect_left(all_dates, due - timedelta(days=3))
            hi = bisect_right(all_dates, due + timedelta(days=3))
            crowd = hi - lo - 1                  # minus the requirement itself

            out[r.pk] = [subject_rate, recent_rate, float(crowd), _heavy(r.title),
                         float(len(r.notes)), 1.0 if due.weekday() >= 5 else 0.0]
        for r in day:                            # today's outcomes only count for later days
            if r.state != 'Pending':
                s_ = subj.setdefault(r.subject_id, [0, 0])
                s_[1] += 1
                tot[1] += 1
                if not r.missed:
                    s_[0] += 1
                    tot[0] += 1
    return out


# ---------- training ----------
def _fit(X, y, w, C):
    sc = StandardScaler().fit(X)
    clf = LogisticRegression(C=C, max_iter=500).fit(sc.transform(X), y, sample_weight=w)
    return sc, clf


def _out_of_fold(X, y, w, C, splits):
    """Predict every row with a model that never saw that row."""
    pred = np.zeros(len(y))
    for tr, te in StratifiedKFold(n_splits=splits, shuffle=True, random_state=0).split(X, y):
        sc, clf = _fit(X[tr], y[tr], w[tr], C)
        pred[te] = clf.predict_proba(sc.transform(X[te]))[:, 1]
    return pred


def _log_loss(y, p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def _train(reqs, feats, today):
    """Returns ((scaler, model, share) or None, (n, n_done, n_missed), message, quality or None)."""
    # Only deadlines that have passed. A future one can only be "Done" so far,
    # which would make the student look more reliable than they are.
    rows = [r for r in reqs if r.state != 'Pending' and r.due_date < today]
    y_list = [1 if r.missed else 0 for r in rows]
    info = (len(rows), y_list.count(0), y_list.count(1))
    if not ML_OK:
        return None, info, 'scikit-learn is not installed, so simple rules are used. Run: pip install scikit-learn', None
    if len(rows) < MIN_HISTORY:
        return None, info, (f'Needs at least {MIN_HISTORY} past requirements to learn from. '
                            f'You have {len(rows)}. Using simple rules for now.'), None
    if min(info[1], info[2]) < MIN_EACH:
        return None, info, (f'Needs examples of both finished and missed requirements (at least {MIN_EACH} of each). '
                            'Using simple rules for now.'), None

    X = np.array([feats[r.pk] for r in rows])
    y = np.array(y_list)
    w = np.array([0.5 ** ((today - r.due_date).days / HALF_LIFE) for r in rows])
    rules = np.array([_rule_risk(feats[r.pk]) for r in rows])
    splits = min(5, info[1], info[2])

    # pick the regularisation and model share that predict unseen requirements best
    best = None
    for C in C_GRID:
        oof = _out_of_fold(X, y, w, C, splits)
        for share in BLEND:
            p = (1 - share) * rules + share * oof
            loss = _log_loss(y, p)
            if best is None or loss < best[0]:
                best = (loss, C, share, p)
    _, C, share, p = best

    quality = {
        'share': round(100 * share),
        'accuracy': round(100 * float(np.mean((p >= 0.5) == y))),
        'baseline': round(100 * max(y.mean(), 1 - y.mean())),   # accuracy of always guessing the common outcome
    }
    if share == 0:
        return None, info, 'The model does not yet predict your history better than the simple rules, so those are used.', None
    return (*_fit(X, y, w, C), share), info, '', quality


def _cached_train(user, reqs, feats, today):
    """Training is cheap but not free, so reuse it until the student's data changes."""
    raw = repr([(r.pk, r.status, str(r.due_date), str(r.completed_at), r.title, r.notes) for r in reqs]) + str(today)
    key = f'acadtrack-model-{user.pk}-{hashlib.sha256(raw.encode()).hexdigest()}'
    hit = cache.get(key)
    if hit is not None:
        return hit
    result = _train(reqs, feats, today)
    cache.set(key, result, CACHE_SECONDS)
    return result


# ---------- risk and reasons ----------
def _rule_risk(f):
    form = 0.6 * f[SUBJECT] + 0.4 * f[RECENT]
    p = (1 - form) + min(f[CROWD] * 0.05, 0.2) + 0.1 * f[HEAVY_TITLE] + 0.05 * f[WEEKEND]
    return min(max(p, 0.05), 0.95)


def _reasons(r, f, contrib):
    if contrib is None:
        contrib = [(0.5 - f[SUBJECT]) * 2, (0.5 - f[RECENT]) * 2, f[CROWD] * 0.4,
                   f[HEAVY_TITLE] * 0.5, f[NOTES] / 255, f[WEEKEND] * 0.3]
    texts = [
        f'Only {round(f[SUBJECT] * 100)}% of your past {r.subject.name} requirements were finished',
        f'You finished only {round(f[RECENT] * 100)}% of your most recent requirements',
        f'{int(f[CROWD])} other deadline{"" if f[CROWD] == 1 else "s"} fall within 3 days of this one',
        'The title suggests a bigger task (report, project, exam)',
        'It has long notes, which usually means more to do',
        'It is due on a weekend',
    ]
    valid = [f[SUBJECT] < 0.75, f[RECENT] < 0.6, f[CROWD] >= 1, f[HEAVY_TITLE] == 1,
             f[NOTES] >= 60, f[WEEKEND] == 1]
    order = sorted(range(len(texts)), key=lambda i: contrib[i], reverse=True)
    out = [texts[i] for i in order if valid[i] and contrib[i] > 0.1][:2]
    return out or ['Looks manageable based on your history']


# ---------- ranking ----------
def rank(user):
    today = timezone.localdate()
    reqs = list(Requirement.objects.filter(subject__user=user).select_related('subject'))
    feats = _features(reqs)
    model, (n, n_done, n_miss), why, quality = _cached_train(user, reqs, feats, today)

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
            sc, clf, share = model
            xs = sc.transform(np.array([f]))
            risk = (1 - share) * _rule_risk(f) + share * float(clf.predict_proba(xs)[0][1])
            contrib = list(xs[0] * clf.coef_[0])
        else:
            risk, contrib = _rule_risk(f), None

        if overdue:
            score, action, level = 100, 'Do now', 'now'
            reasons = ['Past its due date. Finish it or talk to your instructor.']
            when = (f'Overdue by {-days} day{"" if days == -1 else "s"}' if days < 0 else 'Marked as missing')
        else:
            # bigger tasks need a head start, so their urgency builds up earlier
            urgency = math.exp(-days / (4 + 3 * f[HEAVY_TITLE]))
            score = round(100 * (0.6 * urgency + 0.4 * risk))
            action, level = (('Start today', 'high') if score >= 55 else
                             ('Do this week', 'mid') if score >= 30 else ('Can wait', 'low'))
            reasons = _reasons(r, f, contrib)
            if days <= 3 and reasons == ['Looks manageable based on your history']:
                reasons = ['The deadline is very close']
            when = 'Due today' if days == 0 else 'Due tomorrow' if days == 1 else f'Due in {days} days'
        items.append({'r': r, 'days': days, 'overdue': overdue, 'score': score, 'risk': round(risk * 100),
                      'action': action, 'level': level, 'reasons': reasons, 'when': when})

    items.sort(key=lambda i: (-i['score'], i['r'].due_date))
    return {'items': items, 'crunches': _crunches(items), 'ml': model is not None, 'quality': quality,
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
        for n in range(1, 25):
            is_heavy = rnd.random() < 0.4
            due = today - timedelta(days=rnd.randint(4, 110))
            p = b + (0.25 if is_heavy else 0) + (0.10 if due.weekday() >= 5 else 0)
            status = 'Pending' if rnd.random() < p else 'Done'   # past + Pending counts as missed
            notes = 'Check the instructions on the class portal' if is_heavy and rnd.random() < 0.5 else ''
            Requirement.objects.create(subject=s, title=f'{rnd.choice(heavy if is_heavy else light)} {n}',
                                       due_date=due, status=status, notes=notes)
        for k in range(2):
            Requirement.objects.create(subject=s, title=f'{rnd.choice(light + heavy)} {25 + k}',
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