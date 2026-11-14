# apps/people/urls.py
from django.urls import include, path
from . import views
from . import views_reports as r

urlpatterns = [
    path('add/', views.StudentCreateView.as_view(), name='student-add'),
    path('<int:pk>/invite/', views.GenerateClaimCodeView.as_view(), name='student-generate-claim'),
    # enrolment scope
    path('<int:pk>/enroll/', views.EnrollTrackView.as_view(), name='student-enroll'),
    path('<int:pk>/enroll/<int:track_id>/', views.EnrollDeliveryView.as_view(), name='student-enroll-delivery'),
    path('learn/<int:enrollment_id>/', views.LessonView.as_view(), name='student-lesson'),
    path('learn/<int:enrollment_id>/complete/', views.MarkLessonCompleteView.as_view(), name='student-lesson-complete'),
    # TRS related
    path('learn/<int:enrollment_id>/assess/<int:assessment_id>/', views.SubmitAssessmentView.as_view(), name='student-submit-assessment'),
    path('<int:pk>/trs/', views.TRSProfileView.as_view(), name='student-trs-profile'),
    # lesson resume
    path('learn/<int:enrollment_id>/resume/', views.ResumeEnrollmentView.as_view(), name='student-resume-enrollment'),
    # apps/people/urls.py
    path('link/', views.LinkChildView.as_view(), name='student-link-child'),
    path('<int:pk>/invite-parent/', views.GenerateGuardianInviteView.as_view(), name='student-generate-guardian-invite'),
    # apps/people/urls.py — add
    path('invoices/<int:pk>/', views.InvoiceView.as_view(), name='invoice-detail'),
    # apps/people/urls.py — add
    path('roster/', views.BulkRosterView.as_view(), name='student-bulk-roster'),
    # instructor specific views
    path('teach/', include('apps.people.teach_urls')),
    # 
    path('<int:pk>/reports/', r.ReportListView.as_view(), name='student-reports'),
    path('reports/<int:report_id>/', r.ReportDetailView.as_view(), name='report-detail'),
    path('reports/<int:report_id>/share/', r.ReportShareView.as_view(), name='report-share'),
    # 
    path('mine/', views.MyChildrenView.as_view(), name='my-children'),
]