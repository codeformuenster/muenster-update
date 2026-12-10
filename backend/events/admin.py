from django.contrib import admin

from .models import Event, Location


@admin.register(Event)
class SalesAdmin(admin.ModelAdmin):
    list_display = [
        "id",
        "name",
        "start_date",
        "location",
        "organizer",
        "source",
        "visible",
    ]
    list_display_links = ["id", "name"]
    list_filter = ["location", "organizer", "source", "visible"]
    search_fields = ["id", "name"]


@admin.register(Location)
class LocationAdmin(admin.ModelAdmin):
    list_display = [
        "id",
        "description",
        "geometry_status",
        "geometry_source",
        "geocode_attempts",
        "last_geocode_attempt",
        "lat",
        "lon",
    ]
    list_display_links = ["id", "description"]
    list_filter = ["geometry_status", "geometry_source"]
    search_fields = ["description"]
