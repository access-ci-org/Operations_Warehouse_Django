from django.views.debug import technical_500_response

from rest_framework.views import APIView
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.renderers import JSONRenderer
from rest_framework.generics import GenericAPIView

import sys

from itertools import chain

from django.contrib.auth.models import Permission

from integration_badges.models import CiderGroups

from warehouse_tools.responses import MyAPIResponse

from django.conf import settings

DISABLE_PERMISSIONS_FOR_DEBUGGING = settings.DISABLE_PERMISSIONS_FOR_DEBUGGING


# Create your views here.

class Debug_Dump(APIView):
    '''
        Display technical_500_response for debugging purposes.
    '''
    permission_classes = (IsAuthenticated,)
    schema = None
    def get(self, request, format=None, **kwargs):
        return technical_500_response(request, *sys.exc_info(), status_code=400)


def get_roles_json_array(request):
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
    results = []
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
                results.append({"role": role, "info_groupids": permsdict[role]["info_groupids"],
                                "info_resourceids": resource_ids_list,
                                "permissions": permsdict[role]["permissions"]})

        else:
            # results.append({"role": role,"permissions": permsdict[role]})
            # Not really worth putting the permission codename in for these
            # but if we change our minds, use the commented out line above
            results.append({"role": role})

    print("###### DISABLE_PERMISSIONS_FOR_DEBUGGING ", DISABLE_PERMISSIONS_FOR_DEBUGGING)

    return results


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

        return MyAPIResponse({"results": {
            "id": request.user.id,
            "username": request.user.username,
            "email": request.user.email,
            "first_name": request.user.first_name,
            "last_name": request.user.last_name,
            "is_active": request.user.is_active,
            "last_login": request.user.last_login,
            "date_joined": request.user.date_joined,
            "roles": get_roles_json_array(request)
        }})