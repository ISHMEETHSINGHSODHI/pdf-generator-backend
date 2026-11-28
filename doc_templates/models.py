import uuid

from django.db import models

from rendering.pdf import FORMATS


class TemplateAsset(models.Model):
    """An image uploaded for use in templates (logo, background, stamp...).

    The image bytes live in the database (`data`) so uploads survive
    redeploys on hosts with an ephemeral disk (Render). `file` is only kept
    for images uploaded before that change and is no longer written.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    data = models.BinaryField(null=True, editable=False)
    file = models.FileField(upload_to="assets/%Y/%m/", blank=True)
    original_name = models.CharField(max_length=255, blank=True)
    mime_type = models.CharField(max_length=50)
    width_px = models.PositiveIntegerField()
    height_px = models.PositiveIntegerField()
    size_bytes = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.original_name or str(self.id)

    def read_bytes(self) -> bytes | None:
        if self.data is not None:
            return bytes(self.data)
        if self.file:
            try:
                with self.file.open("rb") as fh:
                    return fh.read()
            except OSError:
                return None
        return None


class Template(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        PUBLISHED = "published", "Published"
        ARCHIVED = "archived", "Archived"

    FORMAT_CHOICES = [(k, k.upper()) for k in FORMATS]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=150)
    slug = models.SlugField(max_length=150, unique=True)
    description = models.TextField(blank=True)

    # Denormalised from layout["page"] for listing/filtering; layout is the source of truth.
    page_size = models.CharField(max_length=10)
    orientation = models.CharField(max_length=10, default="portrait")
    width_mm = models.DecimalField(max_digits=7, decimal_places=2)
    height_mm = models.DecimalField(max_digits=7, decimal_places=2)

    layout = models.JSONField(help_text="Working draft edited by the designer.")
    default_format = models.CharField(max_length=4, choices=FORMAT_CHOICES, default="pdf")
    # Optional variable field whose value becomes the download link,
    # e.g. "epic_number" -> https://host/d/ABC1234567. Empty = random token link.
    link_field = models.CharField(max_length=50, blank=True, default="")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    current_version = models.ForeignKey(
        "TemplateVersion", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return self.name

    def sync_page_fields(self):
        page = self.layout["page"]
        self.page_size = page["size"]
        self.orientation = page["orientation"]
        self.width_mm = page["width_mm"]
        self.height_mm = page["height_mm"]

    @property
    def has_unpublished_changes(self) -> bool:
        return self.current_version is None or self.current_version.layout != self.layout


class TemplateVersion(models.Model):
    """Immutable snapshot of a layout, created on publish. Generation always
    uses the template's current_version, so editing the draft never changes
    what the generate API produces until the next publish."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    template = models.ForeignKey(Template, on_delete=models.CASCADE, related_name="versions")
    version = models.PositiveIntegerField()
    layout = models.JSONField()
    fields_schema = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-version"]
        constraints = [
            models.UniqueConstraint(fields=["template", "version"], name="uniq_template_version"),
        ]

    def __str__(self):
        return f"{self.template.name} v{self.version}"
