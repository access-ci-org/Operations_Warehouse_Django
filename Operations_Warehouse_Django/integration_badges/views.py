import traceback
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.renderers import JSONRenderer, TemplateHTMLRenderer
from rest_framework.response import Response
from rest_framework import permissions, status
from rest_framework.generics import GenericAPIView
from django.db import transaction
from django.utils import timezone
from django.http import HttpResponse
from django.conf import settings
from django.db.models import Q
from django.db.models import Subquery, OuterRef, Exists, Max, Count, F
from django.contrib.auth.models import Permission
from itertools import chain

import base64
from urllib.parse import urlparse

from integration_badges.models import *
from integration_badges.serializers import *
from cider.serializers import *

from warehouse_tools.exceptions import MyAPIException
from warehouse_tools.responses import MyAPIResponse

from drf_spectacular.utils import extend_schema, OpenApiParameter
import logging

from .models import Resource_Badge_Workflow
from .permissions import IsRoadmapMaintainer, IsBadgeMaintainer, IsCoordinator, IsImplementer, IsConcierge, IsAccessStaff, ReadOnly

log = logging.getLogger(f'access-ci.{__name__}')

badging_types = (
    "Compute",
    "Storage",
    "Network",
    "Data",
)  # Expand as more roadmaps with badges are rolled out
badging_statuses = (
    "coming soon",
    "friendly",
    "pre-production",
    "production",
    "post-production",
)
badging_filter = (
    Q(cider_type__in=badging_types)
    & Q(latest_status__in=badging_statuses)
    & Q(project_affiliation__icontains="ACCESS")
)

if hasattr(settings, "DISABLE_PERMISSIONS_FOR_DEBUGGING"):
    if settings.DISABLE_PERMISSIONS_FOR_DEBUGGING == "True":
        DISABLE_PERMISSIONS_FOR_DEBUGGING = True
    else:
        DISABLE_PERMISSIONS_FOR_DEBUGGING = False
    # DISABLE_PERMISSIONS_FOR_DEBUGGING = settings.DISABLE_PERMISSIONS_FOR_DEBUGGING
else:
    DISABLE_PERMISSIONS_FOR_DEBUGGING = False


def get_group_id(info_resourceid):
    try:
        cidergroup = CiderGroups.objects.filter(
            info_resourceids__contains=[info_resourceid]
        ).first()
    except Exception:
        return False
    if not cidergroup:
        raise (ResourceIDError(f"{info_resourceid} not found in any CiderGroup"))
        return False
    else:
        return cidergroup.info_groupid


# _Detail_ includes all fields from a Model
# _Full_ includes fields from a model and dependent Models (i.e. roadmap badges, badge tasks, ..)
# _Min_ serializers include minimum set of fields


class Roadmap_Full_v1(GenericAPIView):
    """
    Integration Roadmap(s) and related Badge details View
    """

    if DISABLE_PERMISSIONS_FOR_DEBUGGING:
        permission_classes = (AllowAny,)
    else:
        permission_classes = [IsRoadmapMaintainer | ReadOnly]

    renderer_classes = (JSONRenderer,)
    serializer_class = Roadmap_Full_Serializer

    def get(self, request, format=None, **kwargs):
        roadmap_id = self.kwargs.get("roadmap_id")
        if roadmap_id:
            try:
                items = Roadmap.objects.get(pk=roadmap_id)
                many = False
            except Roadmap.DoesNotExist:
                raise MyAPIException(
                    code=status.HTTP_404_NOT_FOUND,
                    detail="Specified roadmap_id not found",
                )
        else:
            items = Roadmap.objects.all()
            many = True

        serializer = self.serializer_class(
            items, context={"request": request}, many=many
        )
        return MyAPIResponse({"results": serializer.data})


    def post(self, request, format=None, **kwargs):
        roadmap_id = self.kwargs.get('roadmap_id')

        name = request.data.get('name')
        graphic = request.data.get('graphic') # base64_image_string
        executive_summary = request.data.get('executive_summary')
        infrastructure_types = request.data.get('infrastructure_types')
        integration_coordinators = request.data.get('integration_coordinators')
        status = request.data.get('status')
        badges = request.data.get('badges')

        for badge in badges:
            try:
                Badge.objects.get(badge_id=badge.get('badge_id'))
            except Badge.DoesNotExist:
                raise MyAPIException(code=status.HTTP_404_NOT_FOUND, detail=f'Badge not found ({badge.get("badge_id")})')

        if roadmap_id:
            try:
                roadmap = Roadmap.objects.get(roadmap_id=roadmap_id)
            except Roadmap.DoesNotExist:
                raise MyAPIException(code=status.HTTP_404_NOT_FOUND, detail=f'Roadmap not found ({roadmap_id})')

            roadmap.name = name
            roadmap.executive_summary = executive_summary
            roadmap.infrastructure_types = infrastructure_types
            roadmap.integration_coordinators = integration_coordinators
            roadmap.status = status

            roadmap.save()

            Roadmap_Badge.objects.filter(roadmap_id=roadmap_id).delete()
        else:
            roadmap = Roadmap(
                name=name,
                executive_summary=executive_summary,
                infrastructure_types=infrastructure_types,
                integration_coordinators=integration_coordinators,
                status=status
            )
            roadmap.save()

        # The graphic is updated only if the input is a data url
        if urlparse(graphic).scheme == 'data':
            try:
                graphic_timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
                graphic = get_image_content_file_from_base64(
                    graphic, file_name=f"roadmap-{roadmap.roadmap_id}-graphic-{graphic_timestamp}")
                roadmap.graphic = graphic
                roadmap.save()
            except Exception:
                traceback.print_exc()

        for sequence_no in range(len(badges)):
            badge = badges[sequence_no]
            Roadmap_Badge(
                roadmap=roadmap,
                badge_id=badge.get('badge_id'),
                sequence_no=sequence_no,
                required=badge.get('required')
            ).save()


        serializer = self.serializer_class(roadmap, context={'request': request}, many=False)
        return MyAPIResponse({'results': serializer.data})


class Badge_Full_v1(GenericAPIView):
    """
    Integration Badge(s) and pre-requisites
    """

    if DISABLE_PERMISSIONS_FOR_DEBUGGING:
        permission_classes = (AllowAny,)
    else:
        permission_classes = [IsBadgeMaintainer | ReadOnly]

    renderer_classes = (JSONRenderer,)
    serializer_class = Badge_Full_Serializer

    def get(self, request, format=None, **kwargs):
        badge_id = self.kwargs.get("badge_id")
        if badge_id:
            try:
                item = Badge.objects.get(pk=badge_id)
                many = False
            except Badge.DoesNotExist:
                raise MyAPIException(
                    code=status.HTTP_404_NOT_FOUND,
                    detail="Specified badge_id not found",
                )
        else:
            item = Badge.objects.all()
            many = True

        serializer = self.serializer_class(
            item, context={"request": request}, many=many
        )
        return MyAPIResponse({"results": serializer.data})


    def post(self, request, format=None, **kwargs):
        badge_id = self.kwargs.get('badge_id')

        name = request.data.get('name')
        researcher_summary = request.data.get('researcher_summary')
        graphic = request.data.get('graphic') # base64_image_string
        resource_provider_summary = request.data.get('resource_provider_summary')
        verification_summary = request.data.get('verification_summary')
        verification_method = request.data.get('verification_method')
        default_badge_access_url = request.data.get('default_badge_access_url')
        default_badge_access_url_label = request.data.get('default_badge_access_url_label')
        prerequisites = request.data.get('prerequisites')
        tasks = request.data.get('tasks')

        for prerequisite in prerequisites:
            try:
                Badge.objects.get(badge_id=prerequisite.get('badge_id'))
            except Badge.DoesNotExist:
                raise MyAPIException(code=status.HTTP_404_NOT_FOUND,
                                     detail=f'Badge not found ({prerequisite.get("badge_id")})')

        for task in tasks:
            try:
                Task.objects.get(task_id=task.get('task_id'))
            except Task.DoesNotExist:
                raise MyAPIException(code=status.HTTP_404_NOT_FOUND,
                                     detail=f'Task not found ({task.get("task_id")})')

        if badge_id:
            try:
                badge = Badge.objects.get(badge_id=badge_id)
            except Badge.DoesNotExist:
                raise MyAPIException(code=status.HTTP_404_NOT_FOUND, detail=f'Badge not found ({badge_id})')

            badge.name = name
            badge.researcher_summary = researcher_summary
            badge.resource_provider_summary = resource_provider_summary
            badge.verification_summary = verification_summary
            badge.verification_method = verification_method
            badge.default_badge_access_url = default_badge_access_url
            badge.default_badge_access_url_label = default_badge_access_url_label

            badge.save()

            Badge_Task.objects.filter(badge_id=badge_id).delete()
            Badge_Prerequisite_Badge.objects.filter(badge_id=badge_id).delete()
        else:
            badge = Badge(
                name=name,
                researcher_summary=researcher_summary,
                resource_provider_summary=resource_provider_summary,
                verification_summary=verification_summary,
                verification_method=verification_method,
                default_badge_access_url=default_badge_access_url,
                default_badge_access_url_label=default_badge_access_url_label
            )
            badge.save()

        # The graphic is updated only if the input is a data url
        if urlparse(graphic).scheme == 'data':
            try:
                graphic_timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
                graphic = get_image_content_file_from_base64(
                    graphic, file_name=f"badge-{badge.badge_id}-graphic-{graphic_timestamp}")
                badge.graphic = graphic
                badge.save()
            except Exception:
                traceback.print_exc()

        for sequence_no in range(len(tasks)):
            task = tasks[sequence_no]
            Badge_Task(
                badge=badge,
                task_id=task.get('task_id'),
                sequence_no=sequence_no,
                required=task.get('required')
            ).save()

        for sequence_no in range(len(prerequisites)):
            prerequisite = prerequisites[sequence_no]
            Badge_Prerequisite_Badge(
                badge=badge,
                prerequisite_badge_id=prerequisite.get('badge_id'),
                sequence_no=sequence_no,
                # required=prerequisite.get('required')
            ).save()

        serializer = self.serializer_class(badge, context={'request': request}, many=False)
        return MyAPIResponse({'results': serializer.data})



