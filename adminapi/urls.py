from django.urls import path

from . import selfserve, views

urlpatterns = [
    *[
        path(f"{scope}/{route}", getattr(selfserve, f"{scope}_{name}"), name=f"{scope}-{name}")
        for scope in ("company", "admin")
        for route, name in (
            ("services", "services"),
            ("trips", "add_trip"),
            ("trips/<str:occurrence_id>", "trip"),
            ("trips/<str:occurrence_id>/departed", "departed"),
            ("services/<str:service_id>/photos", "add_photo"),
            ("photos/<int:photo_id>", "delete_photo"),
            ("demand", "demand"),
        )
    ],
    path("admin/stats", views.stats, name="admin-stats"),
    path("admin/companies", views.companies, name="admin-companies"),
    path("company/dashboard", views.company_dashboard, name="company-dashboard"),
    path("company/occurrences", views.company_occurrences, name="company-occurrences"),
    path("admin/occurrences/<str:occurrence_id>/cancel", views.cancel_occurrence, name="admin-occurrence-cancel"),
    path("company/occurrences/<str:occurrence_id>/cancel", views.company_cancel_occurrence, name="company-occurrence-cancel"),
    path("admin/bookings/<str:booking_id>", views.booking_detail, name="admin-booking"),
    path("company/bookings", views.company_bookings, name="company-bookings"),
    path("company/bookings/<str:booking_id>", views.company_booking_detail, name="company-booking"),
    path("admin/users", views.users, name="admin-users"),
    path("admin/occurrences", views.occurrences, name="admin-occurrences"),
    path("admin/bookings", views.bookings, name="admin-bookings"),
    path("admin/bookings/<str:booking_id>/refund", views.refund, name="admin-booking-refund"),
]
