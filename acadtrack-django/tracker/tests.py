from datetime import timedelta

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import decision
from .models import Requirement, Subject


class DecisionTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('sam', password='pw')
        self.subject = Subject.objects.create(user=self.user, name='Math')
        self.today = timezone.localdate()

    def add(self, title, days, status='Pending', notes=''):
        return Requirement.objects.create(subject=self.subject, title=title, status=status, notes=notes,
                                          due_date=self.today + timedelta(days=days))

    def test_rules_used_with_little_history(self):
        self.add('Quiz', 2)
        result = decision.rank(self.user)
        self.assertFalse(result['ml'])
        self.assertEqual(len(result['items']), 1)

    def test_sooner_deadline_ranks_first(self):
        self.add('Worksheet', 12)
        near = self.add('Quiz', 1)
        self.assertEqual(decision.rank(self.user)['items'][0]['r'], near)

    def test_overdue_is_do_now(self):
        self.add('Late quiz', -2)
        item = decision.rank(self.user)['items'][0]
        self.assertEqual(item['action'], 'Do now')

    def test_own_outcome_does_not_leak_into_features(self):
        done = self.add('Quiz', -5, status='Done')
        feats = decision._features([done])
        # nothing earlier to learn from, so the subject rate is just the neutral 50%
        self.assertAlmostEqual(feats[done.pk][decision.SUBJECT], 0.5)

    def test_recent_form_only_looks_at_earlier_requirements(self):
        a = self.add('A', -10, status='Done')
        b = self.add('B', -5, status='Pending')       # past due, so Missing
        feats = decision._features([a, b])
        self.assertAlmostEqual(feats[a.pk][decision.RECENT], 0.5)   # nothing before A
        self.assertGreater(feats[b.pk][decision.RECENT], 0.5)       # A was finished

    def test_crowded_deadlines_are_counted(self):
        a, b, c = self.add('A', 5), self.add('B', 6), self.add('C', 30)
        feats = decision._features([a, b, c])
        self.assertEqual(feats[a.pk][decision.CROWD], 1.0)
        self.assertEqual(feats[c.pk][decision.CROWD], 0.0)

    def test_results_are_cached_until_data_changes(self):
        self.add('Quiz', 2)
        decision.rank(self.user)
        calls = []
        original = decision._train
        decision._train = lambda *a, **k: calls.append(1) or original(*a, **k)
        try:
            decision.rank(self.user)           # same data: served from cache
            self.assertEqual(calls, [])
            self.add('Exam', 4)
            decision.rank(self.user)           # data changed: retrained
            self.assertEqual(len(calls), 1)
        finally:
            decision._train = original

    def test_focus_page_requires_login_and_renders(self):
        self.assertEqual(self.client.get(reverse('focus')).status_code, 302)
        self.client.login(username='sam', password='pw')
        self.assertEqual(self.client.get(reverse('focus')).status_code, 200)

    def test_sample_history_trains_a_validated_model(self):
        self.client.login(username='sam', password='pw')
        self.client.post(reverse('focus_sample'))
        response = self.client.get(reverse('focus'))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['ml'])
        self.assertGreaterEqual(response.context['quality']['auc'], decision.MIN_AUC)