class Task_Full_v1(GenericAPIView):
    '''
    Integration Badge(s) and pre-requisites
    '''

    if DISABLE_PERMISSIONS_FOR_DEBUGGING:
        permission_classes = (AllowAny,)
    else:
        permission_classes = [IsBadgeMaintainer | ReadOnly]

    renderer_classes = (JSONRenderer,)
    serializer_class = Task_Full_Serializer

    def get(self, request, format=None, **kwargs):
        task_id = self.kwargs.get('task_id')

        if task_id:
            try:
                task = Task.objects.get(pk=task_id)
                serializer = self.serializer_class(task, context={'request': request}, many=False)
            except Task.DoesNotExist:
                raise MyAPIException(code=status.HTTP_404_NOT_FOUND, detail='Specified task_id not found')
        else:
            tasks = Task.objects.all()
            serializer = self.serializer_class(tasks, context={'request': request}, many=True)

        return MyAPIResponse({'results': serializer.data})

    def post(self, request, format=None, **kwargs):
        task_id = self.kwargs.get('task_id')

        name = request.data.get('name')
        technical_summary = request.data.get('technical_summary')
        task_experts = request.data.get('task_experts')
        implementor_roles = request.data.get('implementor_roles')
        detailed_instructions_url = request.data.get('detailed_instructions_url')

        if task_id:
            try:
                task = Task.objects.get(pk=task_id)
                task.name = name
                task.technical_summary = technical_summary
                task.task_experts = task_experts
                task.implementor_roles = implementor_roles
                task.detailed_instructions_url = detailed_instructions_url
            except Task.DoesNotExist:
                raise MyAPIException(code=status.HTTP_404_NOT_FOUND, detail='Specified task_id not found')
        else:
            task = Task(
                name=name,
                technical_summary=technical_summary,
                task_experts=task_experts,
                implementor_roles=implementor_roles,
                detailed_instructions_url=detailed_instructions_url
            )

        task.save()

        serializer = self.serializer_class(task, context={'request': request}, many=False)
        return MyAPIResponse({'results': serializer.data})


class Roadmap_Review_v1(GenericAPIView):
    """
    Integration Roadmap Review Details
    """

    permission_classes = (ReadOnly,)
    authentication_classes = []
    renderer_classes = (JSONRenderer, TemplateHTMLRenderer)
    serializer_class = Roadmap_Review_Serializer

    # @extend_schema(operation_id="get_roadmap_review")
    def get(self, request, format=None, **kwargs):
        roadmaps_nav = Roadmap_Review_Nav_Serializer(
            Roadmap.objects.all(), context={"request": request}, many=True
        ).data
        roadmap_id = self.kwargs.get("roadmap_id", roadmaps_nav[0]["roadmap_id"])
        roadmap = Roadmap.objects.get(pk=roadmap_id)
        serializer = self.serializer_class(roadmap, context={"request": request})
        results = {"roadmaps_nav": roadmaps_nav, "roadmap": serializer.data}
        if request.accepted_renderer.format == "html":
            return MyAPIResponse(
                {"results": results},
                template_name="integration_badges/roadmap_rp_information.html",
            )
        else:
            return MyAPIResponse({"results": results})


class Badge_Review_v1(GenericAPIView):
    """
    Badge Review Details
    """

    permission_classes = (ReadOnly,)
    authentication_classes = []
    renderer_classes = (JSONRenderer, TemplateHTMLRenderer)
    serializer_class = Badge_Review_Serializer

    @extend_schema(
        # operation_id="get_badge_review",
        parameters=[
            OpenApiParameter(
                name="mode",
                description="View mode",
                type=str,
                required=False,
                location=OpenApiParameter.PATH,
                enum=["badges", "badgeresources"],
                #                , 'resourcebadges'],
                default="badges",
            )
        ],
    )
    def get(self, request, format=None, **kwargs):
        mode = request.query_params.get("mode", "badges")
        roadmap_ids = set(
            i.roadmap_id for i in Roadmap.objects.filter(status="Production")
        )
        roadmap_badge_ids = set(
            i.badge_id for i in Roadmap_Badge.objects.filter(roadmap_id__in=roadmap_ids)
        )
        badges = Badge.objects.filter(badge_id__in=roadmap_badge_ids).order_by("name")
        if mode in ("badgeresources"):
            serializer = Badge_Review_Extended_Serializer(
                badges, context={"request": request}, many=True
            )
        else:
            serializer = self.serializer_class(
                badges, context={"request": request}, many=True
            )
        results = {"mode": mode, "badges": serializer.data}
        if mode in ("badgeresources"):
            results["roadmap_ids"] = roadmap_ids

        if request.accepted_renderer.format == "html":
            return MyAPIResponse(
                {"results": results},
                template_name="integration_badges/badge_user_information.html",
            )
        else:
            return MyAPIResponse({"results": results})


class Badge_Verification_v1(GenericAPIView):
    """
    Badge Verification Status
    """

    permission_classes = (ReadOnly,)
    authentication_classes = []
    renderer_classes = (JSONRenderer, TemplateHTMLRenderer)
    serializer_class = Resource_Badge_Verification_Serializer

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="status",
                description="Badge status",
                type=str,
                required=False,
                location=OpenApiParameter.PATH,
                enum=BadgeWorkflowStatus,
                default='tasks-completed'
            )
        ]
    )
    def get(self, request, format=None, **kwargs):
        mode = request.query_params.get("mode")
        roadmap_ids = set(
            i.roadmap_id for i in Roadmap.objects.filter(status="Production")
        )

        resource_badge_status = Resource_Badge_Workflow.objects.filter(
            roadmap_id__in=roadmap_ids
        ).order_by("-status_updated_at")
        workflow_status = {}  # The latest resource badge status in selected roadmaps
        for item in resource_badge_status:
            key = f"{item.info_resourceid}:{item.roadmap_id}:{item.badge_id}"
            if key not in workflow_status:
                workflow_status[key] = {
                    'status_updated_by': item.status_updated_by,
                    'status_updated_at': item.status_updated_at,
                    'status': item.status.replace('-', '_'),
                    'comment': item.comment }

        status_facet = {}
        unverified_badges = []  # All the ones that aren't in available/verified status
        resource_badges = Resource_Badge.objects.filter(
            roadmap_id__in=roadmap_ids
        ).order_by("info_resourceid", "badge__name")
        for badge in resource_badges:
            key = f"{badge.info_resourceid}:{badge.roadmap_id}:{badge.badge_id}"
            status = workflow_status.get(
                key, {"status": "unknown"}
            )  # Badge has no workflow entry
            facet_key = status.get("status").replace("-", "_")
            status_facet[facet_key] = (
                status_facet[facet_key] + 1 if facet_key in status_facet else 1
            )
            if status.get("status") == "verified":
                continue  # We're not returning or displaying this normal status
            data = self.serializer_class(badge).data
            data["workflow_status"] = status
            unverified_badges.append(data)

        if not mode:
            for x in (
                "tasks-completed",
                "verification-failed",
                "unknown",
                "planned",
                "deprecated",
            ):
                facet_key = x.replace("-", "_")
                if status_facet.get(facet_key, 0) > 0:
                    mode = x
                    break
            mode = mode or "tasks-completed"

        results = {
            "mode": mode,
            "status_facet": status_facet,
            "resourcebadges": unverified_badges,
        }

        if request.accepted_renderer.format == "html":
            return MyAPIResponse(
                {"results": results},
                template_name="integration_badges/badge_verification_status.html",
            )
        else:
            return MyAPIResponse({"results": results})


