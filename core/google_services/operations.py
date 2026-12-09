"""Tool operation metadata and discovery-backed validation."""
from dataclasses import dataclass
from functools import lru_cache
import json

from googleapiclient.discovery_cache import get_static_doc

from .auth import GoogleIntegrationError

AUTH = "https://www.googleapis.com/auth/"
TYPES = {"string": "STRING", "integer": "INTEGER", "boolean": "BOOLEAN", "number": "NUMBER"}


@lru_cache
def discovery(api, version):
    return json.loads(get_static_doc(api, version))


@dataclass(frozen=True)
class Operation:
    name: str
    description: str
    method: str
    scope: str
    fields: str = ""
    write: bool = False
    handler: object = None
    inputs: tuple = ()

    @property
    def permission(self):
        return AUTH + self.scope

    def method_info(self, service):
        document = discovery(service.api, service.version)
        *resources, method = self.method.split(".")
        for resource in resources:
            document = document["resources"][resource]
        result = document["methods"][method]
        if self.permission not in result.get("scopes", []):
            raise ValueError(f"{service.key}.{self.name}: OAuth scope incompatible with Google API.")
        return result

    def schema(self, service):
        info = self.method_info(service)
        properties = {}
        required = []
        for field in self.fields.split():
            spec = info["parameters"][field]
            properties[field] = {"type": TYPES[spec["type"]]}
            if spec.get("repeated"):
                properties[field] = {"type": "ARRAY", "items": properties[field]}
            if spec.get("required"):
                required.append(field)
        for name, kind, description, mandatory in self.inputs:
            properties[name] = {"type": kind, "description": description}
            if mandatory:
                required.append(name)
        return {"type": "OBJECT", "properties": properties, "required": required}

    def validate(self, service, values):
        if not isinstance(values, dict):
            raise GoogleIntegrationError("Arguments must be an object.")
        schema = self.schema(service)
        properties = schema["properties"]
        if values.keys() - properties.keys():
            raise GoogleIntegrationError("Unexpected tool arguments.")
        if set(schema["required"]) - values.keys():
            raise GoogleIntegrationError("A required tool argument is missing.")
        for key, value in values.items():
            kind = properties[key]["type"]
            if kind == "STRING":
                valid = type(value) is str and len(value) <= 100_000 and bool(value.strip())
            elif kind == "ARRAY":
                valid = isinstance(value, list) and 0 < len(value) <= 100 and all(
                    isinstance(item, str) and 0 < len(item) <= 1024 for item in value)
            else:
                valid = type(value) in {"INTEGER": (int,), "BOOLEAN": (bool,),
                                        "NUMBER": (int, float)}[kind]
            if not valid:
                raise GoogleIntegrationError(f"Invalid value for {key}.")
        args = dict(values)
        if "body_json" in args:
            try:
                args["body"] = json.loads(args.pop("body_json"))
            except (ValueError, RecursionError):
                raise GoogleIntegrationError("The request body must contain valid JSON.") from None
            if not isinstance(args["body"], dict):
                raise GoogleIntegrationError("The request body must be a JSON object.")
        return args


@dataclass(frozen=True)
class Service:
    key: str
    label: str
    api: str
    version: str
    operations: tuple

    def scopes(self, writes=False):
        return {op.permission for op in self.operations if writes or not op.write}


def body(description):
    return (("body_json", "STRING", description, True),)
