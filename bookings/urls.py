from django.urls import path

from . import reviews, split, views

urlpatterns = [
    path("reviews", reviews.create_review, name="reviews-create"),
    path("shares/<str:token>", split.share_detail, name="share-detail"),
    path("shares/<str:token>/pay", split.share_pay, name="share-pay"),
    path("payments/verify", views.verify_payment, name="payments-verify"),
    path("payments/stripe/webhook", views.stripe_webhook, name="payments-stripe-webhook"),
    path("dev/stripe/simulate", views.stripe_simulate, name="dev-stripe-simulate"),
    path("bookings/mine", views.my_bookings, name="bookings-mine"),
    path("bookings/<str:booking_id>/rescue", views.booking_rescue, name="bookings-rescue"),
    path("bookings/lookup", views.lookup_booking, name="bookings-lookup"),
    path("bookings", views.create_booking, name="bookings-create"),
]