class Resources_Eligible_List_v1(GenericAPIView):
    """
    Integration eligible CiDeR resources, which could be, are, or were integrated, but haven't been retired

    Based only on CiDeR since they may not have enrolled in a roadmap yet
    """

    permission_classes = (ReadOnly,)
    authentication_classes = []
    renderer_classes = (JSONRenderer,)
    serializer_class = CiderInfrastructure_Summary_Serializer

    @extend_schema(
        responses=CiderInfrastructure_Summary_Serializer,
        parameters=[
            OpenApiParameter(
                name='organization_id',
                description='Organization ID',
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name='info_resourceid',
                description='Info ResourceID',
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
            )
        ]
    )
    def get(self, request, format=None, **kwargs):
        organization_id = self.request.query_params.get('organization_id')
        info_resourceid = self.request.query_params.get('info_resourceid')

        resources = CiderInfrastructure.objects.filter(badging_filter)

        if organization_id is not None:
            resources = resources.filter(other_attributes__organizations__0__organization_id=int(organization_id))

        if info_resourceid is not None:
            resources = resources.filter(info_resourceid=info_resourceid)

        serializer = self.serializer_class(resources, context={'request': request}, many=True)
        return MyAPIResponse({'results': serializer.data})

class Organizations_Eligible_List_v1(GenericAPIView):
    '''
    List of distinct organizations that have Integration eligible CiDeR
    resources, which could be, are, or were integrated, but haven't been
    retired

    Based only on CiDeR since they may not have enrolled in a roadmap yet
    '''
    permission_classes = (ReadOnly,)
    authentication_classes = []
    renderer_classes = (JSONRenderer,)
    serializer_class = CiderOrganizations_Serializer

    def get(self, request, format=None, **kwargs):

        resources = CiderInfrastructure.objects.filter(badging_filter)
        org_ids = resources.values_list('other_attributes__organizations__0__organization_id', flat=True).distinct()
        orgs = CiderOrganizations.objects.filter(organization_id__in=[ int(org_id) for org_id in org_ids])

        serializer = self.serializer_class(orgs, context={'request': request}, many=True)
        return MyAPIResponse({'results': serializer.data})


class Resource_Full_v1(GenericAPIView):
    """
    Resource full details, including roadmaps, badges, and badge status
    """

    if DISABLE_PERMISSIONS_FOR_DEBUGGING:
        permission_classes = (AllowAny,)
    else:
        # permission_classes = [IsCoordinator | ReadOnly]
        permission_classes = (ReadOnly,)
        authentication_classes = []

    renderer_classes = (JSONRenderer,)
    serializer_class = Resource_Full_Serializer

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name='organization_id',
                description='Organization ID',
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name='info_resourceid',
                description='Info ResourceID',
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name="resource_integration_status",
                description="Resource Integration Status (s)",
                type=str,
                required=False,
                many=True,
                enum=ResourceIntegrationStatus,
                location=OpenApiParameter.QUERY,
            ),
        ]
    )
    def get(self, request, format=None, **kwargs):
        organization_id = self.request.query_params.get('organization_id')
        info_resourceid = self.request.query_params.get('info_resourceid')
        resource_integration_statuses = self.request.query_params.getlist('resource_integration_status')

        resources = CiderInfrastructure.objects.filter(badging_filter)

        if organization_id is not None:
            organization_id = int(organization_id)
            resources = resources.filter(other_attributes__organizations__0__organization_id=organization_id)

        if info_resourceid is not None:
            resources = resources.filter(info_resourceid=info_resourceid)

        badge_status_summary_grouped_by_resource = get_badge_status_summary_grouped_by_resource(organization_ids=organization_id, info_resourceids=info_resourceid)

        for resource in resources:
            info_resourceid = resource.info_resourceid
            badge_status_summary = None
            if info_resourceid in badge_status_summary_grouped_by_resource:
                badge_status_summary = badge_status_summary_grouped_by_resource[info_resourceid]

            setattr(resource, "badge_status_summary", badge_status_summary)
            setattr(resource, "resource_integration_status", get_resource_integration_status(resource, badge_status_summary))

        if resource_integration_statuses is not None and len(resource_integration_statuses) > 0:
            resources = [resource for resource in resources if resource.resource_integration_status in resource_integration_statuses]

        serializer = self.serializer_class(resources, context={'request': request}, many=True)
        return MyAPIResponse({'results': serializer.data})


class Resource_Contacts_v1(GenericAPIView):
    '''
    ACCESS Active Resource Contacts
    '''
    permission_classes = (IsAccessStaff,)
    #    permission_classes = (IsAuthenticatedOrReadOnly,)
    # permission_classes = (IsAuthenticated,)
    # authentication classes override the defaults, so we need to list them all
    # authentication_classes = (BasicAuthentication, CITokenAuthentication, SessionAuthentication,)
    # renderer_classes = (TemplateHTMLRenderer, JSONRenderer)
    renderer_classes = (JSONRenderer,)
    serializer_class = CiderInfrastructure_ACCESSContacts_Serializer

    @extend_schema(
        responses=CiderInfrastructure_Summary_Serializer,
        parameters=[
            OpenApiParameter(
                name='organization_id',
                description='Organization ID (s)',
                type=int,
                required=False,
                many=True,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name='info_resourceid',
                description='Info ResourceID (s)',
                type=str,
                required=False,
                many=True,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name='contact_email',
                description='Contact Email Address',
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name='contact_type',
                description='CiDeR Contact Type (s)',
                type=str,
                required=False,
                many=True,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name="resource_integration_status",
                description="Resource Integration Status (s)",
                type=str,
                required=False,
                many=True,
                enum=ResourceIntegrationStatus,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name='roadmap_id',
                description='Roadmap ID (s)',
                type=int,
                required=False,
                many=True,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name='badge_id',
                description='Badge ID (s)',
                type=int,
                required=False,
                many=True,
                location=OpenApiParameter.QUERY,
            )
        ]
    )
    def get(self, request, format=None, **kwargs):
        organization_ids = self.request.query_params.getlist('organization_id')
        info_resourceids = self.request.query_params.getlist('info_resourceid')
        badge_ids = self.request.query_params.getlist('badge_id')
        roadmap_ids = self.request.query_params.getlist('roadmap_id')
        param_contact_email = self.request.query_params.get('contact_email')
        param_contact_types = self.request.query_params.getlist('contact_type')
        resource_integration_statuses = self.request.query_params.getlist('resource_integration_status')

        resources = (CiderInfrastructure.objects.filter(badging_filter)
                     .order_by("other_attributes__organizations__0__organization_name"))

        if len(info_resourceids) > 0:
            resources = resources.filter(info_resourceid__in=info_resourceids)

        if len(organization_ids) > 0:
            organization_ids = [int(i) for i in organization_ids]
            resources = resources.filter(other_attributes__organizations__0__organization_id__in=organization_ids)

        if len(roadmap_ids) > 0:
            roadmap_ids = [int(i) for i in roadmap_ids]
            resources = resources.filter(Exists(Resource_Roadmap.objects.filter(
                info_resourceid=OuterRef("info_resourceid"),
                roadmap_id__in=roadmap_ids,
            )))

        if len(badge_ids) > 0:
            badge_ids = [int(i) for i in badge_ids]
            resources = resources.filter(Exists(Resource_Badge.objects.filter(
                info_resourceid=OuterRef("info_resourceid"),
                badge_id__in=badge_ids,
            )))

        badge_status_summary_grouped_by_resource = get_badge_status_summary_grouped_by_resource(organization_ids, info_resourceids)

        res = []
        for resource in resources:
            organization = None
            if len(resource.other_attributes["organizations"]) > 0:
                organization = resource.other_attributes["organizations"][0]

            if len(resource_integration_statuses) > 0:
                badge_status_summary = None
                if resource.info_resourceid in badge_status_summary_grouped_by_resource:
                    badge_status_summary = badge_status_summary_grouped_by_resource[resource.info_resourceid]

                resource_integration_status = get_resource_integration_status(resource, badge_status_summary)
                if resource_integration_status not in resource_integration_statuses:
                    continue

            if not resource.protected_attributes or 'contacts' not in resource.protected_attributes:
                continue

            for contact in resource.protected_attributes['contacts']:
                if param_contact_email is not None and param_contact_email != contact['email']:
                    continue

                if len(param_contact_types) > 0 and len(set(param_contact_types) & set(contact['contact_types'])) == 0:
                    continue

                res.append({
                    "contact_name": contact["name"],
                    "contact_email": contact["email"],
                    "contact_types": contact['contact_types'],
                    "organization_id": None if organization is None else organization["organization_id"],
                    "organization_name": None if organization is None else organization["organization_name"],
                    "info_resourceid": resource.info_resourceid,
                    "project_affiliation": resource.project_affiliation
                })

        serializer = self.serializer_class(res, context={'request': request}, many=True)

        return MyAPIResponse({'results': serializer.data})


