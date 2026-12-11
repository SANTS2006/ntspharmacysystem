from django.urls import path

from . import plan_views, views

urlpatterns = [
    path("plans/", plan_views.PlanListCreateView.as_view()),
    path("plans/<int:pk>/", plan_views.PlanDetailView.as_view()),
    path("plans/<int:pk>/price/", plan_views.PlanPriceView.as_view()),
    path("plans/<int:pk>/state/", plan_views.PlanStateView.as_view()),
    path("plans/<int:pk>/subscribers/", plan_views.PlanSubscribersView.as_view()),
    path("plans/<int:pk>/migrate/", plan_views.PlanMigrateView.as_view()),
    path("invoices/", views.InvoiceListView.as_view()),
    path("invoices/issue/", views.IssueInvoiceView.as_view()),
    path("invoices/<int:pk>/pay/", views.PayView.as_view()),
    path("invoices/<int:pk>/refund/", views.RefundView.as_view()),
    path("invoices/<int:pk>/void/", views.VoidView.as_view()),
    path("revenue/", views.RevenueSummaryView.as_view()),
]
