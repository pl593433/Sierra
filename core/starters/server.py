"""Local MCP stdio example with one opt-in, side-effect-free tool."""

import json
import sys

TOOL = {"name": "length", "description": "Count characters in a short string",
        "inputSchema": {"type": "object", "required": ["text"], "additionalProperties": False,
                        "properties": {"text": {"type": "string", "maxLength": 256}}}}


class Server:
    def __init__(self, enabled=False):
        self.enabled = enabled
        self.state = "new"

    def handle(self, message):
        valid = isinstance(message, dict) and message.get("jsonrpc") == "2.0"
        reply = {"jsonrpc": "2.0", "id": message.get("id") if valid else None}

        def error(code, label):
            return {**reply, "error": {"code": code, "message": label}}

        if not valid or not isinstance(message.get("method"), str):
            return error(-32600, "Invalid request")
        method = message["method"]
        params = message.get("params", {})
        if "id" not in message:
            if self.state == "waiting" and method == "notifications/initialized":
                self.state = "ready"
            return None
        if not isinstance(params, dict):
            return error(-32602, "Invalid parameters")
        if method == "initialize" and self.state == "new":
            self.state = "waiting"
            result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
                      "serverInfo": {"name": "local-length", "version": "1.0.0"}}
        elif method == "ping":
            result = {}
        elif self.state != "ready":
            return error(-32002, "Initialize first")
        elif method == "tools/list":
            result = {"tools": [TOOL] if self.enabled else []}
        elif method == "tools/call":
            if not self.enabled or params.get("name") != TOOL["name"]:
                return error(-32601, "Tool unavailable")
            args = params.get("arguments")
            if (not isinstance(args, dict) or set(args) != {"text"} or not isinstance(args["text"], str)
                    or len(args["text"]) > 256):
                return error(-32602, "Expected a short string")
            result = {"content": [{"type": "text", "text": str(len(args["text"]))}]}
        elif method == "resources/list":
            result = {"resources": [{"name": "Help", "uri": "demo://help", "mimeType": "text/plain"}]}
        elif method == "resources/read" and params.get("uri") == "demo://help":
            result = {"contents": [{"uri": "demo://help", "text": "Count up to 256 characters."}]}
        elif method == "prompts/list":
            result = {"prompts": [{"name": "example"}]}
        elif method == "prompts/get" and params.get("name") == "example":
            result = {"messages": [{"role": "user", "content": {"type": "text", "text": "Count abc."}}]}
        else:
            return error(-32601, "Method unavailable")
        return {**reply, "result": result}


if __name__ == "__main__":
    server = Server(sys.argv[1:] == ["--allow-length"])
    while line := sys.stdin.buffer.readline(8193):
        if len(line) > 8192:
            break
        try:
            response = server.handle(json.loads(line))
        except (ValueError, RecursionError):
            response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if response is not None:
            print(json.dumps(response), flush=True)
