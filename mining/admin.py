from django.contrib import admin

from .models import Poi


@admin.register(Poi)
class PoiAdmin(admin.ModelAdmin):
    list_display = ("name", "city", "kind", "price_min", "price_max", "rating", "price_source", "notable")
    list_editable = ("price_min", "price_max", "rating", "price_source")
    list_filter = ("city", "kind", "notable")
    search_fields = ("name",)