class Resource_Contact_Types_v1(GenericAPIView):
    '''
    ACCESS Active Resource Contact Types
    '''
    renderer_classes = (JSONRenderer,)


    def get(self, request, format=None, **kwargs):
        resources = CiderInfrastructure.objects.filter(badging_filter)
        res = set([])
        for resource in resources:
            if not resource.protected_attributes or 'contacts' not in resource.protected_attributes:
                continue
            for contact in resource.protected_attributes['contacts']:
                res = res | set(contact['contact_types'])

        return MyAPIResponse({'results': res})

class Resource_Roadmap_Enrollments_v1(GenericAPIView):
    """
    Resource roadmap and roadmap badge enrollments
    """

    if DISABLE_PERMISSIONS_FOR_DEBUGGING:
        permission_classes = (AllowAny,)
    else:
        permission_classes = [
            IsCoordinator | IsConcierge | ReadOnly
        ]

    renderer_classes = (JSONRenderer,)
    serializer_class = Resource_Enrollments_Serializer

    @extend_schema(
        responses=Resource_Enrollments_Response_Serializer,
    )
    def post(self, request, format=None, **kwargs):
        info_resourceid = kwargs.get("info_resourceid")
        if not info_resourceid:
            raise MyAPIException(
                code=status.HTTP_400_BAD_REQUEST, detail="Info_ResourceID is required"
            )
        roadmap_id = kwargs.get("roadmap_id")
        if not roadmap_id:
            raise MyAPIException(
                code=status.HTTP_400_BAD_REQUEST, detail="RoadmapID is required"
            )
        try:
            resource = CiderInfrastructure.objects.get(
                Q(info_resourceid=info_resourceid) & badging_filter
            )
            roadmap = Roadmap.objects.get(pk=roadmap_id)
        except CiderInfrastructure.DoesNotExist:
            raise MyAPIException(
                code=status.HTTP_404_NOT_FOUND,
                detail="Specified Info_ResourceID does not exist or is not eligible",
            )
        except Roadmap.DoesNotExist:
            raise MyAPIException(
                code=status.HTTP_404_NOT_FOUND, detail="Specified RoadmapID not found"
            )

        message = ""
        enroll_badges = []
        unenroll_badges = []

        # Enroll Resource in Roadmap if not already enrolled
        try:
            resource_roadmap = Resource_Roadmap.objects.get(
                info_resourceid=info_resourceid, roadmap=roadmap
            )
        except Resource_Roadmap.DoesNotExist:
            resource_roadmap = None
        except Exception as exc:
            raise MyAPIException(
                code=status.HTTP_400_BAD_REQUEST,
                detail="{}: {}".format(type(exc).__name__, exc),
            )
        if not resource_roadmap:
            try:
                resource_roadmap = Resource_Roadmap(
                    info_resourceid=info_resourceid, roadmap=roadmap
                ).save()
                message += f"Enrolled roadmap={roadmap.name}"
            except Exception as exc:
                raise MyAPIException(
                    code=status.HTTP_400_BAD_REQUEST,
                    detail="{}: {}".format(type(exc).__name__, exc),
                )

        # Check that badge_ids were specified
        raw_badge_ids = request.data.get("badge_ids")
        if not raw_badge_ids or type(raw_badge_ids) is not list:
            raise MyAPIException(
                code=status.HTTP_404_NOT_FOUND, detail="Missing BadgeIDs or not a list"
            )
        new_badge_ids = list(str(id) for id in raw_badge_ids)

        # Verify that each badge is available in the roadmap
        for id in new_badge_ids:
            try:
                new_roadmap_badge = Roadmap_Badge.objects.get(
                    roadmap_id=roadmap_id, badge_id=id
                )
            except Roadmap_Badge.DoesNotExist:
                raise MyAPIException(
                    code=status.HTTP_404_NOT_FOUND,
                    detail=f"Badge.ID ({id}) is not availabe in roadmap ({roadmap_id})",
                )

        # Retrieve current badges
        try:
            cur_badges = Resource_Badge.objects.filter(
                info_resourceid=info_resourceid, roadmap_id=roadmap_id
            )
            cur_badge_ids = [
                str(id) for id in cur_badges.values_list("badge_id", flat=True)
            ]
        except Exception as exc:
            raise MyAPIException(
                code=status.HTTP_400_BAD_REQUEST,
                detail="{}: {}".format(type(exc).__name__, exc),
            )

        # Check and enroll in badges
        for id in new_badge_ids:
            if id not in cur_badge_ids:
                try:
                    Resource_Badge(
                        info_resourceid=info_resourceid,
                        roadmap_id=roadmap_id,
                        badge_id=id,
                    ).save(username=get_current_username(request.user))
                except Exception as exc:
                    raise MyAPIException(
                        code=status.HTTP_400_BAD_REQUEST,
                        detail="{}: {}".format(type(exc).__name__, exc),
                    )
                enroll_badges.append(id)

        # Check and unenroll in badges
        for cur in cur_badges:
            if str(cur.badge_id) not in new_badge_ids:
                try:
                    cur.delete()
                except Exception as exc:
                    raise MyAPIException(
                        code=status.HTTP_400_BAD_REQUEST,
                        detail="{}: {}".format(type(exc).__name__, exc),
                    )
                unenroll_badges.append(str(cur.badge_id))

        if enroll_badges:
            message += "; " if message else ""
            message += f'Enrolled badges=({",".join(enroll_badges)})'
        if unenroll_badges:
            message += "; " if message else ""
            message += f'Unenrolled badges=({",".join(unenroll_badges)})'
        return MyAPIResponse({"message": message})


