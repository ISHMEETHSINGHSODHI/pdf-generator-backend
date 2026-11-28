import uuid

from django.db import models


class GeneratedDocument(models.Model):
    """Audit record of a generate call. The file itself is NOT stored here:
    it lives in the Redis "documents" cache and disappears after
    DOCUMENT_TTL_SECONDS. The download token is never stored in the DB."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    template = models.ForeignKey("doc_templates.Template", on_delete=models.SET_NULL, null=True,
                                 related_name="documents")
    template_version = models.ForeignKey("doc_templates.TemplateVersion", on_delete=models.SET_NULL,
                                         null=True, related_name="documents")
    format = models.CharField(max_length=4)
    file_name = models.CharField(max_length=150)
    size_bytes = models.PositiveIntegerField()
    render_ms = models.PositiveIntegerField()
    client_ip = models.GenericIPAddressField(null=True, blank=True)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.file_name} ({self.created_at:%Y-%m-%d %H:%M})"
