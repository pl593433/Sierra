"""Google Calendar API connector."""
from .operations import Operation as Op, Service, body
from .handlers import (
    upcoming,
)

SERVICE = Service('calendar', 'Google Calendar', 'calendar', 'v3', (
    Op('events', 'List upcoming or date-bounded Calendar events; use calendarId primary for the main calendar.', 'events.list', 'calendar.events.readonly', 'calendarId timeMin timeMax timeZone maxResults pageToken q', handler=upcoming),
    Op('create', 'Create a Calendar event or invitation after approval.', 'events.insert', 'calendar.events', 'calendarId sendUpdates', write=True, inputs=body('Event JSON with summary, start and end (dateTime with offset or all-day date), optional attendees and reminders')),
    Op('update', 'Update a Calendar event or its reminders.', 'events.patch', 'calendar.events', 'calendarId eventId sendUpdates', write=True, inputs=body('Event JSON patch, for example reminders with useDefault and overrides')),
    Op('cancel', 'Cancel a Calendar event or meeting.', 'events.delete', 'calendar.events', 'calendarId eventId sendUpdates', write=True),
    Op('availability', 'Check schedule availability.', 'freebusy.query', 'calendar.events.freebusy', inputs=body('JSON with timeMin and timeMax RFC3339 timestamps, and items array with calendar ids')),
))
