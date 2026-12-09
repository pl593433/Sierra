"""Adapters for operations requiring multiple API calls or shaped arguments."""
from datetime import datetime, timezone
from pathlib import Path
import json

from .auth import GoogleIntegrationError
from .transfer import save_download

READ = (("export_mime", "STRING", "Optional Google export MIME type; defaults to text/plain for native files", False),)
DOWNLOAD = READ + (("filename", "STRING", "Output filename without directory", True),)
INITIAL = (("text", "STRING", "Initial plain text for the new document", False),)
SLIDE_REQUESTS = (("requests_json", "STRING", "Optional JSON array of Google Slides batch requests for the new deck", False),)


def _file_bytes(call, args):
    metadata = call("files.get", fileId=args["fileId"], fields="id,name,mimeType,size")
    mime = metadata["mimeType"]
    if mime == "application/vnd.google-apps.folder":
        raise GoogleIntegrationError("Select a file instead of a folder.")
    if mime.startswith("application/vnd.google-apps."):
        data = call("files.export", fileId=args["fileId"], mimeType=args.get("export_mime", "text/plain"))
    else:
        if int(metadata.get("size", 0)) > 25 * 1024 * 1024:
            raise GoogleIntegrationError("This connector supports files up to 25 MB.")
        data = call("files.get_media", fileId=args["fileId"])
    return metadata, data


def read_file(call, args):
    metadata, data = _file_bytes(call, args)
    try:
        content = data.decode("utf-8")
    except UnicodeDecodeError:
        raise GoogleIntegrationError("This file is binary. Download it or use its dedicated Google tool.") from None
    if "\x00" in content:
        raise GoogleIntegrationError("This file is binary. Download it or use its dedicated Google tool.")
    return {"file": metadata, "text": content[:20000], "truncated": len(content) > 20000}


def download_file(call, args):
    _, data = _file_bytes(call, args)
    return save_download(args["filename"], data)


def upload_file(call, args):
    from googleapiclient.http import MediaFileUpload
    path = Path(args.pop("_selected_file"))
    if not path.is_file() or path.stat().st_size > 25 * 1024 * 1024:
        raise GoogleIntegrationError("Select an existing local file up to 25 MB in File Upload.")
    args["body"].setdefault("name", path.name)
    return call("files.create", media_body=MediaFileUpload(str(path)), **args)


def folder(call, args):
    args["body"]["mimeType"] = "application/vnd.google-apps.folder"
    return call("files.create", **args)


def upcoming(call, args):
    args.setdefault("timeMin", datetime.now(timezone.utc).isoformat())
    return call("events.list", singleEvents=True, orderBy="startTime", **args)


def read_document(call, args):
    args.setdefault("includeTabsContent", True)
    document = call("documents.get", **args)

    def text_nodes(node):
        if isinstance(node, dict):
            if "textRun" in node:
                yield node["textRun"].get("content", "")
            for key, value in node.items():
                if key not in {"headers", "footers", "footnotes", "namedStyles"}:
                    yield from text_nodes(value)
        elif isinstance(node, list):
            for value in node:
                yield from text_nodes(value)

    text = "".join(text_nodes(document.get("tabs") or document.get("body", {})))
    return {"documentId": document.get("documentId"), "title": document.get("title"),
            "revisionId": document.get("revisionId"), "text": text[:16000],
            "truncated": len(text) > 16000, "structure": document}


def append_document(call, args):
    if "text" not in args:
        raise GoogleIntegrationError("Text is required to append to a document.")
    return call("documents.batchUpdate", documentId=args["documentId"], body={
        "requests": [{"insertText": {"endOfSegmentLocation": {}, "text": args["text"]}}],
    })


def create_document(call, args):
    created = call("documents.create", body=args["body"])
    if args.get("text"):
        try:
            append_document(call, {"documentId": created["documentId"], "text": args["text"]})
        except Exception:
            return {"documentId": created["documentId"], "partial": "Document created; initial content could not be saved."}
    return created


def create_presentation(call, args):
    requests = json.loads(args["requests_json"]) if args.get("requests_json") else []
    if not isinstance(requests, list) or any(not isinstance(item, dict) for item in requests):
        raise GoogleIntegrationError("Slide requests must be a JSON array of objects.")
    created = call("presentations.create", body=args["body"])
    if requests:
        try:
            call("presentations.batchUpdate", presentationId=created["presentationId"], body={"requests": requests})
        except Exception:
            return {"presentationId": created["presentationId"], "partial": "Presentation created; initial slides could not be saved."}
    return created


def pending(call, args):
    args["maxResults"] = min(50, max(1, args.get("maxResults", 50)))
    return call("tasks.list", showCompleted=False, showHidden=False, **args)


def complete(call, args):
    return call("tasks.patch", body={"status": "completed"}, **args)


def search_contacts(call, args):
    # People API documents an empty-query warmup before a search.
    call("people.searchContacts", query="", readMask=args["readMask"])
    return call("people.searchContacts", **args)


def create_space(call, args):
    return call("spaces.create", body={})


def search_video(call, args):
    return call("search.list", part="snippet", type="video", **args)


def video(call, args):
    return call("videos.list", part="snippet,contentDetails,statistics", **args)


def playlists(call, args):
    return call("playlists.list", part="snippet,status,contentDetails", mine=True, **args)


def playlist_items(call, args):
    return call("playlistItems.list", part="snippet,contentDetails", **args)


def playlist_write(call, args):
    parts = "snippet,status" if "status" in args["body"] else "snippet"
    return call("playlists.insert", part=parts, **args)


def playlist_update(call, args):
    parts = "snippet,status" if "status" in args["body"] else "snippet"
    return call("playlists.update", part=parts, **args)


def item_write(call, args):
    return call("playlistItems.insert", part="snippet", **args)


def subscriptions(call, args):
    return call("subscriptions.list", part="snippet", mine=True, **args)


def subscription_write(call, args):
    return call("subscriptions.insert", part="snippet", **args)
