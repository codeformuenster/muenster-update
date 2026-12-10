from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from django import forms
from django.conf import settings
from django.db import DatabaseError
from django.http import Http404
from django.middleware.csrf import CsrfViewMiddleware
from django.test import RequestFactory, SimpleTestCase
from django_filters import FilterSet, filters
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import exceptions
from rest_framework.test import APIRequestFactory

from scraping.models import ScrapeRun

from . import links
from .exceptions import exception_handler
from .schema import CamelizingAutoSchema
from .views import ScrapeRunsViewSet, pending_migrations

EVENT_URL = "https://www.muenster.de/veranstaltungen/?id=1&lang=de"


class ExternalLinkTests(SimpleTestCase):
    def _query(self, link):
        return {k: v[0] for k, v in parse_qs(urlsplit(link).query).items()}

    def test_link_roundtrip_redirects(self):
        link = links.external_link(EVENT_URL)
        self.assertTrue(link.startswith("/external/?"))
        self.assertEqual(self._query(link)["url"], EVENT_URL)

        response = self.client.get(link)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], EVENT_URL)
        self.assertEqual(response["Referrer-Policy"], "no-referrer")

    def test_unsigned_url_is_rejected(self):
        response = self.client.get("/external/", {"url": "https://spam.example/"})
        self.assertEqual(response.status_code, 403)

    def test_signature_of_other_url_is_rejected(self):
        sig = links.sign(EVENT_URL)
        response = self.client.get("/external/", {"url": "https://spam.example/", "sig": sig})
        self.assertEqual(response.status_code, 403)

    def test_unusable_urls_get_no_link(self):
        bad = (None, "", "javascript:alert(1)", "//spam.example", "ftp://x")
        for url in bad:
            self.assertIsNone(links.external_link(url), url)

    def test_post_not_allowed(self):
        link = links.external_link(EVENT_URL)
        self.assertEqual(self.client.post(link).status_code, 405)


class HealthTests(SimpleTestCase):
    def test_health_endpoint(self):
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})


class ReadinessTests(SimpleTestCase):
    @patch("events.views.pending_migrations", return_value=set())
    def test_ready_without_pending_migrations(self, _):
        response = self.client.get("/readyz")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    @patch(
        "events.views.pending_migrations",
        return_value={("events", "0001_initial")},
    )
    def test_not_ready_with_pending_migrations(self, _):
        response = self.client.get("/readyz")
        self.assertEqual(response.status_code, 503)

    @patch(
        "events.views.pending_migrations",
        side_effect=DatabaseError("down"),
    )
    def test_not_ready_when_database_is_unavailable(self, _):
        response = self.client.get("/readyz")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"status": "database unavailable"})


