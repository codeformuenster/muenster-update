from scraping.spiders.tribe import TribeEventsSpider


class FadeClubSpider(TribeEventsSpider):
    name = "fade_club"

    defaults = {
        "source": "Fade Club",
        "source_license": None,
    }

    base_url = "https://www.fade-club.de"
    default_location = "Am Hawerkamp 31, 48155 Münster"
