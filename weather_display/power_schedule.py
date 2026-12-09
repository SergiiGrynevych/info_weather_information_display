"""Translate YASNO's Kyiv outage schedules into display data."""

import re
from urllib.parse import urlencode


YASNO = "https://app.yasno.ua/api/blackout-service/public/shutdowns"
GROUP_PATTERN = re.compile(r"[1-9][0-9]{0,2}\.[1-9][0-9]?")
ADDRESS_STEPS = {
    "streets": ("query",),
    "houses": ("streetId", "query"),
    "group": ("streetId", "houseId"),
}


def address_request(step, query, settings):
    params = {"regionId": settings["region_id"], "dsoId": settings["dso_id"]}
    for key in ADDRESS_STEPS[step]:
        value, = query[key]
        value = value.strip()
        if key == "query":
            if not (3 if step == "streets" else 1) <= len(value) <= 80:
                raise ValueError("Invalid address query")
        elif not re.fullmatch(r"[1-9][0-9]{0,9}", value):
            raise ValueError("Invalid address ID")
        params[key] = value
    return f"{YASNO}/addresses/v2/{step}?{urlencode(params)}"


def address_response(step, data):
    if step == "group":
        group = f"{data['group']}.{data['subgroup']}"
        return {"group": group if GROUP_PATTERN.fullmatch(group) else None}
    if not isinstance(data, list):
        raise ValueError("Invalid address results")
    return [{"id": item["id"], "value": item["value"]} for item in data[:20]]


def schedule_response(groups, group):
    source = groups.get(group) if isinstance(groups, dict) else None
    if not isinstance(source, dict):
        return {"group": group, "days": []}
    days = []
    for key in ("today", "tomorrow"):
        day = source.get(key)
        if not isinstance(day, dict) or not isinstance(day.get("date"), str):
            continue
        slots = day.get("slots")
        days.append({
            "date": day["date"][:10],
            "status": day.get("status"),
            "slots": [
                {"start": slot["start"], "end": slot["end"], "type": slot.get("type")}
                for slot in slots if isinstance(slot, dict)
                and type(slot.get("start")) is int and type(slot.get("end")) is int
                and 0 <= slot["start"] < slot["end"] <= 1440
            ] if isinstance(slots, list) else [],
        })
    return {"group": group, "days": days}
