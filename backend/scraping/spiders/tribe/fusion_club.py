from scraping.spiders.tribe import TribeEventsSpider


class FusionClubSpider(TribeEventsSpider):
    name = "fusion_club"

    defaults = {
        "source": "Fusion Club",
        "source_license": None,
    }

    base_url = "https://www.fusion-club.de"
    default_location = "Hafenweg 46, 48155 Münster"
