from django.urls import path
from . import decision, panel, views

urlpatterns = [
    path('', views.landing, name='landing'),
    path('login/', views.login_view, name='login'),
    path('register/', views.register, name='register'),
    path('code/', views.code_view, name='code'),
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
    path('manage/', panel.users, name='panel'),
    path('manage/user/<int:pk>/', panel.user_detail, name='panel_user'),
    path('manage/subject/<int:pk>/', panel.subject, name='panel_subject'),
    path('manage/requirements/', panel.requirements, name='panel_reqs'),
]