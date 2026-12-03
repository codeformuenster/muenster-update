from scraping.spiders.tribe import TribeEventsSpider


class AlzheimerMsSpider(TribeEventsSpider):
    name = "alzheimer_ms"

    defaults = {
        "source": "Alzheimer Gesellschaft Münster e.V.",
        "source_license": None,
    }

    base_url = "https://alzheimer-muenster.de"
