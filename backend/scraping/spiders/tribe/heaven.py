from scraping.spiders.tribe import TribeEventsSpider


class HeavenSpider(TribeEventsSpider):
    name = "heaven"

    defaults = {
        "source": "heaven Münster",
        "source_license": None,
    }

    base_url = "https://heaven-muenster.de"
    default_location = "Hafenweg 46, 48155 Münster"
