"""Google Forms API connector."""
from .auth import GoogleIntegrationError
from .operations import Operation as Op, Service, body

def add_questions(call, args):
    requests = args["body"].get("requests")
    if not isinstance(requests, list) or not requests:
        raise GoogleIntegrationError("Provide at least one createItem request.")
    for request in requests:
        if not isinstance(request, dict) or set(request) != {"createItem"}:
            raise GoogleIntegrationError("Only createItem question requests are supported here.")
        creation = request["createItem"]
        item = creation.get("item") if isinstance(creation, dict) else None
        if not isinstance(item, dict) or "questionItem" not in item:
            raise GoogleIntegrationError("Each new form item must contain a questionItem.")
    return call("forms.batchUpdate", **args)


SERVICE = Service('forms', 'Google Forms', 'forms', 'v1', (
    Op('create', 'Create a Google Form.', 'forms.create', 'forms.body', write=True, inputs=body('JSON with info.title')),
    Op('read', 'Read Google Form questions and structure.', 'forms.get', 'forms.body.readonly', 'formId'),
    Op('add_questions', 'Add questions to a Google Form.', 'forms.batchUpdate', 'forms.body', 'formId', write=True, handler=add_questions, inputs=body('JSON requests array with createItem objects, questionItem and location.index')),
    Op('responses', 'Retrieve Google Form submissions.', 'forms.responses.list', 'forms.responses.readonly', 'formId filter pageSize pageToken'),
))
