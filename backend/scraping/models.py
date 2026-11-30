from django.db import models
from django.db.models import OuterRef, Subquery


class ScrapeRunQuerySet(models.QuerySet):
    def latest_per_scraper(self):
        latest = (
            self.filter(scraper=OuterRef("scraper"))
            .order_by("-started_at", "-id")
            .values("id")[:1]
        )
        return self.filter(id__in=Subquery(latest)).order_by(
            "scraper", "-started_at"
        )


class ScrapeRun(models.Model):
    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        SUCCESS = "success", "Success"
        FAILED = "failed", "Failed"

    scraper = models.CharField(max_length=255, db_index=True)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.RUNNING,
    )
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    items_scraped = models.PositiveIntegerField(default=0)
    request_count = models.PositiveIntegerField(default=0)
    response_count = models.PositiveIntegerField(default=0)
    redirect_count = models.PositiveIntegerField(default=0)
    http_error_count = models.PositiveIntegerField(default=0)
    spider_error_count = models.PositiveIntegerField(default=0)
    finish_reason = models.CharField(max_length=255, blank=True)
    error_message = models.TextField(blank=True)

    objects = ScrapeRunQuerySet.as_manager()

    class Meta:
        ordering = ["-started_at"]
        indexes = [models.Index(fields=["scraper", "-started_at"])]

    def __str__(self):
        return f"{self.scraper} {self.started_at}"

    @property
    def duration_seconds(self):
        if self.finished_at is None:
            return None
        return (self.finished_at - self.started_at).total_seconds()
