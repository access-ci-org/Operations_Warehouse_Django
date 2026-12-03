from django.urls import path
from .views import *

urlpatterns = [
    path('v1/jsondocument/', JSONDocument_Upload.as_view(), name='jsondocument-upload'),
]
