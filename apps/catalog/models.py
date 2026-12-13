
from django.db import models

# Create your models here.

class Category(models.Model):
    name = models.CharField(max_length=255, unique=False)
    description = models.CharField(max_length=1024, blank=True, null=True)
    version = models.PositiveIntegerField(default=1)
    # Order among siblings (same parent): by position, then by name
    position = models.IntegerField(default=0)
    parent = models.ForeignKey(
        'self', null=True, blank=True,
        on_delete=models.PROTECT,        # can't delete a category that has subcategories
        related_name='children',
    )

    def __str__(self):
        return self.name

