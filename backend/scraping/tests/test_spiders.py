import asyncio
import json
import os
import unittest
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, unquote

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase

from geopy.exc import GeocoderParseError, GeocoderQueryError, GeocoderRateLimited, GeocoderTimedOut
from django.utils import timezone

from scrapy import signals
from scrapy.exceptions import CloseSpider, DropItem
from scrapy.http import Request, TextResponse, XmlResponse
from scrapy.settings import Settings
from scrapy.spiderloader import SpiderLoader

from events.models import Event, EventSource, Location, Organizer
from scraping.models import ScrapeRun
from scraping.spiders import (
    DatabaseExportPipeline,
    EventSpider,
    SanitizeHTMLPipeline,
    SpiderDefaultsPipeline,
    scrape_metrics,
)
from scraping.spiders.ics import ICalendarSpider, str_or_none
from scraping.spiders.ics.coerde_events import CoerdeEventsSpider
from scraping.spiders.ics.ekvw_ms import EkvwMsSpider
from scraping.spiders.ics.f24_kultur import F24KulturSpider
from scraping.spiders.ics.kulturbahnhof_hiltrup import KulturbahnhofHiltrupSpider
from scraping.spiders.ics.peng_impro import PengImproSpider
from scraping.spiders.k3 import K3Spider
from scraping.spiders.muensterland import MuensterlandSpider
from scraping.spiders.muensterland_ev import MuensterlandEvSpider
from scraping.spiders.stadt_muenster_veranstaltungskalender import (
    StadtMuensterKalenderSpider,
)
from scraping.spiders.tribe import TIME_ZONE as TRIBE_TIME_ZONE
from scraping.spiders.tribe import TribeEventsSpider
from scraping.spiders.tribe.hafenkaeserei import HafenkaesereiSpider
from scraping.spiders.tribe.hotjazzclub import HotJazzClubSpider
from scraping.spiders.tribe.kshg import KshgSpider
from scraping.spiders.tribe.skaters_palace import SkatersPalaceSpider

FIXTURES = Path(__file__).parent / "fixtures"
K3_URL = "http://download.k3.de/OpenData/Open_Data_Veranstaltungen_von_k3_stadtfuehrungen_FMPXMLRESULT.xml"

ICS_SNAPSHOTS = (
    (
        PengImproSpider,
        "peng_impro.ics",
        "Stark-Strom-Impro",
        date(2026, 11, 30),
    ),
)

