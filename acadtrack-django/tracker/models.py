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
    completed_at = models.DateField(null=True, blank=True)   # day it was marked Done

    class Meta:
        ordering = ['due_date']

    def set_status(self, status):
        if status != 'Done':
            self.completed_at = None
        elif self.status != 'Done':
            self.completed_at = timezone.localdate()
        self.status = status

    @property
    def missed(self):
        """For the model: never finished in time, including finished late."""
        if self.completed_at and self.completed_at > self.due_date:
            return True
        return self.state == 'Missing'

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


class EmailCode(models.Model):
    """The one login code currently waiting for a user. Only its hash is stored."""
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    code_hash = models.CharField(max_length=128)
    sent_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)