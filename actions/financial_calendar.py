"""Read user-approved exchange calendars and align sourced observations."""
from core.financial_alignment import align_observations
from core.financial_calendar import load_calendar


def run(parameters):
    fields = dict(parameters or {})
    operation = fields.pop("operation", None)
    try:
        if operation == "inspect_session" and set(fields) == {"calendar_file","at"}:
            return load_calendar(fields["calendar_file"]).inspect(fields["at"])
        if operation == "align" and {"series","as_of"} <= fields.keys() <= {"series","as_of","max_rows","period_start"}:
            return align_observations(**fields)
    except (ValueError, TypeError, OSError) as exc:
        return f"Calendar or alignment unavailable: {exc}"
    return "Choose inspect_session with a calendar file and timestamp, or align with supplied series and a cutoff."


_INSTANT = {"type":"STRING","description":"Timezone-aware ISO timestamp."}
TOOL = {
    "name":"financial_calendar",
    "description":"Read-only exchange session inspection for a user-supplied Given Data/My Files calendar JSON, or exact timestamp alignment of supplied numeric series with a single point-in-time cutoff. No generated holidays, market status guarantee, interpolation or orders.",
    "parameters":{"type":"OBJECT","required":["operation"],"properties":{
        "operation":{"type":"STRING","enum":["inspect_session","align"]},
        "calendar_file":{"type":"STRING"},"at":_INSTANT,"as_of":_INSTANT,
        "period_start":_INSTANT,"max_rows":{"type":"INTEGER"},
        "series":{"type":"ARRAY","items":{"type":"OBJECT","required":["name","source","unit","observations"],"properties":{
            "name":{"type":"STRING"},"source":{"type":"STRING"},"unit":{"type":"STRING"},
            "observations":{"type":"ARRAY","items":{"type":"OBJECT","required":["period_at","known_at","value"],"properties":{
                "period_at":_INSTANT,"known_at":_INSTANT,"value":{"type":"NUMBER"},
            }}},
        }}},
    }},
    "handler":run,
}
