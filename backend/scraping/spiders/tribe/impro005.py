from scraping.spiders.tribe import TribeEventsSpider


class Impro005Spider(TribeEventsSpider):
    name = "impro005"

    defaults = {
        "source": "IMPRO 005",
        "source_license": None,
    }

    base_url = "https://impro005.de"
