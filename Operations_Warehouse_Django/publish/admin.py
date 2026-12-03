from django.contrib import admin
from publish.models import *


class JSONDocument_Admin(admin.ModelAdmin):
    list_display = ('Topic', 'About', 'ReceivedAt', 'ReceivedFrom', 'id')
    list_display_links = ['id']
    search_fields = ['Topic', 'About', 'Data']

admin.site.register(JSONDocument, JSONDocument_Admin)
