from django.core.files.storage import default_storage
from opentelemetry import trace

tracer = trace.get_tracer(__name__)


@tracer.start_as_current_span('storage.delete')
def delete_stored_file(path):
    """Remove a file from the storage. Raises on storage errors; a missing file is not an error."""
    default_storage.delete(path)