class Resource_Badge_Status_v1(GenericAPIView):
    """
    Record Badge Status
    """

    if DISABLE_PERMISSIONS_FOR_DEBUGGING:
        permission_classes = (AllowAny,)
    else:
        permission_classes = [
            IsCoordinator | IsImplementer | IsConcierge | ReadOnly
        ]

    renderer_classes = (JSONRenderer,)
    serializer_class = Resource_Workflow_Post_Serializer

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="badge_workflow_status",
                description="Workflow status",
                type=str,
                required=True,
                location=OpenApiParameter.PATH,
                enum=BadgeWorkflowStatus,
                default=BadgeWorkflowStatus.PLANNED,
            )
        ],
        request=Resource_Workflow_Post_Serializer,
    )
    def post(self, request, badge_workflow_status, *args, **kwargs):
        info_resourceid = kwargs.get("info_resourceid")
        roadmap_id = kwargs.get("roadmap_id")
        badge_id = kwargs.get("badge_id")
        if (
            not info_resourceid
            or not roadmap_id
            or not badge_id
            or not badge_workflow_status
        ):
            raise MyAPIException(
                code=status.HTTP_400_BAD_REQUEST,
                detail="Info_ResourceID, Roadmap ID, Badge ID and status are required",
            )

        try:
            resource = CiderInfrastructure.objects.get(info_resourceid=info_resourceid)
            roadmap = Roadmap.objects.get(pk=roadmap_id)
            badge = Badge.objects.get(pk=badge_id)
            resource_badge = Resource_Badge.objects.get(
                info_resourceid=info_resourceid, roadmap=roadmap, badge=badge
            )
        except CiderInfrastructure.DoesNotExist:
            raise MyAPIException(
                code=status.HTTP_404_NOT_FOUND, detail="Specified resource not found"
            )
        except Roadmap.DoesNotExist:
            raise MyAPIException(
                code=status.HTTP_404_NOT_FOUND, detail="Specified roadmap not found"
            )
        except Badge.DoesNotExist:
            raise MyAPIException(
                code=status.HTTP_404_NOT_FOUND, detail="Specified badge not found"
            )
        except Resource_Badge.DoesNotExist:
            resource_badge = Resource_Badge(
                info_resourceid=info_resourceid, roadmap=roadmap, badge=badge
            )
            resource_badge.save(username=get_current_username(request.user))

        updated_by = request.data.get("status_updated_by")
        if not updated_by:
            updated_by = get_current_username(request.user)

        if badge_workflow_status is None:
            badge_workflow_status = resource_badge.status

        # Check what status is being set against permissions
        info_group_id = get_group_id(info_resourceid)
        can_post_status = False
        effective_role = ""

        if request.user.has_perm("cider.concierge"):
            can_post_status = True
        elif request.user.has_perm("cider.coordinator_" + info_group_id):
            effective_role = "cider.coordinator_" + info_group_id
            if badge_workflow_status in [
                BadgeWorkflowStatus.TASKS_COMPLETED,
                BadgeWorkflowStatus.PLANNED,
            ]:
                can_post_status = True
        elif request.user.has_perm("cider.implementer_" + info_group_id):
            effective_role = "cider.implementer_" + info_group_id
            if badge_workflow_status in [BadgeWorkflowStatus.TASKS_COMPLETED]:
                can_post_status = True
        else:
            can_post_status = False

        if can_post_status:
            workflow = Resource_Badge_Workflow(
                info_resourceid=info_resourceid,
                roadmap=roadmap,
                badge=badge,
                status=badge_workflow_status,
                status_updated_by=updated_by,
                comment=request.data.get("comment"),
            )
            workflow.save()

            return MyAPIResponse(
                {
                    "message": "Badge marked as %s" % badge_workflow_status,
                    "status_updated_at": workflow.status_updated_at,
                }
            )
        else:
            return MyAPIResponse(
                {
                    "message": "Role %s not allowed to set status %s"
                    % (effective_role, badge_workflow_status)
                },
                code=status.HTTP_403_FORBIDDEN,
            )


class Resource_Badge_Task_Status_v1(GenericAPIView):
    """
    Record Badge Task Status
    """

    if DISABLE_PERMISSIONS_FOR_DEBUGGING:
        permission_classes = (AllowAny,)
    else:
        permission_classes = [
            IsCoordinator | IsImplementer | IsConcierge | ReadOnly
        ]

    renderer_classes = (JSONRenderer,)
    serializer_class = Resource_Workflow_Post_Serializer

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="badge_task_workflow_status",
                description="Filter by status",
                type=str,
                required=True,
                location=OpenApiParameter.PATH,
                enum=BadgeTaskWorkflowStatus,
                default=BadgeTaskWorkflowStatus.COMPLETED,
            )
        ],
        request=Resource_Workflow_Post_Serializer,
    )
    def post(self, request, badge_task_workflow_status, *args, **kwargs):
        info_resourceid = kwargs.get("info_resourceid")
        roadmap_id = kwargs.get("roadmap_id")
        badge_id = kwargs.get("badge_id")
        task_id = kwargs.get("task_id")
        if (
            not info_resourceid
            or not roadmap_id
            or not badge_id
            or not task_id
            or not badge_task_workflow_status
        ):
            raise MyAPIException(
                code=status.HTTP_400_BAD_REQUEST,
                detail="Info_ResourceID, Roadmap ID, Badge ID, Task ID and status are required",
            )

        try:
            resource = CiderInfrastructure.objects.get(info_resourceid=info_resourceid)
            roadmap = Roadmap.objects.get(pk=roadmap_id)
            badge = Badge.objects.get(pk=badge_id)
            task = Task.objects.get(pk=task_id)
            resource_badge = Resource_Badge.objects.get(
                info_resourceid=info_resourceid, roadmap=roadmap, badge=badge
            )
            badge_task = Badge_Task.objects.get(badge=badge, task=task)
        except CiderInfrastructure.DoesNotExist:
            raise MyAPIException(
                code=status.HTTP_404_NOT_FOUND, detail="Specified resource not found"
            )
        except Roadmap.DoesNotExist:
            raise MyAPIException(
                code=status.HTTP_404_NOT_FOUND, detail="Specified roadmap not found"
            )
        except Badge.DoesNotExist:
            raise MyAPIException(
                code=status.HTTP_404_NOT_FOUND, detail="Specified badge not found"
            )
        except Task.DoesNotExist:
            raise MyAPIException(
                code=status.HTTP_404_NOT_FOUND, detail="Specified task not found"
            )
        except Resource_Badge.DoesNotExist:
            raise MyAPIException(
                code=status.HTTP_404_NOT_FOUND,
                detail="Specified resource-badge relationship not found",
            )
        except Badge_task.DoesNotExist:
            raise MyAPIException(
                code=status.HTTP_404_NOT_FOUND,
                detail="Specified badge-task relationship not found",
            )

        updated_by = request.data.get("status_updated_by")
        if not updated_by:
            updated_by = get_current_username(request.user)

        # Check what status is being set against permissions
        info_group_id = get_group_id(info_resourceid)
        can_post_status = False
        effective_role = ""

        if request.user.has_perm("cider.concierge"):
            can_post_status = True
        elif request.user.has_perm("cider.coordinator_" + info_group_id):
            effective_role = "cider.coordinator_" + info_group_id
            if badge_task_workflow_status in [
                BadgeTaskWorkflowStatus.COMPLETED,
                BadgeTaskWorkflowStatus.NOT_COMPLETED,
                BadgeTaskWorkflowStatus.NOT_APPLICABLE,
            ]:
                can_post_status = True
        elif request.user.has_perm("cider.implementer_" + info_group_id):
            effective_role = "cider.implementer_" + info_group_id
            if badge_task_workflow_status in [
                BadgeTaskWorkflowStatus.COMPLETED,
                BadgeTaskWorkflowStatus.NOT_COMPLETED,
                BadgeTaskWorkflowStatus.NOT_APPLICABLE,
            ]:
                can_post_status = True
        else:
            can_post_status = False

        if can_post_status:
            workflow = Resource_Badge_Task_Workflow(
                info_resourceid=info_resourceid,
                roadmap=roadmap,
                badge=badge,
                task=task,
                status=badge_task_workflow_status,
                status_updated_by=updated_by,
                comment=request.data.get("comment"),
            )
            workflow.save()

            return MyAPIResponse(
                {
                    "message": "Badge task marked as %s" % badge_task_workflow_status,
                    "status_updated_at": workflow.status_updated_at,
                }
            )
        else:
            return MyAPIResponse(
                {
                    "message": "Role %s not allowed to set task status %s"
                    % (effective_role, badge_task_workflow_status)
                },
                code=status.HTTP_403_FORBIDDEN,
            )


