"""Google Tasks API connector."""
from .operations import Operation as Op, Service, body
from .handlers import (
    complete,
    pending,
)

SERVICE = Service('tasks', 'Google Tasks', 'tasks', 'v1', (
    Op('lists', 'List Google Tasks lists.', 'tasklists.list', 'tasks.readonly', 'maxResults pageToken'),
    Op('pending', 'List pending tasks; use @default for the default list.', 'tasks.list', 'tasks.readonly', 'tasklist maxResults pageToken', handler=pending),
    Op('create', 'Create a Google task.', 'tasks.insert', 'tasks', 'tasklist parent previous', write=True, inputs=body('Task JSON with title and optional notes or due date')),
    Op('update', 'Update a Google task.', 'tasks.patch', 'tasks', 'tasklist task', write=True, inputs=body('Task JSON patch, such as title, notes or due')),
    Op('complete', 'Mark a Google task completed.', 'tasks.patch', 'tasks', 'tasklist task', write=True, handler=complete),
))
