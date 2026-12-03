from scraping.spiders.ics import ICalendarSpider


class StLiudgerMsSpider(ICalendarSpider):
    name = "st_liudger_ms"

    defaults = {
        "source": "Pfarrei St. Liudger Münster",
        "source_license": None,
    }

    # Looks like the export of The Events Calendar, but the site has no
    # REST API (/wp-json/tribe/events/v1/events returns 404). The feed has
    # its own PRODID and was not cut off at 30 events (20 on 2026-12-03).
    ics_url = "https://www.kirche-mswest.de/termine/?ical=1"
    default_location = "Münster"
