from django.core.management.base import BaseCommand, CommandError
from scrapy.crawler import CrawlerProcess
from scrapy.settings import Settings
from scrapy.spiderloader import SpiderLoader


class Command(BaseCommand):
    help = "Crawl events and populate database"

    def add_arguments(self, parser):
        parser.add_argument(
            "spider",
            nargs="*",
            help=("Name(s) of spider(s) to run. Will run all spiders if missing."),
        )

    def handle(self, *args, **options):
        settings = Settings(
            {
                "SPIDER_MODULES": ["scraping.spiders"],
                "REMOTE_CONTROL_ENABLED": False,
                "TELNETCONSOLE_ENABLED": False,
            }
        )
        spider_loader = SpiderLoader(settings)
        # Run all spiders if none specified
        spiders = options["spider"] or spider_loader.list()
        spider_classes = []
        for spider_name in spiders:
            try:
                spider_classes.append(spider_loader.load(spider_name))
            except KeyError as e:
                raise CommandError(f"Unknown spider: {spider_name}") from e
        process = CrawlerProcess(settings=settings)
        for spider_class in spider_classes:
            process.crawl(spider_class)
        process.start()
        if process.bootstrap_failed:
            raise CommandError("At least one spider failed to start")
