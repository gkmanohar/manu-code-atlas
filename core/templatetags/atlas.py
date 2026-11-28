import datetime
import posixpath

from django import template
from django.utils.http import urlencode

register = template.Library()

LANG_COLORS = {"python": "#5B6CFF", "javascript": "#F5B231", "typescript": "#17A2B8", "html": "#e34c26", "css": "#8a63d2",
               "json": "#6e7681", "markdown": "#7d8590", "java": "#b07219", "go": "#00add8", "rust": "#dea584",
               "c": "#555555", "cpp": "#f34b7d", "php": "#4f5d95", "csharp": "#178600", "yaml": "#cb171e", "toml": "#9c4221"}


@register.filter
def get(d, key):
    try:
        return d.get(key)
    except AttributeError:
        return None


@register.filter
def basename(p):
    return posixpath.basename(p or "")


@register.filter
def dirname(p):
    return posixpath.dirname(p or "")


@register.filter
def langcolor(lang):
    return LANG_COLORS.get(lang, "#6e7681")


@register.filter
def ts(v):
    try:
        return datetime.datetime.fromtimestamp(int(v), datetime.timezone.utc).strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        return ""


@register.filter
def pct(a, b):
    try:
        return round(100 * float(a) / float(b)) if float(b) else 0
    except (TypeError, ValueError):
        return 0


@register.filter
def kshort(kind):
    return {"class": "C", "function": "ƒ", "method": "m", "component": "◇", "interface": "I", "type": "T", "enum": "E",
            "variable": "v", "module": "M"}.get(kind, "·")


@register.simple_tag(takes_context=True)
def q(context, **kw):
    """Current query string with overrides (keeps ?scan=)."""
    params = context["request"].GET.copy()
    for k, v in kw.items():
        if v is None or v == "":
            params.pop(k, None)
        else:
            params[k] = v
    s = params.urlencode()
    return "?" + s if s else ""


@register.simple_tag(takes_context=True)
def scanq(context):
    scan = context.get("scan")
    req = context["request"]
    if req.GET.get("scan") and scan:
        return f"?scan={scan.number}"
    return ""


@register.filter
def nonzero(d):
    return {k: v for k, v in (d or {}).items() if v}
