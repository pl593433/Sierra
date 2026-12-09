"""YouTube API connector."""
from .operations import Operation as Op, Service, body
from .handlers import (
    item_write,
    playlist_items,
    playlist_update,
    playlist_write,
    playlists,
    search_video,
    subscription_write,
    subscriptions,
    video,
)

SERVICE = Service('youtube', 'YouTube', 'youtube', 'v3', (
    Op('search', 'Search for YouTube videos.', 'search.list', 'youtube.readonly', 'q maxResults pageToken order', handler=search_video),
    Op('video', 'Retrieve YouTube video metadata and statistics.', 'videos.list', 'youtube.readonly', 'id', handler=video),
    Op('playlists', "List the connected user's YouTube playlists.", 'playlists.list', 'youtube.readonly', 'maxResults pageToken', handler=playlists),
    Op('playlist_items', 'List YouTube playlist videos.', 'playlistItems.list', 'youtube.readonly', 'playlistId maxResults pageToken', handler=playlist_items),
    Op('create_playlist', 'Create a YouTube playlist.', 'playlists.insert', 'youtube.force-ssl', write=True, handler=playlist_write, inputs=body('JSON with snippet.title and optional status.privacyStatus')),
    Op('update_playlist', 'Update a YouTube playlist.', 'playlists.update', 'youtube.force-ssl', write=True, handler=playlist_update, inputs=body('JSON with id, snippet.title, and optional status.privacyStatus')),
    Op('delete_playlist', 'Delete a YouTube playlist.', 'playlists.delete', 'youtube.force-ssl', 'id', write=True),
    Op('add_video', 'Add a video to a YouTube playlist.', 'playlistItems.insert', 'youtube.force-ssl', write=True, handler=item_write, inputs=body('JSON with snippet.playlistId and snippet.resourceId.kind youtube#video and videoId')),
    Op('remove_video', 'Remove a YouTube playlist item by its playlist-item ID.', 'playlistItems.delete', 'youtube.force-ssl', 'id', write=True),
    Op('subscriptions', "List the connected user's YouTube subscriptions.", 'subscriptions.list', 'youtube.readonly', 'maxResults pageToken', handler=subscriptions),
    Op('subscribe', 'Subscribe to a YouTube channel.', 'subscriptions.insert', 'youtube.force-ssl', write=True, handler=subscription_write, inputs=body('JSON with snippet.resourceId.kind youtube#channel and channelId')),
    Op('unsubscribe', 'Remove a YouTube subscription by subscription ID.', 'subscriptions.delete', 'youtube.force-ssl', 'id', write=True),
))
