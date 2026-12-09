"""Google Docs API connector."""
from .operations import Operation as Op, Service, body
from .handlers import (
    INITIAL,
    append_document,
    create_document,
    read_document,
)

SERVICE = Service('docs', 'Google Docs', 'docs', 'v1', (
    Op('create', 'Create a Google Doc, optionally with initial text after approval.', 'documents.create', 'documents', write=True, handler=create_document, inputs=body('JSON with title') + INITIAL),
    Op('read', 'Read a Google Doc including text and structure.', 'documents.get', 'documents.readonly', 'documentId includeTabsContent', handler=read_document),
    Op('append', 'Append plain text to a Google Doc.', 'documents.batchUpdate', 'documents', 'documentId', write=True, handler=append_document, inputs=(("text", "STRING", "Plain text to append", True),)),
    Op('edit', 'Edit or format a Google Doc with supported Docs requests.', 'documents.batchUpdate', 'documents', 'documentId', write=True, inputs=body('JSON requests array using Docs operations such as insertText, replaceAllText, updateTextStyle, updateParagraphStyle; use writeControl when available')),
))