class Resource_Roadmap_Badge_Log_v1(GenericAPIView):
    """
    Retrieve all or one resource badge(s) and their status
    """

    if DISABLE_PERMISSIONS_FOR_DEBUGGING:
        permission_classes = (AllowAny,)
    else:
        # permission_classes = [IsCoordinator | ReadOnly]
        permission_classes = (ReadOnly,)
        authentication_classes = []

    renderer_classes = (JSONRenderer,)
    serializer_class = Resource_Roadmap_Serializer

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="info_resourceid",
                description="Info ResourceID",
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name="roadmap_id",
                description="Roadmap ID",
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name="badge_id",
                description="Badge ID",
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
        ]
    )
    def get(self, request, format=None, **kwargs):
        info_resourceid = self.request.query_params.get("info_resourceid")
        roadmap_id = self.request.query_params.get("roadmap_id")
        badge_id = self.request.query_params.get("badge_id")

        try:
            if info_resourceid is not None:
                resource = CiderInfrastructure.objects.get(
                    info_resourceid=info_resourceid
                )

            if roadmap_id is not None:
                roadmap = Roadmap.objects.get(pk=roadmap_id)

            if info_resourceid is not None and roadmap_id is not None:
                resource_roadmap = Resource_Roadmap.objects.get(
                    info_resourceid=info_resourceid, roadmap_id=roadmap_id
                )

            if badge_id is not None:
                badge = Badge.objects.get(pk=badge_id)

            if roadmap_id is not None and badge_id is not None:
                roadmap_badge = Roadmap_Badge.objects.get(
                    roadmap_id=roadmap_id, badge_id=badge_id
                )

        except CiderInfrastructure.DoesNotExist:
            raise MyAPIException(
                code=status.HTTP_404_NOT_FOUND,
                detail="Specified Info_ResourceID not found",
            )
        except Roadmap.DoesNotExist:
            raise MyAPIException(
                code=status.HTTP_404_NOT_FOUND, detail="Specified RoadmapID not found"
            )
        except Resource_Roadmap.DoesNotExist:
            raise MyAPIException(
                code=status.HTTP_404_NOT_FOUND,
                detail="Specified resource-roadmap relationship not found not found",
            )
        except Badge.DoesNotExist:
            raise MyAPIException(
                code=status.HTTP_404_NOT_FOUND, detail="Specified BadgeID not found"
            )
        except Roadmap_Badge.DoesNotExist:
            raise MyAPIException(
                code=status.HTTP_404_NOT_FOUND,
                detail="Specified roadmap-badge relationship not found not found",
            )

        badges_status = []

        resource_roadmaps = Resource_Roadmap.objects.all()
        if info_resourceid is not None:
            resource_roadmaps = resource_roadmaps.filter(
                info_resourceid=info_resourceid
            )
        if roadmap_id is not None:
            resource_roadmaps = resource_roadmaps.filter(roadmap_id=roadmap_id)

        for resource_roadmap in resource_roadmaps:
            roadmap_badges = Roadmap_Badge.objects.all().filter(
                roadmap_id=resource_roadmap.roadmap_id
            )
            if badge_id is not None:
                roadmap_badges = roadmap_badges.filter(badge_id=badge_id)

            for roadmap_badge in roadmap_badges:
                resource_badge_logs = (
                    Resource_Badge_Workflow.objects.all()
                    .filter(
                        info_resourceid=resource_roadmap.info_resourceid,
                        roadmap_id=resource_roadmap.roadmap_id,
                        badge_id=roadmap_badge.badge_id,
                    )
                    .order_by("-status_updated_at")
                )

                for resource_badge_log in resource_badge_logs:
                    badge_status = {
                        "id": resource_badge_log.workflow_id,
                        "info_resourceid": resource_badge_log.info_resourceid,
                        "roadmap_id": resource_badge_log.roadmap_id,
                        "badge_id": resource_badge_log.badge_id,
                        "status": resource_badge_log.status,
                        "status_updated_by": resource_badge_log.status_updated_by,
                        "status_updated_at": resource_badge_log.status_updated_at,
                        "comment": resource_badge_log.comment,
                    }
                    badges_status.append(badge_status)
        return MyAPIResponse({"results": badges_status})


class Resource_Roadmap_Badges_Status_Summary_v1(GenericAPIView):
    """
    Retrieve all or one resource badge(s) and their status
    """

    if DISABLE_PERMISSIONS_FOR_DEBUGGING:
        permission_classes = (AllowAny,)
    else:
        # permission_classes = [IsCoordinator | ReadOnly]
        permission_classes = (ReadOnly,)
        authentication_classes = []

    renderer_classes = (JSONRenderer,)
    serializer_class = Resource_Roadmap_Serializer

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name='organization_id',
                description='Organization ID',
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name='info_resourceid',
                description='Info ResourceID',
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name="roadmap_id",
                description="Roadmap ID",
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name="badge_id",
                description="Badge ID",
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
        ]
    )
    def get(self, request, format=None, **kwargs):
        organization_id = self.request.query_params.get('organization_id')
        info_resourceid = self.request.query_params.get('info_resourceid')
        roadmap_id = self.request.query_params.get('roadmap_id')
        badge_id = self.request.query_params.get('badge_id')

        if organization_id is not None:
            organization_id = int(organization_id)

        count_by_status_list = get_badge_status_subquery(
            organization_ids=organization_id, info_resourceids=info_resourceid, roadmap_ids=roadmap_id,
            badge_ids=badge_id, group_by=[])
        result = init_badge_status_summary_object(categories=[])

        for count_by_status in  count_by_status_list:
            append_to_badge_status_summary_object(result, count_by_status)

        return MyAPIResponse({"results": result})


def get_roadmap_badge_category(required):
    if required:
        return RoadmapBadgeCategory.REQUIRED
    else:
        return RoadmapBadgeCategory.OPTIONAL


def init_badge_status_summary_object(categories=RoadmapBadgeCategory.values):
    badge_status_summary_obj = {"total": 0}
    for subcategory in categories:
        badge_status_summary_obj[subcategory] = {"total": 0}
    for (status_key, status_label) in BadgeWorkflowStatus.choices:
        badge_status_summary_obj[status_key] = 0
        for subcategory in categories:
            badge_status_summary_obj[subcategory][status_key] = 0

    return badge_status_summary_obj


def get_badge_status_summary_grouped_by_resource(organization_ids=None, info_resourceids=None, roadmap_ids=None, badge_ids=None):
    count_by_status_list = get_badge_status_subquery(
        organization_ids, info_resourceids, roadmap_ids, badge_ids, group_by=["info_resourceid", "required"])
    result = {}

    for count_by_status in count_by_status_list:
        info_resourceid = count_by_status["info_resourceid"]

        if info_resourceid not in result:
            result[info_resourceid] = init_badge_status_summary_object()

        append_to_badge_status_summary_object(result[info_resourceid], count_by_status)

    return result


def get_resource_integration_status(resource, badge_status_summary):
    try:
        if badge_status_summary is None:
            return ResourceIntegrationStatus.NEW
        elif resource.latest_status in [ResourceStatus.ANNOUNCED, ResourceStatus.PRE_PRODUCTION]:
            return ResourceIntegrationStatus.IN_PROGRESS
        elif resource.latest_status == ResourceStatus.PRODUCTION:
            if (sum([badge_status_summary["required"][BadgeWorkflowStatus.VERIFIED],
                    badge_status_summary["required"][BadgeWorkflowStatus.EXEMPTED]])
                    == badge_status_summary["required"]["total"]):
                return ResourceIntegrationStatus.PRODUCTION
            else:
                return ResourceIntegrationStatus.IN_PROGRESS
        elif resource.latest_status == ResourceStatus.POST_PRODUCTION:
            return ResourceIntegrationStatus.POST_PRODUCTION
        return None
    except Exception as e:
        return None


def append_to_badge_status_summary_object(badge_status_summary_obj, badge_status_subquery_result_item):
    badge_status_summary_obj[badge_status_subquery_result_item["status"]] += badge_status_subquery_result_item["count"]
    badge_status_summary_obj["total"] += badge_status_subquery_result_item["count"]

    # Only if the "required" is available in the query results set
    # and is defined in the returned summary object as well
    if "required" in badge_status_subquery_result_item:
        roadmap_badge_category = get_roadmap_badge_category(badge_status_subquery_result_item["required"])
        if roadmap_badge_category in badge_status_summary_obj:
            badge_status_summary_obj[roadmap_badge_category][badge_status_subquery_result_item["status"]] += badge_status_subquery_result_item["count"]
            badge_status_summary_obj[roadmap_badge_category]["total"] += badge_status_subquery_result_item["count"]


def convert_variable_to_not_null_list(variable):
    if variable is not None and type(variable) is not list:
        return [variable]
    return []


