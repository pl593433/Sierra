"""Google Meet API connector."""
from .operations import Operation as Op, Service, body
from .handlers import (
    create_space,
)

SERVICE = Service('meet', 'Google Meet', 'meet', 'v2', (
    Op('create_space', 'Create a Google Meet space and meeting URL.', 'spaces.create', 'meetings.space.created', write=True, handler=create_space),
    Op('space', 'Read Google Meet meeting-space information by spaces resource name.', 'spaces.get', 'meetings.space.readonly', 'name'),
    Op('conferences', 'List supported Google Meet conference records.', 'conferenceRecords.list', 'meetings.space.readonly', 'filter pageSize pageToken'),
    Op('conference', 'Read a supported Google Meet conference record.', 'conferenceRecords.get', 'meetings.space.readonly', 'name'),
))
