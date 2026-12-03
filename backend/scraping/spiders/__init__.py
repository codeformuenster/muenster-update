"""General spider functionality."""

import logging

import bleach
import scrapy
from asgiref.sync import sync_to_async
from django.db import transaction
from django.utils import timezone
from geopy import Point
from geopy.adapters import URLLibAdapter
from geopy.exc import (
    GeocoderAuthenticationFailure,
    GeocoderInsufficientPrivileges,
    GeocoderQueryError,
    GeocoderQuotaExceeded,
    GeocoderServiceError,
)
from geopy.extra.rate_limiter import RateLimiter
from geopy.geocoders import Nominatim
from scrapy import signals
from scrapy.exceptions import DropItem
from w3lib.html import remove_tags_with_content

from events.models import Event, EventSource, Location, Organizer
from scraping.models import ScrapeRun

logger = logging.getLogger(__name__)

REDIRECT_STATUS_CODES = {301, 302, 303, 307, 308}


def _count_response_statuses(stats, statuses):
    total = 0
    for key, value in stats.items():
        if not key.startswith("downloader/response_status_count/"):
            continue
        try:
            status = int(key.rsplit("/", 1)[-1])
        except ValueError:
            continue
        if status in statuses:
            total += value
    return total


def scrape_metrics(stats):
    return {
        "items_scraped": stats.get("item_scraped_count", 0),
        "request_count": stats.get("downloader/request_count", 0),
        "response_count": stats.get("downloader/response_count", 0),
        "redirect_count": _count_response_statuses(stats, REDIRECT_STATUS_CODES),
        "http_error_count": _count_response_statuses(stats, range(400, 600)),
        "spider_error_count": stats.get("spider_exceptions/count", 0),
    }


class SpiderDefaultsPipeline:
    def __init__(self, crawler=None):
        self.crawler = crawler

    @classmethod
    def from_crawler(cls, crawler):
        return cls(crawler=crawler)

    def process_item(self, item, spider=None):
        spider = spider or self.crawler.spider
        for k, v in spider.defaults.items():
            item.setdefault(k, v)
        return item


class SanitizeHTMLPipeline:
    """Removes HTML tags from specified fields and ensures all other fields
    contain no HTML tags."""

    # Event fields to sanitize HTML from - dictionary values are a list of
    # allowed tags. All other fields are expected to be clean of HTML, and
    # items will be rejected if they contain unexpected HTML
    SANITIZE_FIELDS = {
        "description": [],
        "formatted_description": [
            "b",
            "br",
            "em",
            "i",
            "li",
            "p",
            "span",
            "strong",
            "ul",
        ],
    }

    def process_item(self, item, spider=None):  # skipcq: PYL-W0613
        if "description" in item:
            if item["description"]:
                # bleach would strip the tags but keep their content, e.g.
                # the JSON data of an embedded calendar widget
                item["description"] = remove_tags_with_content(item["description"], which_ones=("script", "style"))
            item["formatted_description"] = item["description"]
        for field in list(item):
            if not isinstance(item[field], str):
                continue
            cleaned_value = bleach.clean(
                item[field],
                tags=self.SANITIZE_FIELDS.get(field, []),
                strip=True,
            )
            if field in self.SANITIZE_FIELDS:
                item[field] = cleaned_value
            elif item[field] != cleaned_value.replace("&amp;", "&"):
                # The replace may seem quick-and-dirty-ish but it's the same
                # thing bleach does internally when checking HTML attributes
                logger.error(
                    "Item contains unexpected HTML in field '%s': %s",
                    field,
                    item,
                )
                raise DropItem(f"Unexpected HTML in {field}")
        return item