def get_badge_status_subquery(organization_ids, info_resourceids, roadmap_ids, badge_ids, group_by=["info_resourceid", "required"]):
    resource_subquery = CiderInfrastructure.objects.filter(badging_filter)
    resource_badge_workflow_subquery = Resource_Badge_Workflow.objects

    organization_ids = convert_variable_to_not_null_list(organization_ids)
    if len(organization_ids) > 0:
        resource_subquery = resource_subquery.filter(
            other_attributes__organizations__0__organization_id__in=organization_ids)

    info_resourceids = convert_variable_to_not_null_list(info_resourceids)
    if len(info_resourceids) > 0:
        resource_badge_workflow_subquery = resource_badge_workflow_subquery.filter(info_resourceid__in=info_resourceids)

    roadmap_ids = convert_variable_to_not_null_list(roadmap_ids)
    if len(roadmap_ids) > 0:
        resource_badge_workflow_subquery = resource_badge_workflow_subquery.filter(
            roadmap_id__in=roadmap_ids
        )

    badge_ids = convert_variable_to_not_null_list(badge_ids)
    if len(badge_ids) > 0:
        resource_badge_workflow_subquery = resource_badge_workflow_subquery.filter(
            badge_id__in=badge_ids
        )

    resource_subquery = resource_subquery.filter(
        info_resourceid=OuterRef('info_resourceid')
    )

    roadmap_badge_subquery = Roadmap_Badge.objects.filter(
        roadmap_id=OuterRef("roadmap_id"), badge_id=OuterRef("badge_id")
    )

    resource_badge_subquery = Resource_Badge.objects.filter(
        info_resourceid=OuterRef("info_resourceid"),
        roadmap_id=OuterRef("roadmap_id"),
        badge_id=OuterRef("badge_id"),
    )

    filtered_resource_badge_workflow_subquery = resource_badge_workflow_subquery.filter(

        # Making sure the resource if a part of the organization
        Exists(resource_subquery),

        # Making sure the badge is a part of the roadmap
        Exists(roadmap_badge_subquery),

        # Making sure the resource is enrolled to the roadmap badge
        Exists(resource_badge_subquery),

        # Filtering the workflow entries with the latest time stamp
        status_updated_at=Subquery(
            Resource_Badge_Workflow.objects.filter(
                info_resourceid=OuterRef("info_resourceid"),
                roadmap_id=OuterRef("roadmap_id"),
                badge_id=OuterRef("badge_id"),
            )
            .values("info_resourceid", "roadmap_id", "badge_id")
            .annotate(max_status_updated_at=Max("status_updated_at"))
            .values("max_status_updated_at")
        ),
    ).annotate(
        required=Subquery(
            roadmap_badge_subquery.values("required")
        )
    )

    count_by_status_list = (
        filtered_resource_badge_workflow_subquery
        .values("status", *group_by)
        .annotate(count=Count("workflow_id"))
    ).values("status", "count", *group_by)

    return count_by_status_list


class Resource_Roadmap_Badges_Status_v1(GenericAPIView):
    """
    Retrieve all or one resource badge(s) and their status
    """

    if DISABLE_PERMISSIONS_FOR_DEBUGGING:
        permission_classes = (AllowAny,)
    else:
        # permission_classes = [IsCoordinator | ReadOnly]
        permission_classes = (ReadOnly,)
        authentication_classes = []

    renderer_classes = (JSONRenderer,)
    serializer_class = Resource_Roadmap_Serializer

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="organization_id",
                description="Organization ID",
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name="info_resourceid",
                description="Info ResourceID",
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name="roadmap_id",
                description="Roadmap ID",
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name="badge_id",
                description="Badge ID",
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name="badge_workflow_status",
                description="Badge Workflow Status",
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
                enum=BadgeWorkflowStatus,
            ),
            OpenApiParameter(
                name="order_by",
                description="Order By",
                type=str,
                required=False,
                many=False,
                enum=["info_resourceid", "badge__name", "roadmap__name", "status", "status_updated_at",
                      "-info_resourceid", "-badge__name", "-roadmap__name", "-status", "-status_updated_at"],
                location=OpenApiParameter.QUERY,
            ),
        ]
    )
    def get(self, request, format=None, **kwargs):
        organization_id = self.request.query_params.get("organization_id")
        info_resourceid = self.request.query_params.get("info_resourceid")
        roadmap_id = self.request.query_params.get("roadmap_id")
        badge_id = self.request.query_params.get("badge_id")
        badge_workflow_status = self.request.query_params.getlist("badge_workflow_status")
        order_by = self.request.query_params.getlist('order_by')

        resource_subquery  = CiderInfrastructure.objects.filter(badging_filter)
        resource_badge_workflow_subquery = Resource_Badge_Workflow.objects

        if organization_id is not None:
            resource_subquery = resource_subquery.filter(other_attributes__organizations__0__organization_id=int(organization_id))

        if info_resourceid is not None:
            resource_badge_workflow_subquery = resource_badge_workflow_subquery.filter(
                info_resourceid=info_resourceid
            )

        if roadmap_id is not None:
            resource_badge_workflow_subquery = resource_badge_workflow_subquery.filter(
                roadmap_id=roadmap_id
            )

        if badge_id is not None:
            resource_badge_workflow_subquery = resource_badge_workflow_subquery.filter(
                badge_id=badge_id
            )

        if len(badge_workflow_status) > 0:
            resource_badge_workflow_subquery = resource_badge_workflow_subquery.filter(
                status__in=badge_workflow_status
            )

        resource_subquery = resource_subquery.filter(
            info_resourceid=OuterRef('info_resourceid')
        )

        roadmap_badge_subquery = Roadmap_Badge.objects.filter(
            roadmap_id=OuterRef("roadmap_id"),
            badge_id=OuterRef("badge_id"),
        )

        resource_badge_subquery = Resource_Badge.objects.filter(
            info_resourceid=OuterRef("info_resourceid"),
            roadmap_id=OuterRef("roadmap_id"),
            badge_id=OuterRef("badge_id"),
        )

        result = (
            resource_badge_workflow_subquery.filter(

                # Making sure the resource if a part of the organization
                Exists(resource_subquery),

                # Making sure the badge is a part of the roadmap
                Exists(roadmap_badge_subquery),

                # Making sure the resource is enrolled to the roadmap badge
                Exists(resource_badge_subquery),

                # Filtering the workflow entries with the latest time stamp
                status_updated_at=Subquery(
                    Resource_Badge_Workflow.objects.filter(
                        info_resourceid=OuterRef("info_resourceid"),
                        roadmap_id=OuterRef("roadmap_id"),
                        badge_id=OuterRef("badge_id"),
                    )
                    .values("info_resourceid", "roadmap_id", "badge_id")
                    .annotate(max_status_updated_at=Max("status_updated_at"))
                    .values("max_status_updated_at")
                ),
            )
            # Including the badge access url and label from the resource badge table
            .annotate(
                badge_access_url=Subquery(
                    resource_badge_subquery.values("badge_access_url")
                )
            )
            .annotate(
                badge_access_url_label=Subquery(
                    resource_badge_subquery.values("badge_access_url_label")
                )
            )
            .annotate(
                required=Subquery(
                    roadmap_badge_subquery.values("required")
                )
            )
            .order_by("info_resourceid", "badge__name", "roadmap__name", "-status_updated_at")
        )

        if len(order_by) > 0:
            result = result.order_by(*order_by)

        return MyAPIResponse({"results": result.values()})


