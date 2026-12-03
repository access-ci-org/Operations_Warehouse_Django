import gzip, io, json, zlib
from django.db import DataError
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.generics import GenericAPIView
from rest_framework.parsers import JSONParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.authentication import BasicAuthentication, SessionAuthentication

from .models import *
from .serializers import *

from warehouse_tools.exceptions import MyAPIException
from warehouse_tools.responses import MyAPIResponse


# Maximum size of the (decompressed) JSON body we will accept
JSON_UPLOAD_MAX_BYTES = 400 * 1024 * 1024

class JSONDocument_Upload(GenericAPIView):
    '''
        Store an arbitrary JSON document. The request body is JSON, or gzipped
        JSON (send header "Content-Encoding: gzip"; gzip magic bytes are also
        detected). Optional query parameters "topic" and "about" label the document.
    '''
    permission_classes = (IsAuthenticated,)
    authentication_classes = (BasicAuthentication,)
    renderer_classes = (JSONRenderer,)
    serializer_class = JSONDocument_DbSerializer
    parser_classes = (JSONParser,)  # Documentation only; the body is parsed manually below

    @extend_schema(
        request={'application/json': OpenApiTypes.OBJECT},
        parameters=[OpenApiParameter('topic', str, OpenApiParameter.QUERY),
                    OpenApiParameter('about', str, OpenApiParameter.QUERY)],
        responses={201: JSONDocument_DbSerializer})
    def post(self, request, format=None, **kwargs):
        raw = request.body
        if len(raw) > JSON_UPLOAD_MAX_BYTES:
            raise MyAPIException(code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail='Request body too large')
        encoding = request.META.get('HTTP_CONTENT_ENCODING', '').strip().lower()
        if encoding == 'gzip' or raw[:2] == b'\x1f\x8b':
            try:
                with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:
                    raw = gz.read(JSON_UPLOAD_MAX_BYTES + 1)
            except (OSError, EOFError, zlib.error):
                raise MyAPIException(code=status.HTTP_400_BAD_REQUEST, detail='Invalid gzip data')
        elif encoding not in ('', 'identity'):
            raise MyAPIException(code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail='Unsupported Content-Encoding')
        if len(raw) > JSON_UPLOAD_MAX_BYTES:
            raise MyAPIException(code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail='JSON document too large')
        try:
            data = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            raise MyAPIException(code=status.HTTP_400_BAD_REQUEST, detail='Body is not valid JSON')

        try:
            doc = JSONDocument.objects.create(
                Topic=request.GET.get('topic', '')[:255],
                About=request.GET.get('about', '')[:255],
                Data=data,
                ReceivedFrom=(request.user.get_username() or '')[:255])
        except (DataError, ValueError):
            raise MyAPIException(code=status.HTTP_400_BAD_REQUEST, detail='JSON document cannot be stored')
        serializer = JSONDocument_DbSerializer(doc, context={'request': request})
        return MyAPIResponse({'results': serializer.data}, code=status.HTTP_201_CREATED)
