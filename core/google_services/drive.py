"""Google Drive API connector."""
from .operations import Operation as Op, Service, body
from .handlers import (
    DOWNLOAD,
    READ,
    download_file,
    folder,
    read_file,
    upload_file,
)

SERVICE = Service('drive', 'Google Drive', 'drive', 'v3', (
    Op('search', 'Search Drive files and folders using a Drive query.', 'files.list', 'drive.readonly', 'q pageSize pageToken orderBy'),
    Op('metadata', 'Read Drive file metadata.', 'files.get', 'drive.readonly', 'fileId'),
    Op('read', 'Read a Drive text file or export a native Google file as text where supported.', 'files.get', 'drive.readonly', 'fileId', handler=read_file, inputs=READ),
    Op('download', 'Download a Drive file or export a native Google file.', 'files.get', 'drive.readonly', 'fileId', write=True, handler=download_file, inputs=DOWNLOAD),
    Op('upload', 'Upload the user-selected local file to Drive.', 'files.create', 'drive.file', write=True, handler=upload_file, inputs=body('Optional file metadata including name and parents')),
    Op('create_folder', 'Create a Drive folder.', 'files.create', 'drive.file', write=True, handler=folder, inputs=body('JSON with name and optional parents')),
    Op('update', 'Rename, move or trash a Drive file selected for SIERRA.', 'files.update', 'drive.file', 'fileId addParents removeParents', write=True, inputs=body('JSON with name or trashed, or {} when moving')),
    Op('permissions', 'List Drive sharing permissions.', 'permissions.list', 'drive.readonly', 'fileId pageSize pageToken'),
    Op('share', 'Share a Drive file with a supported permission.', 'permissions.create', 'drive.file', 'fileId sendNotificationEmail', write=True, inputs=body('JSON with type, role, and emailAddress or domain as applicable')),
    Op('update_permission', 'Change a sharing permission.', 'permissions.update', 'drive.file', 'fileId permissionId', write=True, inputs=body('JSON with role')),
    Op('remove_permission', 'Remove a sharing permission.', 'permissions.delete', 'drive.file', 'fileId permissionId', write=True),
))
