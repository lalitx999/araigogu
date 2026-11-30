from django import template
from django.utils import timezone, translation
from django.utils.dateformat import format as date_format

register = template.Library()


@register.filter
def en_date(value, fmt="M d"):
    """The original showed English month names ('Nov 13'); keep that whatever the site language."""
    if not value:
        return ""
    with translation.override("en"):
        return date_format(timezone.localtime(value), fmt)


@register.filter
def handle(name):
    """'Some Name' -> 'somename' (the original's @handle)."""
    return "".join(str(name or "").split()).lower()


@register.filter
def ago(value):
    """Thai relative time ("5 นาทีที่แล้ว"). Django's timesince has no Thai translation and prints English."""
    from django.utils import timezone
    if not value:
        return ""
    seconds = max(0, int((timezone.now() - value).total_seconds()))
    for size, unit in ((365 * 86400, "ปี"), (30 * 86400, "เดือน"), (7 * 86400, "สัปดาห์"),
                       (86400, "วัน"), (3600, "ชั่วโมง"), (60, "นาที")):
        if seconds >= size:
            return f"{seconds // size} {unit}ที่แล้ว"
    return "เมื่อสักครู่"