MINIMAL_ICS = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:minimal@example.test
DTSTART:20261201T100000Z
DTEND:20261201T110000Z
SUMMARY:Minimal
END:VEVENT
END:VCALENDAR
"""


# The ICS export of The Events Calendar has at most 30 events, so sites using
# the plugin are read with TribeEventsSpider. These sites have only the
# export, not the REST API.
TRIBE_ICS_WITHOUT_API = {"st_liudger_ms"}
TRIBE_ICS_URL = r"[?&](ical=1|post_type=tribe_events)\b"


def fixture(name):
    return (FIXTURES / name).read_bytes()


async def collect_async(async_iterable):
    return [item async for item in async_iterable]


def start_requests(spider):
    return asyncio.run(collect_async(spider.start()))


class StatusRecordingSpider(EventSpider):
    name = "dummy"


def xml_response(name, url="http://example.test/feed.xml"):
    return XmlResponse(url, body=fixture(name))


def json_response(name, url="http://example.test/feed.json"):
    return TextResponse(url, body=fixture(name))


def ics_event(*properties):
    return "\n".join(("BEGIN:VEVENT", *properties, "END:VEVENT"))


def ics_response(*events, url="http://example.test/events.ics"):
    body = "\n".join(("BEGIN:VCALENDAR", "VERSION:2.0", *events, "END:VCALENDAR", ""))
    return TextResponse(url, body=body.encode("utf-8"), encoding="utf-8")


class SpiderDiscoveryTests(unittest.TestCase):
    def test_all_spiders_are_discoverable_once(self):
        loader = SpiderLoader(Settings({"SPIDER_MODULES": ["scraping.spiders"]}))
        names = loader.list()
        self.assertEqual(
            set(names),
            {
                "alzheimer_ms",
                "bennohaus",
                "cactus_theater",
                "coerde_events",
                "ekvw_ms",
                "f24_kultur",
                "fade_club",
                "friedenskapelle",
                "fusion_club",
                "hafenkaeserei",
                "hawerkamp",
                "heaven",
                "hotjazzclub",
                "impro005",
                "k3",
                "kshg",
                "kulturbahnhof_hiltrup",
                "muensterland",
                "muensterland_ev",
                "peng_impro",
                "rare_guitar",
                "repaircafe_ms",
                "rieselfelder",
                "seniorenvertretung_ms",
                "skaters_palace",
                "stadt_muenster_kalender",
                "stattreisen",
                "st_liudger_ms",
                "studierendenwerk_ms",
                "wolbeck",
            },
        )
        self.assertEqual(len(names), len(set(names)))

    def test_crawl_rejects_unknown_spiders(self):
        with self.assertRaisesRegex(CommandError, "Unknown spider: missing"):
            call_command("crawl", "missing")


class SpiderConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.loader = SpiderLoader(Settings({"SPIDER_MODULES": ["scraping.spiders"]}))

    def test_ics_spiders_use_their_calendar_url(self):
        for name in self.loader.list():
            spider_class = self.loader.load(name)
            if not issubclass(spider_class, ICalendarSpider):
                continue
            with self.subTest(spider=name):
                spider = spider_class()
                self.assertEqual(start_requests(spider)[0].url, spider.ics_url)

    def test_tribe_spiders_use_their_base_url_and_date_range(self):
        today = datetime.now(TRIBE_TIME_ZONE).date()
        for name in self.loader.list():
            spider_class = self.loader.load(name)
            if not issubclass(spider_class, TribeEventsSpider):
                continue
            with self.subTest(spider=name):
                spider = spider_class()
                request = start_requests(spider)[0]
                self.assertTrue(request.url.startswith(f"{spider.base_url}/wp-json/tribe/events/v1/events?"))
                query = parse_qs(request.url.split("?", 1)[1])
                self.assertEqual(query["start_date"], [today.isoformat()])
                self.assertEqual(query["end_date"], [(today + timedelta(days=spider.days_ahead)).isoformat()])
                self.assertEqual(query["per_page"], ["50"])

    def test_tribe_start_uses_the_berlin_date(self):
        utc_now = datetime(2026, 12, 31, 23, 30, tzinfo=dt_timezone.utc)
        berlin_now = utc_now.astimezone(TRIBE_TIME_ZONE)

        with patch("scraping.spiders.tribe.datetime") as tribe_datetime:
            tribe_datetime.now.return_value = berlin_now
            request = start_requests(HafenkaesereiSpider())[0]

        tribe_datetime.now.assert_called_once_with(TRIBE_TIME_ZONE)
        query = parse_qs(request.url.split("?", 1)[1])
        self.assertEqual(query["start_date"], [berlin_now.date().isoformat()])

    def test_ics_spiders_do_not_use_the_tribe_export(self):
        for name in self.loader.list():
            spider_class = self.loader.load(name)
            if not issubclass(spider_class, ICalendarSpider) or name in TRIBE_ICS_WITHOUT_API:
                continue
            with self.subTest(spider=name):
                self.assertNotRegex(
                    spider_class.ics_url,
                    TRIBE_ICS_URL,
                    "The export has at most 30 events, use TribeEventsSpider",
                )

    def test_tribe_ics_exceptions_are_still_ics_spiders(self):
        for name in TRIBE_ICS_WITHOUT_API:
            with self.subTest(spider=name):
                spider_class = self.loader.load(name)
                if not issubclass(spider_class, ICalendarSpider):
                    self.fail(f"{name} is not an ICalendarSpider")
                self.assertRegex(spider_class.ics_url, TRIBE_ICS_URL)

    def test_sites_with_the_events_calendar_use_the_rest_api(self):
        # These spiders used the ICS export before
        for name in (
            "alzheimer_ms",
            "bennohaus",
            "fade_club",
            "fusion_club",
            "hafenkaeserei",
            "hawerkamp",
            "heaven",
            "impro005",
            "rare_guitar",
            "repaircafe_ms",
            "rieselfelder",
            "seniorenvertretung_ms",
            "studierendenwerk_ms",
        ):
            with self.subTest(spider=name):
                self.assertTrue(issubclass(self.loader.load(name), TribeEventsSpider))

    def test_every_spider_has_source_defaults(self):
        for name in self.loader.list():
            with self.subTest(spider=name):
                spider = cast(EventSpider, self.loader.load(name)())
                self.assertTrue(spider.defaults["source"])
                self.assertIn("source_license", spider.defaults)

    def test_geocode_city_is_configured_per_spider(self):
        self.assertIsNone(EventSpider.geocode_city)
        for name in self.loader.list():
            with self.subTest(spider=name):
                spider_class = cast(type[EventSpider], self.loader.load(name))
                self.assertIn(spider_class.geocode_city, {"Münster", None})
        self.assertIsNone(MuensterlandSpider.geocode_city)
        self.assertIsNone(MuensterlandEvSpider.geocode_city)
        self.assertEqual(K3Spider.geocode_city, "Münster")
        self.assertEqual(StadtMuensterKalenderSpider.geocode_city, "Münster")


class EventSpiderTests(unittest.TestCase):
    def test_start_yields_start_requests(self):
        class DummySpider(EventSpider):
            name = "dummy"

            def start_requests(self):
                yield Request("http://example.test/start")

        requests = asyncio.run(collect_async(DummySpider().start()))
        self.assertEqual(
            [request.url for request in requests],
            ["http://example.test/start"],
        )

    def test_all_spiders_yield_start_requests(self):
        loader = SpiderLoader(Settings({"SPIDER_MODULES": ["scraping.spiders"]}))
        credentials = {
            "MUENSTERLAND_API_TOKEN": "token",
            "DATENPORTAL_USER": "user",
            "DATENPORTAL_PASSWORD": "password",
        }
        with patch.dict(os.environ, credentials):
            for name in loader.list():
                with self.subTest(spider=name):
                    spider = loader.load(name)()
                    requests = asyncio.run(collect_async(spider.start()))
                    self.assertTrue(requests)
                    self.assertTrue(all(isinstance(request, Request) for request in requests))


class ScrapeMetricsTests(unittest.TestCase):
    def test_counts_items_requests_redirects_and_errors(self):
        stats = {
            "item_scraped_count": 4,
            "downloader/request_count": 6,
            "downloader/response_count": 6,
            "downloader/response_status_count/200": 2,
            "downloader/response_status_count/301": 1,
            "downloader/response_status_count/302": 1,
            "downloader/response_status_count/404": 1,
            "downloader/response_status_count/500": 1,
            "spider_exceptions/count": 1,
        }

        self.assertEqual(
            scrape_metrics(stats),
            {
                "items_scraped": 4,
                "request_count": 6,
                "response_count": 6,
                "redirect_count": 2,
                "http_error_count": 2,
                "spider_error_count": 1,
            },
        )


class ScrapeRunRecordingTests(unittest.IsolatedAsyncioTestCase):
    def test_from_crawler_connects_status_signals(self):
        class DummySpider(EventSpider):
            name = "dummy"

        crawler = MagicMock()
        spider = DummySpider()

        with patch("scrapy.Spider.from_crawler", return_value=spider):
            result = DummySpider.from_crawler(crawler)

        self.assertIs(result, spider)
        self.assertEqual(
            [call.args[1] for call in crawler.signals.connect.call_args_list],
            [signals.spider_opened, signals.spider_closed],
        )

    async def test_start_records_running_run(self):
        spider = StatusRecordingSpider()
        spider.name = "k3"
        run = ScrapeRun(scraper="k3")

        with patch.object(ScrapeRun.objects, "create", return_value=run) as create:
            await spider._record_run_started(spider)

        create.assert_called_once_with(
            scraper="k3",
            status=ScrapeRun.Status.RUNNING,
        )
        self.assertIs(spider.scrape_run, run)

    async def test_finish_records_success_metrics(self):
        stats = MagicMock()
        stats.get_stats.return_value = {
            "item_scraped_count": 4,
            "downloader/request_count": 6,
            "downloader/response_count": 6,
            "downloader/response_status_count/302": 2,
            "downloader/response_status_count/404": 1,
        }
        run = ScrapeRun(scraper="k3")
        run.save = MagicMock()
        spider = StatusRecordingSpider()
        spider.scrape_run = run
        spider.crawler = SimpleNamespace(stats=stats)

        await spider._record_run_finished(spider, "finished")

        self.assertEqual(run.status, ScrapeRun.Status.SUCCESS)
        self.assertEqual(run.finish_reason, "finished")
        self.assertEqual(run.items_scraped, 4)
        self.assertEqual(run.redirect_count, 2)
        self.assertEqual(run.http_error_count, 1)
        self.assertIsNotNone(run.finished_at)
        run.save.assert_called_once_with()

    async def test_finish_records_errors(self):
        stats = MagicMock()
        stats.get_stats.return_value = {
            "finish_reason_error": True,
            "spider_exceptions/count": 1,
        }
        run = ScrapeRun(scraper="k3")
        run.save = MagicMock()
        spider = StatusRecordingSpider()
        spider.scrape_run = run
        spider.crawler = SimpleNamespace(stats=stats)

        await spider._record_run_finished(spider, "closespider_errorcount", "boom")

        self.assertEqual(run.status, ScrapeRun.Status.FAILED)
        self.assertEqual(run.finish_reason, "closespider_errorcount")
        self.assertEqual(run.error_message, "boom")
        run.save.assert_called_once_with()


class ScrapeRunExportTests(unittest.IsolatedAsyncioTestCase):
    async def test_every_spider_records_its_run_and_metrics(self):
        loader = SpiderLoader(Settings({"SPIDER_MODULES": ["scraping.spiders"]}))
        stats = {
            "item_scraped_count": 4,
            "downloader/request_count": 6,
            "downloader/response_count": 6,
            "downloader/response_status_count/302": 2,
            "downloader/response_status_count/404": 1,
        }

        for name in loader.list():
            with self.subTest(spider=name):
                spider = cast(EventSpider, loader.load(name)())
                run = ScrapeRun(scraper=name)
                run.save = MagicMock()
                setattr(spider, "crawler", SimpleNamespace(stats=SimpleNamespace(get_stats=lambda: stats)))

                with patch.object(ScrapeRun.objects, "create", return_value=run) as create:
                    await spider._record_run_started(spider)
                await spider._record_run_finished(spider, "finished")

                create.assert_called_once_with(scraper=name, status=ScrapeRun.Status.RUNNING)
                self.assertEqual(run.status, ScrapeRun.Status.SUCCESS)
                self.assertEqual(run.finish_reason, "finished")
                self.assertEqual(run.items_scraped, 4)
                self.assertEqual(run.request_count, 6)
                self.assertEqual(run.response_count, 6)
                self.assertEqual(run.redirect_count, 2)
                self.assertEqual(run.http_error_count, 1)
                self.assertEqual(run.spider_error_count, 0)
                self.assertIsNotNone(run.finished_at)
                run.save.assert_called_once_with()


class PipelineTests(unittest.TestCase):
    def test_defaults_only_fill_missing_values(self):
        item = {"source": "custom"}
        spider = SimpleNamespace(defaults={"source": "default", "source_license": "CC BY 4.0"})
        self.assertEqual(
            SpiderDefaultsPipeline().process_item(item, spider),
            {"source": "custom", "source_license": "CC BY 4.0"},
        )

    def test_defaults_uses_crawler_spider_without_spider_arg(self):
        crawler = SimpleNamespace(spider=SimpleNamespace(defaults={"source": "default"}))
        pipeline = SpiderDefaultsPipeline.from_crawler(crawler)

        self.assertEqual(pipeline.process_item({}), {"source": "default"})

    def test_sanitize_keeps_allowed_tags_only_in_formatted_description(self):
        item = {"description": "<b>Safe</b><script>bad()</script>"}
        cleaned = SanitizeHTMLPipeline().process_item(item, object())
        self.assertEqual(cleaned["description"], "Safe")
        self.assertEqual(cleaned["formatted_description"], "<b>Safe</b>")

    def test_unexpected_html_in_plain_field_drops_item(self):
        with self.assertRaises(DropItem):
            SanitizeHTMLPipeline().process_item({"name": "<b>bad</b>"}, object())


class DatabaseExportPipelineTests(unittest.IsolatedAsyncioTestCase):
    async def test_process_item_awaits_sync_save(self):
        pipeline = DatabaseExportPipeline()
        item = {"source_event_id": "1"}
        with patch.object(pipeline, "_save_item", return_value=item) as save_item:
            result = await pipeline.process_item(item)

        self.assertIs(result, item)
        save_item.assert_called_once_with(item, None)


class DatabaseExportPipelineSaveTests(SimpleTestCase):
    def setUp(self):
        self.pipeline = DatabaseExportPipeline()
        self.location_manager = MagicMock()
        self.event_manager = MagicMock()
        self.source_manager = MagicMock()
        self.organizer_manager = MagicMock()
        self.saved_events = []
        self.created_locations = []

        def save_event(event, *args, **kwargs):
            self.saved_events.append(event)

        def save_location(location, *args, **kwargs):
            if not getattr(location, "pk", None):
                location.pk = len(self.created_locations) + 100

        self.event_save_patcher = patch.object(Event, "save", save_event)
        patches = (
            patch.object(Location, "objects", self.location_manager),
            patch.object(Event, "objects", self.event_manager),
            patch.object(EventSource, "objects", self.source_manager),
            patch.object(Organizer, "objects", self.organizer_manager),
            patch.object(Location, "save", save_location),
            patch("scraping.spiders.transaction.atomic"),
        )
        self.event_save_patcher.start()
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.event_save_patcher.stop)
        self.event_manager.get.side_effect = getattr(Event, "DoesNotExist")
        self.source_manager.get_or_create.return_value = (EventSource(name="Test source"), True)
        self.location_manager.get_or_create.side_effect = self.get_or_create_location

    def get_or_create_location(self, description=None, defaults=None, **kwargs):
        data = {}
        if description is not None:
            data["description"] = description
        data.update(defaults or {})
        data.update(kwargs)
        location = Location(**data)
        self.created_locations.append(location)
        return location, True

    def item(self, **overrides):
        item = {
            "source": "Test source",
            "source_event_id": "event-1",
            "name": "Event",
            "start_date": date(2026, 1, 1),
            "location": "Venue",
            "lat": None,
            "lon": None,
            "organizer": None,
        }
        item.update(overrides)
        return item

    def location(self):
        return Location(description="Venue")

    def saved_event(self):
        return self.saved_events[-1]

    def test_drops_items_without_location(self):
        for bad_location in ("", "   "):
            with self.subTest(location=bad_location):
                with self.assertRaisesMessage(DropItem, "Event without location"):
                    self.pipeline.save_item(self.item(location=bad_location))

    def test_backfills_missing_coordinates_from_the_source(self):
        location = self.location()
        self.location_manager.get.return_value = location

        self.pipeline.save_item(self.item(lat=51.96, lon=7.62))

        self.assertEqual((location.lat, location.lon), (51.96, 7.62))
        self.assertEqual(location.geometry_source, "Test source")
        self.assertIs(self.saved_event().location, location)

    def test_creates_locations_with_source_coordinates_without_geocoding(self):
        self.location_manager.get.side_effect = getattr(Location, "DoesNotExist")

        with patch.object(self.pipeline, "geocode") as geocode:
            self.pipeline.save_item(self.item(lat=51.96, lon=7.62))

        geocode.assert_not_called()
        location = self.created_locations[0]
        self.assertEqual((location.lat, location.lon), (51.96, 7.62))
        self.assertEqual(location.geometry_source, "Test source")

    def test_geocodes_new_locations(self):
        self.location_manager.get.side_effect = getattr(Location, "DoesNotExist")
        result = SimpleNamespace(latitude=51.96, longitude=7.62)

        with patch.object(self.pipeline, "geocode", return_value=result) as geocode:
            self.pipeline.save_item(self.item())

        geocode.assert_called_once()
        location = self.created_locations[0]
        self.assertEqual((location.lat, location.lon), (51.96, 7.62))
        self.assertEqual(location.geometry_source, "Nominatim")

    def test_retries_existing_locations_without_coordinates(self):
        location = self.location()
        self.location_manager.get.return_value = location
        result = SimpleNamespace(latitude=51.96, longitude=7.62)

        with patch.object(self.pipeline, "geocode", return_value=result) as geocode:
            self.pipeline.save_item(self.item())

        geocode.assert_called_once()
        self.assertEqual((location.lat, location.lon), (51.96, 7.62))
        self.assertEqual(location.geometry_source, "Nominatim")

    def test_query_errors_are_cached_as_not_found(self):
        self.location_manager.get.side_effect = getattr(Location, "DoesNotExist")

        with patch.object(self.pipeline, "geocode", side_effect=GeocoderQueryError("bad")):
            self.pipeline.save_item(self.item())

        self.assertIsNone(self.created_locations[0].lat)
        self.assertFalse(self.pipeline.geocoding_stopped)
        self.assertEqual(self.created_locations[0].geometry_status, Location.GeometryStatus.NOT_FOUND)
        self.assertEqual(self.created_locations[0].geocode_attempts, 1)
        self.assertIsNotNone(self.created_locations[0].last_geocode_attempt)

    def test_transient_service_errors_are_retried_with_backoff(self):
        self.location_manager.get.side_effect = getattr(Location, "DoesNotExist")
        result = SimpleNamespace(latitude=51.96, longitude=7.62)
        self.pipeline.transient_backoff_seconds = 0

        with patch("scraping.spiders.time.sleep") as sleep:
            with patch.object(
                self.pipeline,
                "geocode",
                side_effect=[GeocoderTimedOut("timeout"), result],
            ) as geocode:
                self.pipeline.save_item(self.item(location="First venue"))

        self.assertEqual(geocode.call_count, 2)
        sleep.assert_called_once()
        self.assertFalse(self.pipeline.geocoding_stopped)
        self.assertEqual(self.created_locations[0].lat, 51.96)
        self.assertEqual(self.created_locations[0].geometry_source, "Nominatim")
        self.assertEqual(self.created_locations[0].geometry_status, Location.GeometryStatus.RESOLVED)

    def test_rate_limits_stop_geocoding_for_the_rest_of_the_spider(self):
        self.location_manager.get.side_effect = getattr(Location, "DoesNotExist")

        with patch.object(
            self.pipeline,
            "geocode",
            side_effect=GeocoderRateLimited("slow down"),
        ) as geocode:
            self.pipeline.save_item(self.item(location="First venue"))
            self.pipeline.save_item(self.item(source_event_id="event-2", location="Second venue"))

        self.assertEqual(geocode.call_count, 1)
        self.assertTrue(self.pipeline.geocoding_stopped)
        self.assertIsNone(self.created_locations[0].lat)
        self.assertIsNone(self.created_locations[1].lat)

    def test_geocoder_state_is_not_shared_between_instances(self):
        crawler = SimpleNamespace(stats=MagicMock(), spider=SimpleNamespace(name="a"))
        p1 = DatabaseExportPipeline.from_crawler(crawler)
        p2 = DatabaseExportPipeline.from_crawler(crawler)
        p1.geocoding_stopped = True
        p1.failed_locations.add("Venue")
        self.assertFalse(p2.geocoding_stopped)
        self.assertNotIn("Venue", p2.failed_locations)
        self.assertIsNot(p1.geocode, p2.geocode)

    def test_shared_rate_limiter_enforces_delay_across_pipeline_instances(self):
        from scraping.spiders import _SharedRateLimiter

        limiter = _SharedRateLimiter(min_delay_seconds=1.0)
        with (
            patch("scraping.spiders._nominatim_rate_limiter", limiter),
            patch("scraping.spiders.Nominatim") as nominatim_cls,
            patch("scraping.spiders.time.monotonic", side_effect=[10.0, 10.2, 11.0]),
            patch("scraping.spiders.time.sleep") as sleep,
        ):
            nominatim_cls.return_value.geocode.return_value = SimpleNamespace(latitude=51.96, longitude=7.62)
            p1 = DatabaseExportPipeline()
            p2 = DatabaseExportPipeline()
            p1.geocode(query="A")
            p2.geocode(query="B")

        sleep.assert_called_once()
        self.assertAlmostEqual(sleep.call_args.args[0], 0.8)

    def test_geocode_persists_even_when_event_save_raises(self):
        self.location_manager.get.side_effect = getattr(Location, "DoesNotExist")
        result = SimpleNamespace(latitude=51.96, longitude=7.62)

        with (
            patch.object(self.pipeline, "geocode", return_value=result),
            patch.object(Event, "save", side_effect=RuntimeError("db error")),
        ):
            with self.assertRaises(RuntimeError):
                self.pipeline.save_item(self.item())

        self.assertEqual(self.created_locations[0].geometry_status, Location.GeometryStatus.RESOLVED)
        self.assertEqual(self.created_locations[0].lat, 51.96)

    def test_failed_transient_geocoding_is_cached_with_backoff(self):
        self.location_manager.get.side_effect = getattr(Location, "DoesNotExist")
        self.pipeline.max_transient_retries = 1
        self.pipeline.transient_backoff_seconds = 0
        with patch("scraping.spiders.time.sleep"):
            with patch.object(self.pipeline, "geocode", side_effect=GeocoderTimedOut("timeout")) as geocode:
                self.pipeline.save_item(self.item(location="Venue"))

        self.assertEqual(geocode.call_count, 2)
        location = self.created_locations[0]
        self.assertEqual(location.geometry_status, Location.GeometryStatus.FAILED)
        self.assertEqual(location.geocode_attempts, 1)

        # Same pipeline skips for the rest of the crawl even if DB backoff were 0.
        self.location_manager.get.side_effect = None
        self.location_manager.get.return_value = location
        self.pipeline.failed_backoff_seconds = 0
        with patch.object(self.pipeline, "geocode", return_value=SimpleNamespace(latitude=1, longitude=2)) as geocode:
            self.pipeline.save_item(self.item(location="Venue"))
        geocode.assert_not_called()

        # A later crawl respects persisted failed_backoff_seconds and retries after expiry.
        next_crawl = DatabaseExportPipeline()
        next_crawl.failed_backoff_seconds = 60
        with patch.object(next_crawl, "geocode", return_value=SimpleNamespace(latitude=1, longitude=2)) as geocode:
            next_crawl.save_item(self.item(location="Venue"))
        geocode.assert_not_called()

        location.last_geocode_attempt = timezone.now() - timedelta(seconds=61)
        with patch.object(next_crawl, "geocode", return_value=SimpleNamespace(latitude=1, longitude=2)) as geocode:
            next_crawl.save_item(self.item(location="Venue"))
        geocode.assert_called_once()
        self.assertEqual(location.geometry_status, Location.GeometryStatus.RESOLVED)

    def test_failed_backoff_grows_exponentially_and_caps(self):
        p = DatabaseExportPipeline()
        p.failed_backoff_seconds = 60
        now = timezone.now()
        with patch("scraping.spiders.timezone.now", return_value=now):
            loc1 = Location(
                description="V1",
                geometry_status=Location.GeometryStatus.FAILED,
                geocode_attempts=1,
                last_geocode_attempt=now - timedelta(seconds=59),
            )
            loc2 = Location(
                description="V2",
                geometry_status=Location.GeometryStatus.FAILED,
                geocode_attempts=2,
                last_geocode_attempt=now - timedelta(seconds=61),
            )
            loc_capped = Location(
                description="V3",
                geometry_status=Location.GeometryStatus.FAILED,
                geocode_attempts=50,
                last_geocode_attempt=now - timedelta(seconds=86401),
            )
            self.assertEqual(p.geocode_backoff_remaining(loc1), timedelta(seconds=1))
            self.assertEqual(p.geocode_backoff_remaining(loc2), timedelta(seconds=59))
            self.assertIsNone(p.geocode_backoff_remaining(loc_capped))

    def test_not_found_result_is_skipped_before_ttl(self):
        crawler = SimpleNamespace(stats=MagicMock(), spider=SimpleNamespace(name="a"))
        self.pipeline = DatabaseExportPipeline.from_crawler(crawler)
        location = self.location()
        location.geometry_status = Location.GeometryStatus.NOT_FOUND
        location.geocode_attempts = 1
        location.last_geocode_attempt = timezone.now() - timedelta(days=29)
        self.location_manager.get.return_value = location
        with patch.object(self.pipeline, "geocode") as geocode:
            self.pipeline.save_item(self.item())
        geocode.assert_not_called()
        keys = [call.args[0] for call in crawler.stats.inc_value.call_args_list]
        self.assertIn("geocoding/skipped_backoff", keys)

    def test_not_found_result_is_retried_after_ttl(self):
        location = self.location()
        location.geometry_status = Location.GeometryStatus.NOT_FOUND
        location.geocode_attempts = 1
        location.last_geocode_attempt = timezone.now() - timedelta(days=31)
        self.location_manager.get.return_value = location
        result = SimpleNamespace(latitude=51.96, longitude=7.62)
        with patch.object(self.pipeline, "geocode", return_value=result) as geocode:
            self.pipeline.save_item(self.item())
        geocode.assert_called_once()
        self.assertEqual(location.geometry_status, Location.GeometryStatus.RESOLVED)

    def test_emits_geocoding_stats(self):
        crawler = SimpleNamespace(stats=MagicMock(), spider=SimpleNamespace(name="a"))
        self.pipeline = DatabaseExportPipeline.from_crawler(crawler)
        self.pipeline.max_transient_retries = 0
        self.location_manager.get.side_effect = getattr(Location, "DoesNotExist")
        with patch.object(self.pipeline, "geocode", return_value=SimpleNamespace(latitude=1, longitude=2)):
            self.pipeline.save_item(self.item())
        keys = [call.args[0] for call in crawler.stats.inc_value.call_args_list]
        self.assertIn("geocoding/attempts", keys)
        self.assertIn("geocoding/success", keys)

    def test_emits_service_errors_stopped_and_not_found_stats(self):
        crawler = SimpleNamespace(stats=MagicMock(), spider=SimpleNamespace(name="a"))
        self.pipeline = DatabaseExportPipeline.from_crawler(crawler)
        self.pipeline.max_transient_retries = 0
        self.location_manager.get.side_effect = getattr(Location, "DoesNotExist")

        with patch.object(self.pipeline, "geocode", return_value=None):
            self.pipeline.save_item(self.item(location="Missing"))
        with patch.object(self.pipeline, "geocode", side_effect=GeocoderRateLimited("limit")):
            self.pipeline.save_item(self.item(source_event_id="event-2", location="Blocked"))

        keys = [call.args[0] for call in crawler.stats.inc_value.call_args_list]
        self.assertIn("geocoding/not_found", keys)
        self.assertIn("geocoding/service_errors", keys)
        self.assertIn("geocoding/stopped", keys)

    def test_parse_error_is_retried_and_marked_failed(self):
        self.location_manager.get.side_effect = getattr(Location, "DoesNotExist")
        self.pipeline.max_transient_retries = 1
        self.pipeline.transient_backoff_seconds = 0
        with patch("scraping.spiders.time.sleep"):
            with patch.object(self.pipeline, "geocode", side_effect=GeocoderParseError("html")) as geocode:
                self.pipeline.save_item(self.item(location="Venue"))

        self.assertEqual(geocode.call_count, 2)
        self.assertEqual(self.created_locations[0].geometry_status, Location.GeometryStatus.FAILED)

    def test_emits_skipped_stopped_stat(self):
        crawler = SimpleNamespace(stats=MagicMock(), spider=SimpleNamespace(name="a"))
        self.pipeline = DatabaseExportPipeline.from_crawler(crawler)
        self.pipeline.geocoding_stopped = True
        self.location_manager.get.side_effect = getattr(Location, "DoesNotExist")
        with patch.object(self.pipeline, "geocode") as geocode:
            self.pipeline.save_item(self.item())
        geocode.assert_not_called()
        keys = [call.args[0] for call in crawler.stats.inc_value.call_args_list]
        self.assertIn("geocoding/skipped_stopped", keys)

    def test_emits_backfilled_from_source_stat(self):
        crawler = SimpleNamespace(stats=MagicMock(), spider=SimpleNamespace(name="a"))
        self.pipeline = DatabaseExportPipeline.from_crawler(crawler)
        self.location_manager.get.side_effect = getattr(Location, "DoesNotExist")
        self.pipeline.save_item(self.item(lat=51.96, lon=7.62))
        keys = [call.args[0] for call in crawler.stats.inc_value.call_args_list]
        self.assertIn("geocoding/backfilled_from_source", keys)
        self.assertEqual(self.created_locations[0].geometry_status, Location.GeometryStatus.SOURCE)

    def test_not_found_keeps_partial_coordinates(self):
        location = Location(description="Venue", lat=51.96, lon=None, geometry_source="Test source")
        self.location_manager.get.return_value = location
        with patch.object(self.pipeline, "geocode", side_effect=GeocoderQueryError("bad")):
            self.pipeline.save_item(self.item())

        self.assertEqual(location.lat, 51.96)
        self.assertIsNone(location.lon)
        self.assertEqual(location.geometry_source, "Test source")
        self.assertEqual(location.geometry_status, Location.GeometryStatus.NOT_FOUND)

    def test_normalizes_description_before_geocoding(self):
        p = DatabaseExportPipeline()
        self.assertEqual(
            p.normalize_geocode_description("Hafenweg 26b, Münster, Münster", city="Münster"),
            "Hafenweg 26b, Münster",
        )
        self.assertEqual(
            p.normalize_geocode_description("Hafenweg 26b", city="Münster"),
            "Hafenweg 26b, Münster",
        )
        self.assertEqual(
            p.normalize_geocode_description("Hafenweg 26b, 48143 Münster", city="Münster"),
            "Hafenweg 26b, 48143 Münster",
        )
        self.assertEqual(
            p.normalize_geocode_description("Hafenweg 26b, Münster, 48143 Münster", city="Münster"),
            "Hafenweg 26b, 48143 Münster",
        )
        self.assertEqual(
            p.normalize_geocode_description("Universität Münster, Schlossplatz 2, 48149 Münster", city="Münster"),
            "Universität Münster, Schlossplatz 2, 48149 Münster",
        )
        self.assertEqual(
            p.normalize_geocode_description("Hafenweg 26b, Muenster", city="Münster"),
            "Hafenweg 26b, Muenster",
        )
        self.assertEqual(
            p.normalize_geocode_description("Stegerwaldstraße 39, 48565 Steinfurt", city="Münster"),
            "Stegerwaldstraße 39, 48565 Steinfurt",
        )
        self.assertEqual(
            p.normalize_geocode_description("Münsterstraße 5", city="Münster"),
            "Münsterstraße 5, Münster",
        )

    def test_falls_back_to_street_without_unknown_venue_prefix(self):
        self.location_manager.get.side_effect = getattr(Location, "DoesNotExist")
        result = SimpleNamespace(latitude=51.95, longitude=7.64)

        with patch.object(self.pipeline, "geocode", side_effect=[None, result]) as geocode:
            self.pipeline.save_item(self.item(location="Hot Jazz Club, Hafenweg 26b, 48155 Münster"))

        self.assertEqual(
            [call.kwargs["query"] for call in geocode.call_args_list],
            ["Hot Jazz Club, Hafenweg 26b, 48155 Münster", "Hafenweg 26b, 48155 Münster"],
        )
        location = self.created_locations[0]
        self.assertEqual((location.lat, location.lon), (51.95, 7.64))
        self.assertEqual(location.geometry_source, "Nominatim")
        self.assertEqual(location.geometry_status, Location.GeometryStatus.RESOLVED)

    def test_fallback_keeps_street_without_house_number(self):
        p = DatabaseExportPipeline()
        self.assertIsNone(p.fallback_geocode_query("Prinzipalmarkt, 48143 Münster"))
        self.assertEqual(
            p.fallback_geocode_query("Kulturhaus, Prinzipalmarkt, 48143 Münster"),
            "Prinzipalmarkt, 48143 Münster",
        )

    def test_normalization_uses_the_configured_city(self):
        p = DatabaseExportPipeline()
        self.assertEqual(
            p.normalize_geocode_description("Hauptstraße 1, Greven, Greven", city="Greven"),
            "Hauptstraße 1, Greven",
        )
        self.assertEqual(
            p.normalize_geocode_description("Hauptstraße 1", city="Greven"),
            "Hauptstraße 1, Greven",
        )

    def test_normalization_without_city_leaves_the_description(self):
        p = DatabaseExportPipeline()
        self.assertEqual(
            p.normalize_geocode_description("Hauptstraße 1, Greven", city=None),
            "Hauptstraße 1, Greven",
        )

    def test_uses_the_spider_city_for_geocoding(self):
        self.location_manager.get.side_effect = getattr(Location, "DoesNotExist")
        spider = SimpleNamespace(geocode_city="Greven")
        result = SimpleNamespace(latitude=52.09, longitude=7.61)

        with patch.object(self.pipeline, "geocode", return_value=result) as geocode:
            self.pipeline.save_item(self.item(location="Hauptstraße 1"), spider=spider)

        self.assertEqual(geocode.call_args.kwargs["query"], "Hauptstraße 1, Greven")

    def test_does_not_append_a_city_without_a_spider_city(self):
        self.location_manager.get.side_effect = getattr(Location, "DoesNotExist")
        spider = SimpleNamespace(geocode_city=None)
        result = SimpleNamespace(latitude=52.09, longitude=7.61)

        with patch.object(self.pipeline, "geocode", return_value=result) as geocode:
            self.pipeline.save_item(self.item(location="Hauptstraße 1, Greven"), spider=spider)

        self.assertEqual(geocode.call_args.kwargs["query"], "Hauptstraße 1, Greven")

    def test_dirty_visible_field_is_preserved(self):
        location = Location(description="Venue", lat=51.96, lon=7.62, geometry_source="Test source")
        self.location_manager.get.return_value = location
        event = Event(
            source=EventSource(name="Test source"),
            source_event_id="event-1",
            name="Event",
            start_date=date(2026, 1, 1),
            location=location,
            visible=False,
            dirty_fields=["visible"],
        )
        self.event_manager.get.side_effect = None
        self.event_manager.get.return_value = event

        self.pipeline.save_item(self.item(name="Updated", lat=51.96, lon=7.62, visible=True))

        self.assertFalse(event.visible)
        self.assertEqual(event.name, "Updated")

    def test_incomplete_source_coordinates_are_not_backfilled(self):
        for lat, lon in ((51.96, None), (None, 7.62)):
            with self.subTest(lat=lat, lon=lon):
                location = self.location()
                self.location_manager.get.return_value = location

                with patch.object(self.pipeline, "geocode", return_value=None):
                    self.pipeline.save_item(self.item(lat=lat, lon=lon))

                self.assertIsNone(location.lat)
                self.assertIsNone(location.lon)

    def test_events_hidden_in_the_admin_stay_hidden(self):
        # Spiders only set visible for cancelled events, so an item without
        # it keeps the choice of the admin, even without dirty fields
        location = Location(description="Venue", lat=51.96, lon=7.62, geometry_source="Test source")
        self.location_manager.get.return_value = location
        event = Event(
            source=EventSource(name="Test source"),
            source_event_id="event-1",
            name="Event",
            start_date=date(2026, 1, 1),
            location=location,
            visible=False,
        )
        self.event_manager.get.side_effect = None
        self.event_manager.get.return_value = event

        self.pipeline.save_item(self.item(name="Updated", lat=51.96, lon=7.62))

        self.assertFalse(event.visible)
        self.assertEqual(event.name, "Updated")


class K3SpiderTests(unittest.TestCase):
    def test_start_request_uses_the_opendata_url(self):
        self.assertEqual(start_requests(K3Spider())[0].url, K3_URL)

    def test_parses_munster_german_events_and_skips_others(self):
        events = list(K3Spider().parse(xml_response("k3.xml")))
        self.assertEqual(
            [event["source_event_id"] for event in events],
            ["50943", "51370"],
        )
        self.assertEqual(events[0]["name"], "Stadtrundfahrt Münster")
        self.assertEqual(events[0]["start_date"], datetime(2019, 1, 1))
        self.assertEqual(events[0]["start_time"], datetime(1900, 1, 1, 9, 50))
        self.assertEqual(events[0]["end_time"], datetime(1900, 1, 1, 17, 50))
        self.assertEqual(events[0]["location"], "Münster")
        self.assertEqual(events[0]["organizer"], "K3 Stadtführungen")


class MuensterlandSpiderTests(unittest.TestCase):
    def test_start_request_uses_the_configured_token(self):
        with patch.dict(os.environ, {"MUENSTERLAND_API_TOKEN": "token"}):
            request = start_requests(MuensterlandSpider())[0]
        self.assertEqual(
            request.url,
            "https://www.digitalhub.ms/api/events?api_token=token",
        )

    def test_start_request_requires_a_token(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(CloseSpider):
                start_requests(MuensterlandSpider())

    def test_parses_events_and_fills_missing_end_date(self):
        events = list(MuensterlandSpider().parse(json_response("digitalhub_events.json")))
        self.assertEqual(
            [event["source_event_id"] for event in events],
            ["2507", "2506", "2508"],
        )
        self.assertEqual(events[0]["name"], "Hub Feuer - Jahresausklang")
        self.assertEqual(events[0]["start_date"], "2026-12-10")
        self.assertEqual(events[0]["start_time"], "18:00")
        self.assertEqual(events[0]["end_date"], "2026-12-10")
        self.assertEqual(events[0]["end_time"], "20:00")
        self.assertEqual(events[2]["end_date"], None)


class MuensterlandEvSpiderTests(unittest.TestCase):
    def test_start_request_requires_credentials(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ConnectionError):
                start_requests(MuensterlandEvSpider())

    def test_start_request_builds_a_basic_auth_url(self):
        with patch.dict(
            os.environ,
            {"DATENPORTAL_USER": "user", "DATENPORTAL_PASSWORD": "secret"},
        ):
            request = start_requests(MuensterlandEvSpider())[0]
        self.assertTrue(request.url.startswith("https://www.datenportal-muensterland.de/api/v1/events?"))
        query = parse_qs(request.url.split("?", 1)[1])
        today = date.today().strftime("%Y-%m-%d")
        self.assertEqual(unquote(query["filter[starts_after]"][0]), today)
        self.assertEqual(query["sort"], ["events.start_datetime"])
        self.assertEqual(query["page[size]"], ["200"])
        self.assertTrue(request.headers["Authorization"].decode().startswith("Basic "))

    @unittest.skipUnless(
        (FIXTURES / "datenportal_events.json").exists(),
        "Provide a real Datenportal API response snapshot to enable this",
    )
    def test_parses_a_real_datenportal_response(self):
        payload = json.loads(fixture("datenportal_events.json").decode())
        response = TextResponse(
            "http://example.test/events",
            body=json.dumps(payload).encode("utf-8"),
        )
        events = list(MuensterlandEvSpider().parse(response))
        self.assertEqual(len(events), len(payload["data"]))

        raw = payload["data"][0]
        event = events[0]
        address = raw["poi"]["name"]
        postal_code = raw["poi"]["address"]["postal_code"]
        city = raw["poi"]["address"]["city"]
        if postal_code and city:
            address += f", {postal_code} {city}"

        self.assertEqual(event["source_event_id"], str(raw["id"]))
        self.assertEqual(event["name"], raw["name"])
        self.assertEqual(event["description"], raw["description_text"])
        self.assertEqual(event["url"], raw["external_link"])
        self.assertEqual(event["start_date"], raw["start_datetime"].split("T")[0])
        self.assertEqual(event["start_time"], raw["start_datetime"].split("T")[1])
        self.assertEqual(event["end_date"], raw["end_datetime"].split("T")[0])
        self.assertEqual(event["end_time"], raw["end_datetime"].split("T")[1])
        self.assertEqual(event["location"], address)
        self.assertEqual(
            event["mode"],
            raw["types"][0]["name"] if raw.get("types") else None,
        )
        self.assertEqual(
            event["organizer"],
            (raw["event_organizers"][0]["name"] if raw.get("event_organizers") else None),
        )


class StadtMuensterKalenderSpiderTests(unittest.TestCase):
    def event_date(self, **overrides):
        event_date = {
            "id": "date-1",
            "start": "2026-12-10T18:00:00+00:00",
            "end": "2026-12-10T20:00:00+00:00",
            "eventDateRemarks": [],
            "eventInfo": {
                "id": "info-1",
                "title": " Titel ",
                "subtitle": "Untertitel",
                "description": "Beschreibung",
                "eventOrganizer": {"name": "Veranstalter"},
                "eventTags": [{"label": "Konzert", "category": "TYPE"}],
            },
            "eventSchedule": {
                "full_day": False,
                "eventLocation": {
                    "name": "Halle",
                    "street": "Weg",
                    "house_no": "1",
                    "postal_code": "48143",
                    "city": "Münster",
                    "latitude": "51.96",
                    "longitude": "7.62",
                },
            },
        }
        event_date.update(overrides)
        return event_date

    def response(self, event_dates, has_more_pages=False):
        return TextResponse(
            StadtMuensterKalenderSpider.api_url,
            body=json.dumps(
                {
                    "data": {
                        "eventDates": {
                            "data": event_dates,
                            "paginatorInfo": {"hasMorePages": has_more_pages},
                        }
                    }
                }
            ).encode("utf-8"),
            encoding="utf-8",
        )

    def test_start_request_uses_the_graphql_api(self):
        spider = StadtMuensterKalenderSpider()
        request = start_requests(spider)[0]
        self.assertEqual(request.url, spider.api_url)
        self.assertEqual(request.method, "POST")
        variables = json.loads(request.body)["variables"]
        self.assertEqual(variables["page"], 1)
        self.assertEqual(variables["first"], spider.page_size)
        self.assertIn("where", variables)

    def test_parse_extracts_events_and_follows_pagination(self):
        spider = StadtMuensterKalenderSpider()
        items = list(spider.parse(self.response([self.event_date()], has_more_pages=True), page=1, where={}))
        self.assertEqual(len(items), 2)
        event, request = items
        self.assertEqual(event["source_event_id"], "date-1")
        self.assertEqual(event["name"], "Titel")
        self.assertEqual(event["description"], "Untertitel\n\nBeschreibung")
        self.assertEqual(event["start_date"], date(2026, 12, 10))
        self.assertEqual((event["start_time"].hour, event["start_time"].minute), (19, 0))
        self.assertEqual(event["end_date"], date(2026, 12, 10))
        self.assertEqual(event["location"], "Halle, Weg 1, 48143 Münster")
        self.assertEqual(event["mode"], "Konzert")
        self.assertEqual(event["organizer"], "Veranstalter")
        # Not set, so an event hidden in the admin stays hidden
        self.assertNotIn("visible", event)
        self.assertEqual(request.method, "POST")
        self.assertEqual(request.cb_kwargs["page"], 2)

    def test_parse_skips_events_from_own_sources(self):
        event_date = self.event_date()
        event_date["eventInfo"]["eventOrganizer"] = {"name": "Peng! Impro"}
        spider = StadtMuensterKalenderSpider()
        self.assertEqual(list(spider.parse(self.response([event_date]), page=1, where={})), [])

    def test_cancelled_event_is_hidden(self):
        event_date = self.event_date(eventDateRemarks=[{"type": "CANCELLED"}])
        event = StadtMuensterKalenderSpider().parse_event_date(event_date)
        self.assertFalse(event["visible"])

    def test_null_fields_do_not_end_the_crawl(self):
        event_date = self.event_date(eventDateRemarks=None, eventSchedule=None)
        event_date["eventInfo"].update(eventTags=None, subtitle=None, eventOrganizer=None)

        event = StadtMuensterKalenderSpider().parse_event_date(event_date)

        self.assertEqual(event["name"], "Titel")
        self.assertEqual(event["description"], "Beschreibung")
        self.assertEqual(event["location"], "Münster")
        self.assertIsNone(event["mode"])
        self.assertIsNone(event["organizer"])
        self.assertNotIn("visible", event)

    def test_parse_skips_event_dates_without_title(self):
        untitled = self.event_date(id="date-2")
        untitled["eventInfo"]["title"] = None
        spider = StadtMuensterKalenderSpider()

        with self.assertLogs(spider.logger.logger, "WARNING"):
            items = list(spider.parse(self.response([untitled, self.event_date()]), page=1, where={}))

        self.assertEqual([item["source_event_id"] for item in items], ["date-1"])


class TribeEventsSpiderTests(unittest.TestCase):
    def event(self, **overrides):
        event = {
            "id": 123,
            "start_date": "2026-12-10 18:00:00",
            "end_date": "2026-12-10 20:00:00",
            "all_day": False,
            "hide_from_listings": False,
            "title": "Test &amp; Event",
            "description": "<p>Beschreibung</p>",
            "url": "https://hafenkaeserei.de/event/test/",
            "venue": {
                "venue": "Halle",
                "address": "Weg 1",
                "city": "Münster",
                "stateprovince": "",
                "zip": "48143",
                "country": "DE",
                "geo_lat": "51.96",
                "geo_lng": "7.62",
            },
            "organizer": [{"organizer": "Genusshafen"}],
        }
        event.update(overrides)
        return event

    def response(self, events, next_rest_url=None):
        return TextResponse(
            "https://hafenkaeserei.de/wp-json/tribe/events/v1/events",
            body=json.dumps({"events": events, "next_rest_url": next_rest_url}).encode("utf-8"),
            encoding="utf-8",
        )

    def test_start_request_uses_the_tribe_api(self):
        request = start_requests(HafenkaesereiSpider())[0]
        self.assertTrue(request.url.startswith("https://hafenkaeserei.de/wp-json/tribe/events/v1/events?"))
        self.assertIn("start_date=", request.url)

    def test_parse_extracts_events_and_skips_hidden_ones(self):
        items = list(
            HafenkaesereiSpider().parse(self.response([self.event(), self.event(id=124, hide_from_listings=True)]))
        )
        self.assertEqual(len(items), 1)
        event = items[0]
        self.assertTrue(event["source_event_id"].startswith("123-"))
        self.assertTrue(event["source_event_id"].endswith("@hafenkaeserei.de"))
        self.assertEqual(event["name"], "Test & Event")
        self.assertEqual(event["description"], "<p>Beschreibung</p>")
        self.assertEqual(event["start_date"], date(2026, 12, 10))
        self.assertEqual((event["start_time"].hour, event["start_time"].minute), (18, 0))
        self.assertEqual(event["end_date"], date(2026, 12, 10))
        self.assertEqual((event["end_time"].hour, event["end_time"].minute), (20, 0))
        self.assertEqual(event["location"], "Halle, Weg 1, Münster, 48143, DE")
        self.assertEqual(event["lat"], "51.96")
        self.assertEqual(event["lon"], "7.62")
        self.assertEqual(event["organizer"], "Genusshafen")

    def test_parse_follows_pagination(self):
        response = self.response(
            [self.event()], next_rest_url="https://hafenkaeserei.de/wp-json/tribe/events/v1/events?page=2"
        )
        items = list(HafenkaesereiSpider().parse(response))
        self.assertEqual(len(items), 2)
        self.assertEqual(items[1].url, "https://hafenkaeserei.de/wp-json/tribe/events/v1/events?page=2")

    def test_parse_event_handles_realistic_all_day_events(self):
        cases = (
            ("2026-01-09 00:00:00", "2026-01-09 23:59:59", date(2026, 1, 9)),
            ("2026-01-09 00:00:00", "2026-01-11 23:59:59", date(2026, 1, 11)),
            ("2026-01-09 04:00:00", "2026-01-10 03:59:59", date(2026, 1, 9)),
        )

        for start, end, expected_end in cases:
            with self.subTest(start=start, end=end):
                event = HafenkaesereiSpider().parse_event(
                    self.event(
                        all_day=True,
                        start_date=start,
                        end_date=end,
                    )
                )

                self.assertEqual(event["start_date"], date(2026, 1, 9))
                self.assertIsNone(event["start_time"])
                self.assertEqual(event["end_date"], expected_end)
                self.assertIsNone(event["end_time"])

    def test_parse_event_moves_end_after_midnight_to_next_day(self):
        event = HafenkaesereiSpider().parse_event(
            self.event(
                start_date="2026-12-10 22:00:00",
                end_date="2026-12-10 01:00:00",
            )
        )

        self.assertEqual(event["end_date"], date(2026, 12, 11))
        self.assertEqual(event["end_time"], time(1, 0))

    def test_ignore_venue_uses_default_location(self):
        event = SkatersPalaceSpider().parse_event(self.event())

        self.assertEqual(event["location"], SkatersPalaceSpider.default_location)
        self.assertIsNone(event["lat"])
        self.assertIsNone(event["lon"])

    def test_default_location_is_used_when_venue_is_missing(self):
        event = KshgSpider().parse_event(self.event(venue=None))

        self.assertEqual(event["location"], KshgSpider.default_location)
        self.assertIsNone(event["lat"])
        self.assertIsNone(event["lon"])

    def test_empty_string_coordinates_become_none(self):
        venue = self.event()["venue"] | {"geo_lat": "", "geo_lng": ""}
        event = HafenkaesereiSpider().parse_event(self.event(venue=venue))

        self.assertIsNone(event["lat"])
        self.assertIsNone(event["lon"])

    def test_hotjazzclub_marks_cancelled_events_invisible(self):
        spider = HotJazzClubSpider()
        cancelled_titles = (
            "Konzertabsage",
            "Konzertverschiebung",
            "abgesagt",
            "verschoben auf 13.05.2027",
        )

        for title in cancelled_titles:
            with self.subTest(title=title):
                self.assertFalse(spider.parse_event(self.event(title=title))["visible"])
        self.assertNotIn("visible", spider.parse_event(self.event(title="Konzert")))


class ICalendarSpiderTests(unittest.TestCase):
    def test_start_requests_use_each_calendar_url(self):
        for spider_class, _, _, _ in ICS_SNAPSHOTS:
            with self.subTest(spider=spider_class.name):
                spider = spider_class()
                request = start_requests(spider)[0]
                self.assertEqual(request.url, spider.ics_url)

    def test_parses_real_calendar_snapshots(self):
        for spider_class, filename, needle, start in ICS_SNAPSHOTS:
            with self.subTest(spider=spider_class.name):
                response = TextResponse("http://example.test/events.ics", body=fixture(filename))
                events = list(spider_class().parse(response))
                self.assertTrue(events)
                event = events[0]
                self.assertTrue(event["source_event_id"])
                self.assertIn(needle, event["name"])
                self.assertEqual(event["start_date"], start)
                self.assertIsInstance(event["start_time"], time)
                self.assertIsInstance(event["end_date"], date)
                self.assertIsInstance(event["end_time"], time)
                self.assertTrue(event["description"])

    def test_missing_optional_fields_are_none(self):
        response = TextResponse(
            "http://example.test/minimal.ics",
            body=MINIMAL_ICS.encode("utf-8"),
        )
        event = next(PengImproSpider().parse(response))
        self.assertEqual(event["name"], "Minimal")
        self.assertEqual(event["description"], None)
        self.assertEqual(event["url"], None)
        self.assertEqual(event["location"], None)
        self.assertEqual(event["organizer"], None)
        self.assertEqual(str_or_none({}, "SUMMARY"), None)

    def test_skips_events_without_uid_summary_or_valid_start(self):
        response = ics_response(
            ics_event(
                "SUMMARY:No UID",
                "DTSTART:20261201T100000Z",
                "DTEND:20261201T110000Z",
            ),
            ics_event(
                "UID:no-summary@example.test",
                "DTSTART:20261201T100000Z",
                "DTEND:20261201T110000Z",
            ),
            ics_event(
                "UID:broken@example.test",
                "SUMMARY:Broken",
                "DTSTART:not-a-date",
                "DTEND:20261201T110000Z",
            ),
            ics_event(
                "UID:valid@example.test",
                "SUMMARY:Valid",
                "DTSTART:20261201T100000Z",
                "DTEND:20261201T110000Z",
            ),
        )

        events = list(PengImproSpider().parse(response))

        self.assertEqual([event["source_event_id"] for event in events], ["valid@example.test"])

    def test_all_day_end_date_is_exclusive(self):
        response = ics_response(
            ics_event(
                "UID:all-day@example.test",
                "SUMMARY:All day",
                "DTSTART;VALUE=DATE:20261201",
                "DTEND;VALUE=DATE:20261203",
            )
        )

        event = next(PengImproSpider().parse(response))

        self.assertEqual(event["start_date"], date(2026, 12, 1))
        self.assertIsNone(event["start_time"])
        self.assertEqual(event["end_date"], date(2026, 12, 2))
        self.assertIsNone(event["end_time"])

    def test_events_without_end_have_no_end(self):
        response = ics_response(
            ics_event("UID:no-end@example.test", "SUMMARY:No end", "DTSTART:20261201T190000"),
            ics_event(
                "UID:all-day-no-end@example.test",
                "SUMMARY:All day without end",
                "DTSTART;VALUE=DATE:20261201",
            ),
            ics_event(
                "UID:zero@example.test",
                "SUMMARY:End equals start",
                "DTSTART:20261201T190000",
                "DTEND:20261201T190000",
            ),
            ics_event(
                "UID:duration@example.test",
                "SUMMARY:Duration",
                "DTSTART:20261201T190000",
                "DURATION:PT2H",
            ),
        )

        events = {event["source_event_id"]: event for event in PengImproSpider().parse(response)}

        for uid in ("no-end@example.test", "all-day-no-end@example.test", "zero@example.test"):
            with self.subTest(uid=uid):
                self.assertIsNone(events[uid]["end_date"])
                self.assertIsNone(events[uid]["end_time"])
        self.assertEqual(events["no-end@example.test"]["start_time"], time(19, 0))
        self.assertEqual(events["duration@example.test"]["end_date"], date(2026, 12, 1))
        self.assertEqual(events["duration@example.test"]["end_time"], time(21, 0))

    def test_warns_about_cut_off_export_of_the_events_calendar(self):
        def calendar(count, prodid="-//Bennohaus - ECPv6.18.5//NONSGML v1.0//EN"):
            events = (
                ics_event(f"UID:{i}@example.test", "SUMMARY:Event", "DTSTART:20261201T190000") for i in range(count)
            )
            body = "\n".join(("BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{prodid}", *events, "END:VCALENDAR", ""))
            return TextResponse("http://example.test/?ical=1", body=body.encode("utf-8"), encoding="utf-8")

        spider = PengImproSpider()
        with self.assertLogs(spider.logger.logger, "WARNING") as logs:
            self.assertEqual(len(list(spider.parse(calendar(30)))), 30)
        self.assertIn("TribeEventsSpider", logs.output[0])

        for response in (calendar(29), calendar(30, prodid="-//Pfarrei Events//St. Liudger//DE")):
            with self.subTest(response=response.text[:80]):
                with self.assertNoLogs(spider.logger.logger, "WARNING"):
                    list(spider.parse(response))

    def test_placeholder_duration_removes_end(self):
        class PlaceholderSpider(ICalendarSpider):
            name = "placeholder"
            ics_url = "http://example.test/events.ics"
            placeholder_duration = timedelta(hours=1)

        response = ics_response(
            ics_event(
                "UID:placeholder@example.test",
                "SUMMARY:Placeholder",
                "DTSTART:20261201T100000",
                "DTEND:20261201T110000",
            ),
            ics_event(
                "UID:regular@example.test",
                "SUMMARY:Regular",
                "DTSTART:20261201T100000",
                "DTEND:20261201T120000",
            ),
        )

        placeholder, regular = PlaceholderSpider().parse(response)

        self.assertIsNone(placeholder["end_date"])
        self.assertIsNone(placeholder["end_time"])
        self.assertEqual(regular["end_date"], date(2026, 12, 1))
        self.assertEqual(regular["end_time"], time(12, 0))

    def test_uses_default_location_and_removes_date_prefix(self):
        class VenueSpider(ICalendarSpider):
            name = "venue"
            ics_url = "http://example.test/events.ics"
            default_location = "Venue"

        response = ics_response(
            ics_event(
                "UID:venue@example.test",
                "SUMMARY:01.12.2026 - Konzert",
                "DTSTART:20261201T100000Z",
                "DTEND:20261201T110000Z",
            ),
            ics_event(
                "UID:explicit@example.test",
                "SUMMARY:Konzert",
                "DTSTART:20261201T100000Z",
                "DTEND:20261201T110000Z",
                "LOCATION:Explicit venue",
            ),
        )

        default_event, explicit_event = VenueSpider().parse(response)

        self.assertEqual(default_event["name"], "Konzert")
        self.assertEqual(default_event["location"], "Venue")
        self.assertEqual(explicit_event["location"], "Explicit venue")

    def test_converts_utc_times_to_berlin(self):
        class BerlinSpider(ICalendarSpider):
            name = "berlin"
            ics_url = "http://example.test/events.ics"
            convert_utc_times = True

        response = ics_response(
            ics_event(
                "UID:berlin@example.test",
                "SUMMARY:Konzert",
                "DTSTART:20261201T100000Z",
                "DTEND:20261201T110000Z",
            ),
            ics_event(
                "UID:floating@example.test",
                "SUMMARY:Konzert",
                "DTSTART:20261201T100000",
                "DTEND:20261201T110000",
            ),
        )

        utc_event, floating_event = BerlinSpider().parse(response)

        self.assertEqual(utc_event["start_time"], time(11, 0))
        self.assertEqual(utc_event["end_time"], time(12, 0))
        self.assertEqual(floating_event["start_time"], time(10, 0))
        self.assertEqual(floating_event["end_time"], time(11, 0))

    def test_coerde_events_skips_stadt_muenster_duplicates(self):
        response = ics_response(
            ics_event(
                "UID:stadt@example.test",
                "SUMMARY:Stadt event",
                "DTSTART:20261201T100000Z",
                "DTEND:20261201T110000Z",
                "URL:https://www.stadt-muenster.de/event",
            ),
            ics_event(
                "UID:coerde@example.test",
                "SUMMARY:Coerde event",
                "DTSTART:20261201T100000Z",
                "DTEND:20261201T110000Z",
                "URL:https://coerde.example/event",
            ),
        )

        events = list(CoerdeEventsSpider().parse(response))

        self.assertEqual([event["source_event_id"] for event in events], ["coerde@example.test"])

    def test_ekvw_normalizes_id_address_and_visibility(self):
        response = ics_response(
            ics_event(
                "UID:20261213T180000-1324241@evangelische-termine.de",
                "SUMMARY:Konzert",
                "DTSTART:20261213T180000",
                "DTEND:20261213T190000",
                "DESCRIPTION:Ort: Trinitatiskirche\\nStraßburger Weg  15\\n48151 Münster",
            ),
            ics_event(
                "UID:20261213T180000-999@evangelische-termine.de",
                "SUMMARY:Konzert fällt aus",
                "DTSTART:20261213T180000",
                "DTEND:20261213T190000",
            ),
            ics_event(
                "UID:20261213T180000-998@evangelische-termine.de",
                "SUMMARY:Konzert entfällt",
                "DTSTART:20261213T180000",
                "DTEND:20261213T190000",
            ),
            ics_event(
                "UID:20261213T180000-997@evangelische-termine.de",
                "SUMMARY:Konzert abgesagt",
                "DTSTART:20261213T180000",
                "DTEND:20261213T190000",
            ),
            ics_event(
                "UID:20261213T180000-1000@evangelische-termine.de",
                "SUMMARY:TEST Konzert",
                "DTSTART:20261213T180000",
                "DTEND:20261213T190000",
            ),
            ics_event(
                "UID:20261213T180000-1002@evangelische-termine.de",
                "SUMMARY:TESTAMENT-Lesung",
                "DTSTART:20261213T180000",
                "DTEND:20261213T190000",
            ),
            ics_event(
                "UID:20261213T180000-1001@evangelische-termine.de",
                "SUMMARY:Testeintrag",
                "DTSTART:20261213T180000",
                "DTEND:20261213T190000",
                "DESCRIPTION:Testeintrag",
            ),
        )

        events = list(EkvwMsSpider().parse(response))

        self.assertEqual(
            [event["source_event_id"] for event in events],
            [
                "1324241@evangelische-termine.de",
                "999@evangelische-termine.de",
                "998@evangelische-termine.de",
                "997@evangelische-termine.de",
                "1002@evangelische-termine.de",
            ],
        )
        self.assertEqual(events[0]["location"], "Trinitatiskirche, Straßburger Weg 15, 48151 Münster")
        self.assertNotIn("visible", events[0])
        self.assertEqual([event["visible"] for event in events[1:4]], [False, False, False])
        self.assertNotIn("visible", events[4])
        self.assertIsNone(events[0]["end_date"])
        self.assertIsNone(events[0]["end_time"])

    def test_f24_normalizes_uid_and_skips_peng(self):
        response = ics_response(
            ics_event(
                "UID:20261004T140000Z-20261004T160000Z-439@f24-kultur.de",
                "SUMMARY:Konzert",
                "DTSTART:20261004T140000Z",
                "DTEND:20261004T160000Z",
            ),
            ics_event(
                "UID:20261004T140000Z-20261004T160000Z-440@f24-kultur.de",
                "SUMMARY:Peng! Show",
                "DTSTART:20261004T140000Z",
                "DTEND:20261004T160000Z",
            ),
        )

        events = list(F24KulturSpider().parse(response))

        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["source_event_id"], "439@f24-kultur.de")
        self.assertEqual(events[0]["start_time"], time(16, 0))
        self.assertEqual(events[0]["end_time"], time(18, 0))

    def test_kulturbahnhof_skips_vouchers_and_extracts_ticket_url(self):
        response = ics_response(
            ics_event(
                "UID:geschenkgutschein-1@example.test",
                "SUMMARY:Geschenkgutschein",
                "DTSTART:20261201T200000",
                "DTEND:20261201T210000",
            ),
            ics_event(
                "UID:event-1@example.test",
                "SUMMARY:Konzert",
                "DTSTART:20261201T200000",
                "DTEND:20261201T210000",
                "DESCRIPTION:Tickets: https://tickets.example/event\\nDetails",
            ),
            ics_event(
                "UID:event-2@example.test",
                "SUMMARY:Konzert",
                "DTSTART:20261201T200000",
                "DTEND:20261201T210000",
                "URL:https://original.example/event",
                "DESCRIPTION:Tickets: https://tickets.example/other\\nDetails",
            ),
        )

        events = list(KulturbahnhofHiltrupSpider().parse(response))

        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["url"], "https://tickets.example/event")
        self.assertEqual(events[1]["url"], "https://original.example/event")
        self.assertIsNone(events[0]["end_date"])
        self.assertIsNone(events[0]["end_time"])
