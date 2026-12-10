"""General spider functionality."""

import logging
import random
import re
import threading
import time
from datetime import timedelta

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
    GeocoderParseError,
    GeocoderQueryError,
    GeocoderQuotaExceeded,
    GeocoderServiceError,
)
from geopy.geocoders import Nominatim
from scrapy import signals
from scrapy.exceptions import DropItem
from w3lib.html import remove_tags_with_content

from events.models import Event, EventSource, Location, Organizer
from scraping.models import ScrapeRun

logger = logging.getLogger(__name__)

REDIRECT_STATUS_CODES = {301, 302, 303, 307, 308}
NOMINATIM_USER_AGENT = "muenster-update (+https://muenster-update.de/)"
NOMINATIM_MIN_DELAY_SECONDS = 1.0
GEOCODE_NOT_FOUND_TTL = timedelta(days=30)
GEOCODE_MAX_TRANSIENT_RETRIES = 2
GEOCODE_TRANSIENT_BACKOFF_SECONDS = 2
GEOCODE_FAILED_BASE_BACKOFF_SECONDS = 900
GEOCODE_MAX_FAILED_BACKOFF_SECONDS = 86400
GEOCODE_MAX_BACKOFF_EXPONENT = 20


class _SharedRateLimiter:
    """Process-wide minimum delay between calls across pipeline instances."""

    def __init__(self, min_delay_seconds):
        self.min_delay_seconds = min_delay_seconds
        self._lock = threading.Lock()
        self._last_call = None

    def __call__(self, fn, *args, **kwargs):
        with self._lock:
            if self._last_call is not None:
                wait = self.min_delay_seconds - (time.monotonic() - self._last_call)
                if wait > 0:
                    time.sleep(wait)
            try:
                return fn(*args, **kwargs)
            finally:
                self._last_call = time.monotonic()


_nominatim_rate_limiter = _SharedRateLimiter(NOMINATIM_MIN_DELAY_SECONDS)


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


def _city_pattern(city):
    escaped = re.escape(city)
    for src, alt in (
        ("ü", "(?:ü|ue)"),
        ("Ü", "(?:Ü|Ue|UE)"),
        ("ä", "(?:ä|ae)"),
        ("Ä", "(?:Ä|Ae|AE)"),
        ("ö", "(?:ö|oe)"),
        ("Ö", "(?:Ö|Oe|OE)"),
        ("ß", "(?:ß|ss)"),
    ):
        escaped = escaped.replace(src, alt)
    return escaped


