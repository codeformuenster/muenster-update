from scraping.spiders.tribe import TribeEventsSpider


class RepaircafeMsSpider(TribeEventsSpider):
    name = "repaircafe_ms"

    defaults = {
        "source": "Repair Café Münster",
        "source_license": None,
    }

    base_url = "https://repaircafe-muenster.de"
