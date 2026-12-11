from django.urls import path

from apps.accounts import platform_staff_views as psv

from . import record_views as rv
from . import views

urlpatterns = [
    path("pharmacies/<int:pk>/purge/", views.PurgeView.as_view()),
    path("records/", rv.RecordsView.as_view()),
    path("records/removed/", rv.RemovedRecordsView.as_view()),
    path("records/<str:module>/<int:pk>/", rv.RecordEditView.as_view()),
    path("records/<str:module>/<int:pk>/delete/", rv.RecordStateView.as_view()),
    path("records/<str:module>/<int:pk>/restore/", rv.RecordRestoreView.as_view()),
    path("staff/", psv.PlatformStaffView.as_view(), name="platform-staff"),
    path("staff/<int:pk>/", psv.PlatformStaffDetailView.as_view(), name="platform-staff-detail"),
    path("dashboard/", views.PlatformDashboardView.as_view(), name="platform-dashboard"),
    path("pharmacies/<int:pk>/overview/", views.PharmacyDetailExtrasView.as_view(), name="pharmacy-overview"),
    path("pharmacies/", views.PharmacyListCreateView.as_view(), name="pharmacy-list"),
    path("pharmacies/<int:pk>/", views.PharmacyDetailView.as_view(), name="pharmacy-detail"),
    path("pharmacies/<int:pk>/suspend/", views.SuspendView.as_view(), name="pharmacy-suspend"),
    path("pharmacies/<int:pk>/activate/", views.ActivateView.as_view(), name="pharmacy-activate"),
    path("pharmacies/<int:pk>/delete/", views.DeleteView.as_view(), name="pharmacy-delete"),
    path("pharmacies/<int:pk>/restore/", views.RestoreView.as_view(), name="pharmacy-restore"),
    path("pharmacies/<int:pk>/history/", views.StatusHistoryView.as_view(), name="pharmacy-history"),
]
