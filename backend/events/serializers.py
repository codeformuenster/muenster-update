from rest_framework import serializers

from scraping.models import ScrapeRun

from . import links
from .models import Event, EventSource, Location, Organizer


class EventSerializer(serializers.ModelSerializer):
    external_link = serializers.SerializerMethodField(
        help_text=(
            "Signed redirect link to the event website, relative to the API "
            "base URL (null if the event has no usable website)"
        ),
    )

    class Meta:
        model = Event
        exclude = ["dirty_fields", "visible"]
        extra_fields = ["images"]
        depth = 1

    def get_field_names(self, declared_fields, info):
        return super().get_field_names(declared_fields, info) + self.Meta.extra_fields

    def get_external_link(self, obj) -> str:
        return links.external_link(obj.url)


class EventSourceSerializer(serializers.ModelSerializer):
    class Meta:
        model = EventSource
        fields = "__all__"


class LocationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Location
        fields = "__all__"


class OrganizerSerializer(serializers.ModelSerializer):
    class Meta:
        model = Organizer
        fields = "__all__"


class ScrapeRunSerializer(serializers.ModelSerializer):
    duration_seconds = serializers.SerializerMethodField(
        help_text="Duration of the scrape run in seconds",
    )

    class Meta:
        model = ScrapeRun
        fields = [
            "id",
            "scraper",
            "status",
            "started_at",
            "finished_at",
            "duration_seconds",
            "items_scraped",
            "request_count",
            "response_count",
            "redirect_count",
            "http_error_count",
            "spider_error_count",
            "finish_reason",
            "error_message",
        ]

    def get_duration_seconds(self, obj):
        return obj.duration_seconds
