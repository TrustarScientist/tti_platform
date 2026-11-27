from django.urls import path

from . import views

urlpatterns = [
    path('', views.home, name='cbt-home'),
    path('lookup/', views.lookup, name='cbt-lookup'),
    path('start/', views.start, name='cbt-start'),
    path('resume/', views.resume, name='cbt-resume'),
    path('answer/', views.answer, name='cbt-answer'),
    path('leave/', views.leave, name='cbt-leave'),
    path('submit/', views.submit, name='cbt-submit'),
]