class OpenAPISchemaTests(SimpleTestCase):
    def test_schema_contains_external_link(self):
        response = self.client.get("/openapi.json")
        self.assertEqual(response.status_code, 200)
        event = response.json()["components"]["schemas"]["Event"]
        self.assertIn("externalLink", event["properties"])

    def test_schema_contains_scrape_runs(self):
        response = self.client.get("/openapi.json")
        self.assertEqual(response.status_code, 200)
        schema = response.json()
        self.assertIn("/scrapes", schema["paths"])
        scrape_run = schema["components"]["schemas"]["ScrapeRun"]
        self.assertIn("durationSeconds", scrape_run["properties"])

    def test_event_filters_have_typed_parameters(self):
        schema = self.client.get("/openapi.json").json()
        parameters = {p["name"]: p for p in schema["paths"]["/events"]["get"]["parameters"]}

        self.assertEqual(parameters["location"]["schema"], {"type": "integer"})
        self.assertEqual(parameters["organizer"]["schema"], {"type": "integer"})
        self.assertEqual(parameters["minDate"]["schema"], {"type": "string", "format": "date"})
        self.assertEqual(parameters["maxDate"]["schema"], {"type": "string", "format": "date"})
        self.assertEqual(parameters["location"]["description"], "Location ID to filter events for")

    def test_builtin_parameter_descriptions_use_the_default_language(self):
        schema = self.client.get("/openapi.json").json()
        parameters = {p["name"]: p for p in schema["paths"]["/events"]["get"]["parameters"]}

        self.assertEqual(parameters["page"]["description"], "Eine Seitenzahl in der paginierten Ergebnismenge.")

    def test_choice_filters_include_their_enum(self):
        filter_ = filters.ChoiceFilter(choices=(("a", "A"), ("b", "B")))

        self.assertEqual(
            CamelizingAutoSchema.filter_schema(filter_),
            {"type": "string", "enum": ["a", "b"]},
        )

    def test_decimal_filters_map_to_number(self):
        number_filter = filters.NumberFilter()
        decimal_filter_cls = getattr(filters, "DecimalFilter", None)
        if decimal_filter_cls is None:

            class DecimalFilter(filters.NumberFilter):
                pass

            decimal_filter_cls = DecimalFilter

        self.assertEqual(CamelizingAutoSchema.filter_schema(number_filter), {"type": "integer"})
        self.assertEqual(CamelizingAutoSchema.filter_schema(decimal_filter_cls()), {"type": "number"})

    def test_number_filter_subclasses_with_decimal_fields_map_to_number(self):
        class PriceFilter(filters.NumberFilter):
            field_class = forms.DecimalField

        class RatingFilter(filters.NumberFilter):
            field_class = forms.FloatField

        class IdFilter(filters.NumberFilter):
            field_class = forms.IntegerField

        self.assertEqual(CamelizingAutoSchema.filter_schema(PriceFilter()), {"type": "number"})
        self.assertEqual(CamelizingAutoSchema.filter_schema(RatingFilter()), {"type": "number"})
        self.assertEqual(CamelizingAutoSchema.filter_schema(IdFilter()), {"type": "integer"})

    def test_decimal_filter_subclasses_map_to_number(self):
        class DecimalFilter(filters.NumberFilter):
            pass

        class SpecialDecimalFilter(DecimalFilter):
            pass

        self.assertEqual(CamelizingAutoSchema.filter_schema(SpecialDecimalFilter()), {"type": "number"})

    def test_decimal_filter_parameters_are_number(self):
        class PriceFilter(filters.NumberFilter):
            field_class = forms.DecimalField

        class CustomFilterSet(FilterSet):
            min_price = PriceFilter()

        class DummyView:
            filter_backends = [DjangoFilterBackend]

            def get_queryset(self):
                return None

        schema = CamelizingAutoSchema()
        schema.view = DummyView()
        with patch.object(DjangoFilterBackend, "get_filterset_class", return_value=CustomFilterSet):
            parameters = {p["name"]: p for p in schema.get_filter_parameters("/dummy", "GET")}

        self.assertEqual(parameters["min_price"]["schema"], {"type": "number"})

    def test_filter_parameter_missing_required_defaults_to_false(self):
        class FilterWithoutRequired(filters.NumberFilter):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.extra.pop("required", None)

        class CustomFilterSet(FilterSet):
            min_score = FilterWithoutRequired()

        class DummyView:
            filter_backends = [DjangoFilterBackend]

            def get_queryset(self):
                return None

        schema = CamelizingAutoSchema()
        schema.view = DummyView()
        with patch.object(DjangoFilterBackend, "get_filterset_class", return_value=CustomFilterSet):
            parameters = {p["name"]: p for p in schema.get_filter_parameters("/dummy", "GET")}

        self.assertFalse(parameters["min_score"]["required"])
        self.assertEqual(parameters["min_score"]["schema"], {"type": "integer"})


class ExceptionHandlerTests(SimpleTestCase):
    def test_http404_uses_the_translated_drf_not_found_response(self):
        response = exception_handler(Http404("raw message"), {})

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.data, {"detail": exceptions.NotFound().detail})
        self.assertNotEqual(response.data["detail"], "raw message")


