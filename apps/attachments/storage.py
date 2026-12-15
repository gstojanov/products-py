from django.core.files.storage import default_storage


def delete_stored_file(path):
    """Remove a file from the storage. Raises on storage errors; a missing file is not an error."""
    default_storage.delete(path)
