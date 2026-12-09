"""Google Chat API connector."""
from .operations import Operation as Op, Service, body

SERVICE = Service('chat', 'Google Chat', 'chat', 'v1', (
    Op('spaces', 'List accessible Google Chat spaces.', 'spaces.list', 'chat.spaces.readonly', 'filter pageSize pageToken'),
    Op('messages', 'Read Google Chat messages in an accessible space.', 'spaces.messages.list', 'chat.messages.readonly', 'parent filter orderBy pageSize pageToken'),
    Op('send', 'Send a Google Chat message after approval.', 'spaces.messages.create', 'chat.messages.create', 'parent messageReplyOption', write=True, inputs=body('Message JSON with text and optional thread.name')),
    Op('create_space', 'Create a supported Google Chat space.', 'spaces.create', 'chat.spaces.create', 'requestId', write=True, inputs=body('Space JSON with displayName and spaceType SPACE')),
    Op('update_space', 'Update a Google Chat space where authorized.', 'spaces.patch', 'chat.spaces', 'name updateMask', write=True, inputs=body('Space JSON patch matching updateMask')),
    Op('delete_space', 'Delete a Google Chat space where authorized.', 'spaces.delete', 'chat.delete', 'name', write=True),
))
