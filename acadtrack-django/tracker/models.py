from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone


class Subject(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    name = models.CharField(max_length=120)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class Requirement(models.Model):
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE, related_name='requirements')
    title = models.CharField(max_length=160)
    due_date = models.DateField()
    status = models.CharField(max_length=10, default='Pending')  # Pending, Done, Missing
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ['due_date']

    @property
    def state(self):
        # A pending requirement past its due date counts as Missing.
        if self.status == 'Pending' and self.due_date < timezone.localdate():
            return 'Missing'
        return self.status

    @property
    def due_note(self):
        st = self.state
        if st == 'Done':
            return ''
        d = (self.due_date - timezone.localdate()).days
        if d < 0:
            return 'Overdue'
        if st == 'Pending' and d == 0:
            return 'Due today'
        if st == 'Pending' and d <= 3:
            return f'Due in {d} day' + ('s' if d > 1 else '')
        return ''

    @property
    def row_class(self):
        if self.state == 'Missing':
            return 'late'
        return 'soon' if self.due_note else ''