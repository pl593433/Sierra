"""Gmail messages, drafts, labels and attachments."""
import base64
from email.message import EmailMessage

from .auth import GoogleIntegrationError
from .operations import Operation as Op, Service, body


def inbox(call, args):
    args["maxResults"] = min(20, max(1, args.get("maxResults", 10)))
    page = call("users.messages.list", userId="me", **args)
    items = [
        call("users.messages.get", userId="me", id=item["id"], format="metadata",
             metadataHeaders=["From", "To", "Subject", "Date"])
        for item in page.get("messages", [])
    ]
    return {"messages": items, "nextPageToken": page.get("nextPageToken")}


def unread(call, args):
    return inbox(call, {**args, "q": "is:unread"})


def compose(call, args, *, draft=False, reply=False):
    message = EmailMessage()
    message["To"] = args["to"]
    message["Subject"] = args["subject"]
    if not message["To"].addresses or any(not a.domain for a in message["To"].addresses):
        raise GoogleIntegrationError("Enter valid recipient email addresses.")
    message.set_content(args["text"])
    payload = {}
    if reply:
        original = call("users.messages.get", userId="me", id=args["id"],
                        format="metadata", metadataHeaders=["Message-ID", "References", "Subject"])
        headers = {item["name"].lower(): item["value"] for item in original["payload"].get("headers", [])}
        message.replace_header("Subject", headers.get("subject", args["subject"]))
        if headers.get("message-id"):
            message["In-Reply-To"] = headers["message-id"]
            message["References"] = " ".join(filter(None, (headers.get("references"), headers["message-id"])))
        payload["threadId"] = original["threadId"]
    payload["raw"] = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")
    if draft:
        return call("users.drafts.create", userId="me", body={"message": payload})
    return call("users.messages.send", userId="me", body=payload)


def attachment(call, args):
    from .transfer import save_download
    name = args.pop("filename")
    result = call("users.messages.attachments.get", **args)
    data = result["data"]
    return save_download(name, base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)))


def read_message(call, args):
    result = call("users.messages.get", format="full", **args)
    payload = result.get("payload", {})
    text = []
    fallback = []
    attachments = []

    def visit(part):
        body = part.get("body", {})
        mime = part.get("mimeType", "")
        filename = part.get("filename")
        attachment_id = body.get("attachmentId")
        if filename and attachment_id:
            attachments.append({"filename": filename, "id": attachment_id})
        elif mime in {"text/plain", "text/html"} and body.get("data"):
            data = body["data"][:24000]
            decoded = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
            (text if mime == "text/plain" else fallback).append(decoded.decode("utf-8", "replace"))
        for child in part.get("parts", []):
            visit(child)

    visit(payload)
    headers = {item["name"].lower(): item["value"] for item in payload.get("headers", [])}
    return {"id": result["id"], "threadId": result.get("threadId"), "snippet": result.get("snippet"),
            "headers": {key: headers.get(key, "") for key in ("from", "to", "subject", "date")},
            "text": "\n".join(text or fallback)[:12000], "attachments": attachments}


COMPOSE = (("to", "STRING", "Recipient email address(es)", True),
           ("subject", "STRING", "Subject", True), ("text", "STRING", "Plain-text message body", True))
SERVICE = Service("gmail", "Gmail", "gmail", "v1", (
    Op("search", "Search Gmail using Gmail query syntax; userId is always me.", "users.messages.list", "gmail.readonly", "q maxResults pageToken", handler=inbox),
    Op("unread", "Get unread Gmail metadata and snippets for a user-requested summary (maximum 20 per page).", "users.messages.list", "gmail.readonly", "maxResults pageToken", handler=unread),
    Op("read", "Read a Gmail message and list its attachment IDs. Set userId to me.", "users.messages.get", "gmail.readonly", "userId id", handler=read_message),
    Op("draft", "Create a Gmail draft.", "users.drafts.create", "gmail.compose", write=True, handler=lambda c,a: compose(c,a,draft=True), inputs=COMPOSE),
    Op("send", "Send a Gmail email after approval.", "users.messages.send", "gmail.send", write=True, handler=compose, inputs=COMPOSE),
    Op("reply", "Reply in an existing Gmail thread after approval.", "users.messages.send", "gmail.modify", write=True, handler=lambda c,a: compose(c,a,reply=True), inputs=COMPOSE + (("id", "STRING", "Original Gmail message ID", True),)),
    Op("labels", "List Gmail labels. Set userId to me.", "users.labels.list", "gmail.readonly", "userId"),
    Op("create_label", "Create a Gmail label. Set userId to me.", "users.labels.create", "gmail.labels", "userId", True, inputs=body('Label JSON with name.')),
    Op("update_label", "Update a Gmail label. Set userId to me.", "users.labels.patch", "gmail.labels", "userId id", True, inputs=body('Label JSON with name or visibility.')),
    Op("delete_label", "Delete a Gmail label. Set userId to me.", "users.labels.delete", "gmail.labels", "userId id", True),
    Op("apply_labels", "Add or remove Gmail message labels. Set userId to me.", "users.messages.modify", "gmail.modify", "userId id", True, inputs=body('JSON with addLabelIds and/or removeLabelIds arrays.')),
    Op("attachment", "Download a Gmail attachment to SIERRA's Google downloads folder. Set userId to me.", "users.messages.attachments.get", "gmail.readonly", "userId messageId id", True, attachment,
       (("filename","STRING","Filename for saving this attachment",True),)),
))
