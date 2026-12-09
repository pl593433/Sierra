"""Google Contacts API connector."""
from .operations import Operation as Op, Service, body
from .handlers import (
    search_contacts,
)

SERVICE = Service('contacts', 'Google Contacts', 'people', 'v1', (
    Op('search', 'Search Google Contacts; readMask example names,emailAddresses,phoneNumbers.', 'people.searchContacts', 'contacts.readonly', 'query readMask pageSize', handler=search_contacts),
    Op('read', 'Read a Google contact by people resource name; provide personFields.', 'people.get', 'contacts.readonly', 'resourceName personFields'),
    Op('create', 'Create a Google contact.', 'people.createContact', 'contacts', 'personFields', write=True, inputs=body('Person JSON using names, emailAddresses and/or phoneNumbers')),
    Op('update', 'Update a Google contact using the current CONTACT source etag.', 'people.updateContact', 'contacts', 'resourceName updatePersonFields personFields', write=True, inputs=body('Person JSON including metadata.sources from a fresh read and fields matching updatePersonFields')),
))