class DatabaseExportPipeline:
    # Nominatim allows at most one request per second. Failed requests are
    # not retried (unlike geopy's default RequestsAdapter, URLLibAdapter does
    # not retry either), so its servers are not overloaded. All spiders of a
    # crawl save their items in the same thread (sync_to_async), so they share
    # the rate limit.
    geocode = RateLimiter(
        Nominatim(
            user_agent="muenster-update (+https://muenster-update.de/)",
            timeout=10,
            adapter_factory=URLLibAdapter,
        ).geocode,
        min_delay_seconds=1,
        max_retries=0,
        swallow_exceptions=False,
    )
    # Stop only for the rest of this spider if Nominatim blocks us or asks us
    # to slow down. Transient errors are retried for the next location.
    geocoding_stopped = False
    stop_geocoding_errors = (
        GeocoderAuthenticationFailure,
        GeocoderInsufficientPrivileges,
        GeocoderQuotaExceeded,
    )

    def __init__(self):
        self.geocoding_stopped = False

    @sync_to_async
    def _save_item(self, item):
        return self.save_item(item)

    def save_item(self, item):
        if not item.get("location"):
            # Event.location is required, and there is nothing to geocode
            raise DropItem("Event without location")
        with transaction.atomic():
            values = item.copy()
            # Coordinates of the location, if the source has them
            lat, lon = values.pop("lat", None), values.pop("lon", None)

            # check if location is in DB. if not, geocode and add.
            try:
                location_description = item["location"]
                location = Location.objects.get(description=location_description)
                if location.lat is None:
                    if lat is not None and lon is not None:
                        location.lat, location.lon = lat, lon
                        location.geometry_source = item["source"]
                        location.save()
                    else:
                        location = self.geocode_location(location_description, location)
                values["location"] = location
            except Location.DoesNotExist:
                if lat is not None and lon is not None:
                    values["location"], _ = Location.objects.get_or_create(
                        description=location_description,
                        geometry_source=item["source"],
                        lat=lat,
                        lon=lon,
                    )
                else:
                    values["location"] = self.geocode_location(location_description)

            if item["organizer"]:
                values["organizer"], _ = Organizer.objects.get_or_create(name=item["organizer"])
            values["source"], _ = EventSource.objects.get_or_create(name=item["source"])
            try:
                event = Event.objects.get(
                    source=values["source"],
                    source_event_id=values["source_event_id"],
                )
            except Event.DoesNotExist:
                event = Event()
            for k, v in values.items():
                if k not in event.dirty_fields:
                    setattr(event, k, v)
            event.save()
        return item

    def geocode_location(self, description, location=None):
        # Locations without coordinates are retried when a later crawl sees
        # them again, unless Nominatim blocked us during this spider.
        result = None
        if not self.geocoding_stopped:
            logger.debug(f"Geocoding description {description}...")
            try:
                result = self.geocode(
                    query=description,
                    viewbox=[Point(51.8375, 7.471), Point(52.061, 7.775)],
                )
            except GeocoderQueryError as e:
                # Only this query failed
                logger.warning("Geocoding %s failed: %s", description, e)
            except self.stop_geocoding_errors as e:
                logger.warning(
                    "Geocoding %s failed, stopping geocoding for this spider: %s",
                    description,
                    e,
                )
                self.geocoding_stopped = True
            except GeocoderServiceError as e:
                logger.warning("Geocoding %s failed, will retry later: %s", description, e)
        if location is None:
            location, _ = Location.objects.get_or_create(description=description)
        if result:
            # write location to database
            location.lat = result.latitude
            location.lon = result.longitude
            location.geometry_source = "Nominatim"
            location.save()
        return location

    async def process_item(self, item, spider=None):
        return await self._save_item(item)


class EventSpider(scrapy.Spider):
    scrape_run = None

    @classmethod
    def from_crawler(cls, crawler, *args, **kwargs):
        spider = super().from_crawler(crawler, *args, **kwargs)
        crawler.signals.connect(spider._record_run_started, signals.spider_opened)
        crawler.signals.connect(spider._record_run_finished, signals.spider_closed)
        return spider

    @sync_to_async
    def _create_scrape_run(self, spider):
        return ScrapeRun.objects.create(
            scraper=spider.name,
            status=ScrapeRun.Status.RUNNING,
        )

    async def _record_run_started(self, spider):
        self.scrape_run = await self._create_scrape_run(spider)

    @sync_to_async
    def _save_scrape_run(self, reason, metrics, failed, error):
        self.scrape_run.status = ScrapeRun.Status.FAILED if failed else ScrapeRun.Status.SUCCESS
        self.scrape_run.finished_at = timezone.now()
        self.scrape_run.finish_reason = reason
        if error and not self.scrape_run.error_message:
            self.scrape_run.error_message = str(error)
        for field, value in metrics.items():
            setattr(self.scrape_run, field, value)
        self.scrape_run.save()

    async def _record_run_finished(self, spider, reason, error=None, **kwargs):
        if self.scrape_run is None:
            return
        stats = spider.crawler.stats.get_stats()
        metrics = scrape_metrics(stats)
        failed = bool(stats.get("finish_reason_error")) or reason != "finished" or metrics["spider_error_count"] > 0
        await self._save_scrape_run(reason, metrics, failed, error)

    async def start(self):
        for request in self.start_requests():
            yield request

    custom_settings = {
        "ITEM_PIPELINES": {
            "scraping.spiders.SpiderDefaultsPipeline": 100,
            "scraping.spiders.SanitizeHTMLPipeline": 200,
            "scraping.spiders.DatabaseExportPipeline": 900,
        },
        "CLOSESPIDER_ERRORCOUNT": 1,
        # Some sources block Scrapy's default user agent (e.g. yesticket.org)
        "USER_AGENT": "muenster-update (+https://muenster-update.de/)",
    }

    defaults = {}

    def handle_error(self, failure):
        raise Exception("Scrapy returned the following error:", failure)
