from django.db import models


class LogLevel(models.Model):
    """The log level of the application (one row), changed manually. See apps/core/logs.py."""

    level = models.CharField(max_length=8, default='WARNING',
                             choices=[(name, name) for name in ('DEBUG', 'INFO', 'WARNING', 'ERROR')])
    modified_on = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.level
