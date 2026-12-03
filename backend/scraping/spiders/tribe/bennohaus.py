from scraping.spiders.tribe import TribeEventsSpider


class BennohausSpider(TribeEventsSpider):
    name = "bennohaus"

    defaults = {
        "source": "Bennohaus",
        "source_license": None,
    }

    base_url = "https://bennohaus.de"
