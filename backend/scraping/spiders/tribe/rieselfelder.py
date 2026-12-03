from scraping.spiders.tribe import TribeEventsSpider


class RieselfelderSpider(TribeEventsSpider):
    name = "rieselfelder"

    defaults = {
        "source": "Biologische Station Rieselfelder Münster",
        "source_license": None,
    }

    base_url = "https://rieselfelder-muenster.de"
