from django.urls import path

from . import listing, views

urlpatterns = [
    path("services/<str:service_id>/trust", listing.trust, name="service-trust"),
    path("photos/<int:photo_id>", listing.photo, name="service-photo"),
    path("waitlist", listing.join_waitlist, name="waitlist"),
    path("places", views.places, name="catalog-places"),
    path("lexicon", views.lexicon, name="catalog-lexicon"),
    path("featured", views.featured, name="catalog-featured"),
    path("search", views.search, name="catalog-search"),
    path("occurrences/<str:occurrence_id>/tracking", views.tracking, name="catalog-tracking"),
    path("occurrences/<str:occurrence_id>/seatmap", views.seatmap, name="catalog-seatmap"),
]
