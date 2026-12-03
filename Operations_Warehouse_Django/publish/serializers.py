from rest_framework import serializers
from .models import *

class JSONDocument_DbSerializer(serializers.ModelSerializer):
    class Meta:
        model = JSONDocument
        fields = ['id', 'Topic', 'About', 'Data', 'ReceivedAt', 'ReceivedFrom']
