from django.urls import path

from . import views

urlpatterns = [
    path("live/flights", views.live_flights, name="live-flights"),
    path("live/alerts", views.my_alerts, name="live-alerts"),
    path("occurrences/<str:occurrence_id>/status", views.occurrence_status, name="live-status"),
    path("occurrences/<str:occurrence_id>/stream", views.occurrence_stream, name="live-stream"),
]
