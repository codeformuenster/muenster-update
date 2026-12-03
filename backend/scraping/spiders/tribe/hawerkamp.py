from scraping.spiders.tribe import TribeEventsSpider


class HawerkampSpider(TribeEventsSpider):
    name = "hawerkamp"

    defaults = {
        "source": "Hawerkamp 31 e.V.",
        "source_license": None,
    }

    base_url = "https://am-hawerkamp.de"
