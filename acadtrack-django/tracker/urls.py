from django.urls import path
from . import decision, views

urlpatterns = [
    path('', views.landing, name='landing'),
    path('login/', views.login_view, name='login'),
    path('register/', views.register, name='register'),
    path('verify/<uidb64>/<token>/', views.verify, name='verify'),
    path('resend/', views.resend, name='resend'),
    path('logout/', views.logout_view, name='logout'),
    path('tester/', views.tester, name='tester'),
    path('done/<int:pk>/', views.mark_done, name='mark_done'),
    path('home/', views.dashboard, name='dashboard'),
    path('subject/<int:pk>/', views.subject_detail, name='subject'),
    path('all/', views.all_requirements, name='all'),
    path('calendar/', views.calendar_view, name='calendar'),
    path('summary/', views.summary, name='summary'),
    path('focus/', decision.focus_view, name='focus'),
    path('focus/sample/', decision.sample_view, name='focus_sample'),
    path('focus/clear/', decision.clear_view, name='focus_clear'),
]