class ScrapeRunsApiTests(SimpleTestCase):
    def test_lists_latest_scrape_runs(self):
        started_at = datetime(2026, 11, 30, 13, 0, tzinfo=timezone.utc)
        run = ScrapeRun(
            scraper="k3",
            status=ScrapeRun.Status.SUCCESS,
            started_at=started_at,
            finished_at=started_at + timedelta(seconds=5),
            items_scraped=7,
            request_count=3,
            response_count=3,
            redirect_count=2,
            http_error_count=1,
        )

        with patch.object(ScrapeRun.objects, "latest_per_scraper", return_value=[run]):
            request = APIRequestFactory().get("/scrapes")
            response = ScrapeRunsViewSet.as_view({"get": "list"})(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(len(response.data["results"]), 1)
        run_data = response.data["results"][0]
        self.assertEqual(run_data["scraper"], "k3")
        self.assertEqual(run_data["status"], "success")
        self.assertEqual(run_data["duration_seconds"], 5.0)
        self.assertEqual(run_data["items_scraped"], 7)
        self.assertEqual(run_data["redirect_count"], 2)


class PendingMigrationTests(SimpleTestCase):
    def test_applied_migrations_from_recorder_are_a_dict(self):
        graph = MagicMock()
        graph.leaf_nodes.return_value = [("events", "0002_second")]
        graph.forwards_plan.return_value = [
            ("events", "0001_initial"),
            ("events", "0002_second"),
        ]

        with (
            patch("events.views.MigrationLoader") as loader,
            patch("events.views.MigrationRecorder") as recorder,
        ):
            loader.return_value.graph = graph
            recorder.return_value.applied_migrations.return_value = {("events", "0001_initial"): "2026-01-01 00:00:00"}

            self.assertEqual(pending_migrations(), {("events", "0002_second")})


class CsrfOriginTests(SimpleTestCase):
    def _request(self, origin):
        return RequestFactory().post(
            "/admin/login/",
            HTTP_HOST="testserver",
            HTTP_ORIGIN=origin,
            HTTP_X_FORWARDED_PROTO="https",
        )

    def test_same_https_origin_is_accepted(self):
        self.assertTrue(CsrfViewMiddleware(lambda request: None)._origin_verified(self._request("https://testserver")))

    def test_foreign_origin_is_rejected(self):
        self.assertFalse(
            CsrfViewMiddleware(lambda request: None)._origin_verified(self._request("https://evil.example"))
        )


class SettingsTests(SimpleTestCase):
    def test_localhost_is_not_a_trusted_csrf_origin(self):
        self.assertNotIn("https://localhost", settings.CSRF_TRUSTED_ORIGINS)

    def test_trusted_csrf_origins_include_a_scheme(self):
        self.assertTrue(all(origin.startswith("https://") for origin in settings.CSRF_TRUSTED_ORIGINS))

    def test_proxy_tls_header_is_enabled(self):
        self.assertEqual(
            settings.SECURE_PROXY_SSL_HEADER,
            ("HTTP_X_FORWARDED_PROTO", "https"),
        )


class LoggingTests(SimpleTestCase):
    def test_access_logs_go_to_stdout(self):
        self.assertEqual(
            settings.LOGGING["loggers"]["django.server"]["handlers"],
            ["stdout"],
        )
        self.assertEqual(
            settings.LOGGING["handlers"]["stdout"]["stream"],
            "ext://sys.stdout",
        )

    def test_request_errors_go_to_stderr(self):
        self.assertEqual(
            settings.LOGGING["loggers"]["django.request"]["handlers"],
            ["stderr"],
        )
        self.assertEqual(
            settings.LOGGING["handlers"]["stderr"]["stream"],
            "ext://sys.stderr",
        )
