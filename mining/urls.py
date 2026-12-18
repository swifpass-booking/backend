from django.urls import path

from . import views

urlpatterns = [path("market/<str:kind>", views.market, name="market"), path("pois", views.pois, name="pois")]
