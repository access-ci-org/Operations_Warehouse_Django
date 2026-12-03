from django.db import models

#
# Arbitrary JSON documents submitted through the API
#   Topic/About are optional labels supplied as query parameters on POST
#
class JSONDocument(models.Model):
    id = models.BigAutoField(primary_key=True)
    Topic = models.CharField(db_index=True, max_length=255, blank=True, default='')
    About = models.CharField(db_index=True, max_length=255, blank=True, default='')
    Data = models.JSONField()
    ReceivedAt = models.DateTimeField(auto_now_add=True, db_index=True)
    ReceivedFrom = models.CharField(max_length=255, blank=True, default='')
    def __str__(self):
        return str(self.id)
