import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class InvalidTaskTransition(ValueError):
    """Raised when a Task status change violates the lifecycle contract."""


class Task(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"
        INTERRUPTED = "interrupted", "Interrupted"
        TIMED_OUT = "timed_out", "Timed out"

    TERMINAL_STATUSES = frozenset(
        {
            Status.COMPLETED,
            Status.FAILED,
            Status.CANCELLED,
            Status.INTERRUPTED,
            Status.TIMED_OUT,
        }
    )
    RESUMABLE_STATUSES = frozenset(
        {
            Status.FAILED,
            Status.INTERRUPTED,
            Status.TIMED_OUT,
        }
    )
    ALLOWED_TRANSITIONS = {
        Status.QUEUED: frozenset({Status.RUNNING, Status.CANCELLED}),
        Status.RUNNING: frozenset(
            {
                Status.COMPLETED,
                Status.FAILED,
                Status.INTERRUPTED,
                Status.TIMED_OUT,
            }
        ),
        Status.COMPLETED: frozenset(),
        Status.FAILED: frozenset(),
        Status.CANCELLED: frozenset(),
        Status.INTERRUPTED: frozenset(),
        Status.TIMED_OUT: frozenset(),
    }

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="tasks",
    )
    name = models.CharField(max_length=200, blank=True, default="")
    task_type = models.CharField(max_length=100)
    module_version = models.CharField(max_length=50)
    parameters = models.JSONField()
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.QUEUED,
    )
    progress = models.PositiveSmallIntegerField(null=True, blank=True)
    result = models.JSONField(null=True, blank=True)
    partial_result = models.JSONField(null=True, blank=True)
    checkpoint = models.JSONField(null=True, blank=True)
    checkpoint_updated_at = models.DateTimeField(null=True, blank=True)
    error = models.TextField(null=True, blank=True)
    time_limit_seconds = models.PositiveIntegerField(null=True, blank=True)
    frame_interval = models.PositiveIntegerField(default=1)
    overtake_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    execution_claimed_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    # This is deliberately not a ForeignKey: the ID belongs to Procrastinate's
    # internal queue table and is only a correlation value for this MVP.
    queue_job_id = models.BigIntegerField(null=True, blank=True)
    parent_task = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="resumed_tasks",
    )

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=("owner", "created_at")),
            models.Index(fields=("status",)),
            models.Index(fields=("status", "created_at", "id")),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(progress__isnull=True) | Q(progress__range=(0, 100)),
                name="jobs_task_progress_0_100",
            ),
            models.CheckConstraint(
                condition=Q(time_limit_seconds__isnull=True)
                | Q(time_limit_seconds__gt=0),
                name="jobs_task_time_limit_positive",
            ),
            models.CheckConstraint(
                condition=Q(overtake_count__gte=0),
                name="jobs_task_overtake_nonnegative",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            previous_status = type(self).objects.filter(pk=self.pk).values_list(
                "status", flat=True
            ).first()
            if previous_status is None:
                raise InvalidTaskTransition(f"Task {self.pk} does not exist.")
            if self.status != previous_status:
                allowed = self.ALLOWED_TRANSITIONS[previous_status]
                if self.status not in allowed:
                    raise InvalidTaskTransition(
                        f"Cannot change Task {self.pk} from {previous_status} "
                        f"to {self.status}."
                    )
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.id} ({self.task_type}, {self.status})"


class TaskFrame(models.Model):
    """Immutable-by-step history of computation states for visualization."""

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="frames")
    step = models.PositiveIntegerField()
    saved_at = models.DateTimeField(auto_now_add=True)
    data = models.JSONField()

    class Meta:
        ordering = ("step", "id")
        constraints = [
            models.UniqueConstraint(
                fields=("task", "step"), name="jobs_taskframe_task_step_unique"
            )
        ]
        indexes = [models.Index(fields=("task", "step"))]


class TaskMessage(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="messages")
    created_at = models.DateTimeField(auto_now_add=True)
    text = models.TextField()
    progress = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        ordering = ("id",)
        constraints = [
            models.CheckConstraint(
                condition=Q(progress__isnull=True) | Q(progress__range=(0, 100)),
                name="jobs_taskmessage_progress_0_100",
            )
        ]


class TaskAdmissionLock(models.Model):
    """Singleton row used to serialize concurrent admission checks."""

    id = models.PositiveSmallIntegerField(primary_key=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "task admission lock"
        verbose_name_plural = "task admission lock"
