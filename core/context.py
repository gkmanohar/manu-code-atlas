from django.conf import settings

from .models import Project


def atlas_context(request):
    m = getattr(request, "resolver_match", None)
    pid = m.kwargs.get("pid") if m else None
    project = Project.objects.filter(pk=pid).first() if pid else None
    return {"nav_projects": Project.objects.only("id", "name", "workspace")[:50], "current_project": project,
            "nav_name": m.url_name if m else "", "read_only": settings.ATLAS_READ_ONLY}