class DatabaseExportPipeline:
    # Nominatim allows at most one request per second across the process.
    # Each pipeline instance keeps its own stopped/failed state and geocoder
    # wrapper, while sharing the process-wide rate limiter for actual HTTP calls.
    stop_geocoding_errors = (
        GeocoderAuthenticationFailure,
        GeocoderInsufficientPrivileges,
        GeocoderQuotaExceeded,
    )

    def __init__(self, crawler=None):
        self.crawler = crawler
        self.geocoding_stopped = False
        self.failed_locations: set[str] = set()
        self.not_found_ttl = GEOCODE_NOT_FOUND_TTL
        self.max_transient_retries = GEOCODE_MAX_TRANSIENT_RETRIES
        self.transient_backoff_seconds = GEOCODE_TRANSIENT_BACKOFF_SECONDS
        self.failed_backoff_seconds = GEOCODE_FAILED_BASE_BACKOFF_SECONDS
        nominatim = Nominatim(
            user_agent=NOMINATIM_USER_AGENT,
            timeout=10,
            adapter_factory=URLLibAdapter,
        )

        def _geocode(*args, **kwargs):
            return _nominatim_rate_limiter(nominatim.geocode, *args, **kwargs)

        self.geocode = _geocode

    @classmethod
    def from_crawler(cls, crawler):
        return cls(crawler=crawler)

    def stat(self, key, value=1):
        if self.crawler is not None:
            self.crawler.stats.inc_value(key, value)

    @sync_to_async
    def _save_item(self, item, spider):
        return self.save_item(item, spider=spider)

    def _resolve_location(self, location_description, source, lat, lon, geocode_city):
        try:
            location = Location.objects.get(description=location_description)
            if location.lat is None or location.lon is None:
                if lat is not None and lon is not None:
                    location.lat, location.lon = lat, lon
                    location.geometry_source = source
                    location.geometry_status = Location.GeometryStatus.SOURCE
                    location.geocode_attempts = 0
                    location.last_geocode_attempt = None
                    location.save()
                    self.stat("geocoding/backfilled_from_source")
                else:
                    location = self.geocode_location(location_description, location, city=geocode_city)
            return location
        except Location.DoesNotExist:
            if lat is not None and lon is not None:
                defaults = {
                    "geometry_source": source,
                    "geometry_status": Location.GeometryStatus.SOURCE,
                    "lat": lat,
                    "lon": lon,
                }
                location, _ = Location.objects.get_or_create(
                    description=location_description,
                    defaults=defaults,
                )
                self.stat("geocoding/backfilled_from_source")
                return location
            return self.geocode_location(location_description, city=geocode_city)

    def save_item(self, item, spider=None):
        location_description = (item.get("location") or "").strip()
        if not location_description:
            # Event.location is required, and there is nothing to geocode
            raise DropItem("Event without location")
        geocode_city = getattr(spider, "geocode_city", None)
        values = item.copy()
        # Coordinates of the location, if the source has them
        lat, lon = values.pop("lat", None), values.pop("lon", None)
        # Resolve and geocode outside the event transaction so slow Nominatim calls
        # do not hold DB locks and geocode state persists even if event.save() fails.
        values["location"] = self._resolve_location(
            location_description,
            item["source"],
            lat,
            lon,
            geocode_city,
        )

        with transaction.atomic():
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

    @staticmethod
    def normalize_geocode_description(description, city=None):
        if not description:
            return description
        text = description.replace("\n", ", ")
        parts = [re.sub(r"\s+", " ", part).strip(" ,") for part in text.split(",")]
        parts = [part for part in parts if part]
        deduped = []
        seen = set()
        for part in parts:
            key = part.casefold()
            if key not in seen:
                seen.add(key)
                deduped.append(part)
        if city and deduped:
            city_pat = _city_pattern(city)
            city_only_re = re.compile(rf"^{city_pat}$", re.IGNORECASE)
            zip_city_re = re.compile(rf"^\d{{5}}\s+{city_pat}$", re.IGNORECASE)
            city_word_re = re.compile(rf"\b{city_pat}\b", re.IGNORECASE)
            if any(zip_city_re.fullmatch(part) for part in deduped):
                # Drop redundant bare city parts when postal code + city is already present.
                filtered = [part for part in deduped if not city_only_re.fullmatch(part)]
                if filtered:
                    deduped = filtered
            normalized = ", ".join(deduped)
            has_postcode = bool(re.search(r"\b\d{5}\b", normalized))
            if normalized and not has_postcode and not city_word_re.search(normalized):
                normalized = f"{normalized}, {city}"
            return normalized
        return ", ".join(deduped)

    @staticmethod
    def fallback_geocode_query(query):
        if not query:
            return None
        parts = [part.strip() for part in query.split(",") if part.strip()]
        if len(parts) < 2 or re.search(r"\d", parts[0]):
            return None
        rest = parts[1:]
        has_street_with_number = any(re.search(r"\d", p) and not re.match(r"^\d{5}(?:\s|$)", p) for p in rest)
        has_street_and_postcode = len(rest) >= 2 and any(re.match(r"^\d{5}(?:\s|$)", p) for p in rest[1:])
        if has_street_with_number or has_street_and_postcode:
            return ", ".join(rest)
        return None

    def geocode_backoff_remaining(self, location):
        attempts = location.geocode_attempts or 0
        last_attempt = location.last_geocode_attempt
        status = location.geometry_status
        if not attempts or last_attempt is None:
            return None
        if status == Location.GeometryStatus.NOT_FOUND:
            delay = self.not_found_ttl
        elif status == Location.GeometryStatus.FAILED:
            exponent = min(max(attempts - 1, 0), GEOCODE_MAX_BACKOFF_EXPONENT)
            delay = timedelta(
                seconds=min(
                    self.failed_backoff_seconds * (2**exponent),
                    GEOCODE_MAX_FAILED_BACKOFF_SECONDS,
                )
            )
        else:
            return None
        remaining = (last_attempt + delay) - timezone.now()
        return remaining if remaining.total_seconds() > 0 else None

    def _mark_geocode_result(self, location, status, *, lat=None, lon=None, source=None):
        if lat is not None and lon is not None:
            location.lat = lat
            location.lon = lon
        if source is not None:
            location.geometry_source = source
        location.geometry_status = status
        location.geocode_attempts = (location.geocode_attempts or 0) + 1
        location.last_geocode_attempt = timezone.now()
        location.save()
        return location

    def _geocode_with_retries(self, query):
        attempts = self.max_transient_retries + 1
        for attempt in range(attempts):
            self.stat("geocoding/attempts")
            logger.debug("Geocoding description %s (attempt %s/%s)...", query, attempt + 1, attempts)
            try:
                result = self.geocode(
                    query=query,
                    viewbox=[Point(51.8375, 7.471), Point(52.061, 7.775)],
                )
            except GeocoderQueryError as e:
                logger.warning("Geocoding %s returned no result: %s", query, e)
                return "not_found", None
            except self.stop_geocoding_errors as e:
                logger.warning(
                    "Geocoding %s failed, stopping geocoding for this spider: %s",
                    query,
                    e,
                )
                self.geocoding_stopped = True
                self.stat("geocoding/service_errors")
                self.stat("geocoding/stopped")
                return "stopped", None
            except (GeocoderServiceError, GeocoderParseError) as e:
                self.stat("geocoding/service_errors")
                if attempt < attempts - 1:
                    delay = self.transient_backoff_seconds * (2**attempt) + random.uniform(0, 0.25)
                    logger.warning(
                        "Geocoding %s failed (%s/%s), retrying in %.2fs: %s",
                        query,
                        attempt + 1,
                        attempts,
                        delay,
                        e,
                    )
                    time.sleep(delay)
                    continue
                logger.warning("Geocoding %s failed, will retry later: %s", query, e)
                return "failed", None

            if result:
                return "ok", result
            return "not_found", None

        return "failed", None

    def geocode_location(self, description, location=None, *, city=None):
        # Locations without coordinates are retried when a later crawl sees
        # them again, unless Nominatim blocked us during this spider.
        if location is None:
            location, _ = Location.objects.get_or_create(description=description)
        if location.lat is not None and location.lon is not None:
            return location

        remaining = self.geocode_backoff_remaining(location)
        if description in self.failed_locations or remaining is not None:
            self.stat("geocoding/skipped_backoff")
            logger.debug("Skipping geocoding for %s for %s more", description, remaining)
            return location

        if self.geocoding_stopped:
            self.stat("geocoding/skipped_stopped")
            return location

        query = self.normalize_geocode_description(description, city)
        outcome, result = self._geocode_with_retries(query)
        if outcome == "not_found":
            fallback = self.fallback_geocode_query(query)
            if fallback:
                outcome, result = self._geocode_with_retries(fallback)

        if outcome == "ok":
            self.stat("geocoding/success")
            return self._mark_geocode_result(
                location,
                Location.GeometryStatus.RESOLVED,
                lat=result.latitude,
                lon=result.longitude,
                source="Nominatim",
            )
        if outcome == "not_found":
            self.stat("geocoding/not_found")
            return self._mark_geocode_result(location, Location.GeometryStatus.NOT_FOUND)
        if outcome == "failed":
            self.failed_locations.add(description)
            return self._mark_geocode_result(location, Location.GeometryStatus.FAILED)
        return location

    async def process_item(self, item, spider=None):
        return await self._save_item(item, spider)


class EventSpider(scrapy.Spider):
    scrape_run = None
    # City appended to geocoding queries when the source's location has none.
    # Concrete spiders (or their base classes) set this; sources covering
    # several cities leave it None because their locations already name one.
    geocode_city: str | None = None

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
