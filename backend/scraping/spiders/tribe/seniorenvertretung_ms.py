from scraping.spiders.tribe import TribeEventsSpider


class SeniorenvertretungMsSpider(TribeEventsSpider):
    name = "seniorenvertretung_ms"

    defaults = {
        "source": "Kommunale Seniorenvertretung Münster",
        "source_license": None,
    }

    base_url = "https://seniorenvertretung-muenster.de"
