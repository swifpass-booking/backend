from django.urls import path

from . import views

urlpatterns = [
    path("scan/manifest", views.manifest, name="scan-manifest"),
    path("scan/redeem", views.redeem, name="scan-redeem"),
    path("scan/occurrences", views.occurrences, name="scan-occurrences"),
    path("scan/stats", views.stats, name="scan-stats"),
    path("scan/history", views.history, name="scan-history"),
]