class Resource_Roadmap_Badge_Tasks_Status_v1(GenericAPIView):
    """
    Retrieve details of a specific resource, including roadmaps and their badges.
    It also includes the list of badge statuses of the badges that are at least planned.
    """

    if DISABLE_PERMISSIONS_FOR_DEBUGGING:
        permission_classes = (AllowAny,)
    else:
        # permission_classes = [IsCoordinator | ReadOnly]
        permission_classes = (ReadOnly,)
        authentication_classes = []

    renderer_classes = (JSONRenderer,)
    serializer_class = Resource_Roadmap_Serializer

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="info_resourceid",
                description="Info ResourceID",
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name="roadmap_id",
                description="Roadmap ID",
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name="badge_id",
                description="Badge ID",
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name="task_id",
                description="Task ID",
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
            ),
            OpenApiParameter(
                name="badge_task_workflow_status",
                description="Badge Task Workflow Status",
                type=str,
                required=False,
                location=OpenApiParameter.QUERY,
                enum=BadgeTaskWorkflowStatus,
            ),
        ]
    )
    def get(self, request, format=None, **kwargs):
        info_resourceid = self.request.query_params.get("info_resourceid")
        roadmap_id = self.request.query_params.get("roadmap_id")
        badge_id = self.request.query_params.get("badge_id")
        task_id = self.request.query_params.get("task_id")
        badge_task_workflow_status = self.request.query_params.get(
            "badge_task_workflow_status"
        )

        max_status_updated_at = Resource_Badge_Task_Workflow.objects.filter(
            info_resourceid=OuterRef('info_resourceid'),
            roadmap_id=OuterRef('roadmap_id'),
            badge_id=OuterRef('badge_id'),
            task_id=OuterRef('task_id')
        ).values('info_resourceid', 'roadmap_id', 'badge_id', 'task_id').annotate(
            max_status_updated_at=Max('status_updated_at')
        ).values('max_status_updated_at')

        task_workflow_status_subquery = Resource_Badge_Task_Workflow.objects.filter(
            info_resourceid=OuterRef('info_resourceid'),
            roadmap_id=OuterRef('roadmap_id'),
            badge_id=OuterRef('badge_id'),
            task_id=OuterRef('task_id'),
            status_updated_at=Subquery(max_status_updated_at)
        )

        base_query = Resource_Badge.objects.filter(
            Exists(
                Badge_Task.objects.filter(
                    badge_id=OuterRef('badge_id')
                )
            ),
        ).values(
            'info_resourceid',
            'roadmap_id',
            'badge_id',
            task_id=F('badge__badge_tasks__task_id')
        )

        if info_resourceid is not None:
            base_query = base_query.filter(info_resourceid=info_resourceid)
        if roadmap_id is not None:
            base_query = base_query.filter(roadmap_id=roadmap_id)
        if badge_id is not None:
            base_query = base_query.filter(badge_id=badge_id)
        if task_id is not None:
            base_query = base_query.filter(task_id=task_id)

        result = base_query.annotate(
            status=Subquery(task_workflow_status_subquery.values('status')[:1]),
            status_updated_at=Subquery(task_workflow_status_subquery.values('status_updated_at')[:1]),
            status_updated_by=Subquery(task_workflow_status_subquery.values('status_updated_by')[:1]),
            comment=Subquery(task_workflow_status_subquery.values('comment')[:1]),
            required=F('badge__badge_tasks__required'),
            sequence_no=F('badge__badge_tasks__sequence_no')
        )

        if badge_task_workflow_status is not None:
            result = result.filter(status=badge_task_workflow_status)

        result = result.order_by("info_resourceid", "roadmap_id", "badge_id", "sequence_no")

        return MyAPIResponse({"results": result.values()})


class DatabaseFile_v1(GenericAPIView):
    """
    Retrieve tasks of a specific badge.
    """

    permission_classes = (ReadOnly,)
    authentication_classes = []
    renderer_classes = (JSONRenderer,)
    serializer_class = DatabaseFile_Serializer

    def get(self, request, *args, **kwargs):
        file_id = kwargs.get("file_id")
        if not file_id:
            raise MyAPIException(
                code=status.HTTP_400_BAD_REQUEST, detail="File ID is required"
            )

        try:
            file = DatabaseFile.objects.get(pk=file_id)
        except DatabaseFile.DoesNotExist:
            raise MyAPIException(
                code=status.HTTP_404_NOT_FOUND, detail="File not found"
            )

        response = HttpResponse(file.file_data, content_type=file.content_type)
        response["Content-Disposition"] = 'inline; filename="%s"' % file.file_name

        return response


def get_image_content_file_from_base64(base64_image_string, file_name):

    MAX_UPLOAD_SIZE = 5 * 1024 * 1024  # 5 MB

    # extensions to MIME types
    ALLOWED_MIME_TYPES = {
        'image/jpeg': ['.jpeg', '.jpg'],
        'image/png': ['.png'],
        'image/svg+xml': ['.svg']
    }

    try:
        if ';base64,' in base64_image_string:
            header, base64_data = base64_image_string.split(';base64,')
            mime_type = header.split(':')[-1]
        else:
            base64_data = base64_image_string
            mime_type = 'image/jpeg'

        decoded_file = base64.b64decode(base64_data)
        file_size = len(decoded_file)  # Get the size of the raw bytes

        # Size Check
        if file_size > MAX_UPLOAD_SIZE:
            max_size_mb = MAX_UPLOAD_SIZE / (1024 * 1024)
            raise ValueError(f"Image file size ({file_size} bytes) exceeds {max_size_mb} MB.")

        # Type Check
        if mime_type not in ALLOWED_MIME_TYPES:
            raise ValueError(f"Unsupported MIME type: {mime_type}. Allowed: {', '.join(ALLOWED_MIME_TYPES.keys())}")
        else:
            extension = ALLOWED_MIME_TYPES[mime_type][0]

        # Proceed to create the ContentFile if valid
        file_name = f"{file_name}{extension}"
        content_file = ContentFile(decoded_file, name=file_name)
        setattr(content_file, 'content_type', mime_type)

        return content_file

    except Exception as e:
        raise ValueError(f"Error processing image data: {str(e)}")


class User_Info_v1(GenericAPIView):
    """
    All roles (permissions) held by the requesting user
    """

    if DISABLE_PERMISSIONS_FOR_DEBUGGING:
        permission_classes = (AllowAny,)
    else:
        permission_classes = (IsAuthenticated,)

    renderer_classes = (JSONRenderer,)

    def get(self, request, format=None, **kwargs):
        user = request.user.id

        userpermissions = Permission.objects.filter(user=user)
        grouppermissions = Permission.objects.filter(group__user=user)

        permissionlist = []
        idlist = []

        # allperms = userpermissions|grouppermissions
        # for some reason we were getting a duplicate permission for coordinator of expanse.sdsc.access-ci.org-- permission 335 is arriving in the query set twice
        # The really strange thing is that it appears only once in
        # userpermissions, and not at all in grouppermissions, but twice
        # in userpermissions|grouppermissions
        # oddly this seems to be happening because of the |, but does not happen
        # if we use chain from itertools.

        allperms = list(chain(userpermissions, grouppermissions))
        for perm in allperms:
            permissionlist.append(perm.codename)
            # idlist.append(perm.id)

        # print(f"permissionlist is {permissionlist}")
        # print(idlist)

        # Reformat for presentation
        permsdict = {}
        roles = []
        for rawperm in permissionlist:
            # We need to split the permission string by "_"
            # If the permission is non-resource specific, there will not be a "_"
            # so there will not be anything at parsedperm[2]
            parsedperm = rawperm.partition("_")
            if parsedperm[2]:
                # This is a resource specific permission
                if not parsedperm[0] in permsdict:
                    groupid_dict = {"info_groupids": [parsedperm[2]], "permissions": [rawperm]}
                    permsdict[parsedperm[0]] = groupid_dict
                else:
                    permsdict[parsedperm[0]]["info_groupids"].append(parsedperm[2])
                    permsdict[parsedperm[0]]["permissions"].append(rawperm)
            else:
                # This is a non-resource specific permission
                permsdict[parsedperm[0]] = rawperm
        # convert permsdict into a list of permissions dicts by role
        for role in permsdict.keys():
            if isinstance(permsdict[role], dict):
                if "info_groupids" in permsdict[role]:
                    # results.append({"permission": role,  "info_groupids": permsdict[role]["info_groupids"]})
                    # Also create a info_resourceids list
                    resource_ids_list = []
                    for info_groupid in permsdict[role]["info_groupids"]:
                        try:
                            cidergroup = CiderGroups.objects.filter(info_groupid=info_groupid).first()
                        except Exception as e:
                            print(f"No CiderGroup object found for group {info_groupid}")
                        if cidergroup is None:
                            print(f"info_groupid {info_groupid} has no cidergroup object")
                        if cidergroup is not None and isinstance(cidergroup.info_resourceids, list):
                            resource_ids_list.extend(cidergroup.info_resourceids)
                        # print(f"{resource_ids_list}")
                    roles.append({"role": role, "info_groupids": permsdict[role]["info_groupids"],
                                    "info_resourceids": resource_ids_list,
                                    "permissions": permsdict[role]["permissions"]})

            else:
                # results.append({"role": role,"permissions": permsdict[role]})
                # Not really worth putting the permission codename in for these
                # but if we change our minds, use the commented out line above
                roles.append({"role": role})

        return MyAPIResponse({"results": {
            "id": request.user.id,
            "username": request.user.username,
            "email": request.user.email,
            "first_name": request.user.first_name,
            "last_name": request.user.last_name,
            "is_active": request.user.is_active,
            "last_login": request.user.last_login,
            "date_joined": request.user.date_joined,
            "roles": roles
        }})
