"""Google Slides API connector."""
from .operations import Operation as Op, Service, body
from .handlers import (
    SLIDE_REQUESTS,
    create_presentation,
)

SERVICE = Service('slides', 'Google Slides', 'slides', 'v1', (
    Op('create', 'Create a Google Slides presentation, optionally with initial slide requests.', 'presentations.create', 'presentations', write=True, handler=create_presentation, inputs=body('Presentation JSON with title') + SLIDE_REQUESTS),
    Op('read', 'Read slides, text and presentation structure.', 'presentations.get', 'presentations.readonly', 'presentationId'),
    Op('edit', 'Add or modify slides, text and supported images.', 'presentations.batchUpdate', 'presentations', 'presentationId', write=True, inputs=body('JSON requests array with createSlide, createShape, insertText, updateTextStyle, or createImage (Google-fetchable URL)')),
))
