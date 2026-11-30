from lang.lsp import LanguageServer

server = LanguageServer()
uri = "file:///demo.yl"
source = (
    "### Adds two values.\n"
    "### Parameters:\n"
    "###   a: first value\n"
    "### Returns:\n"
    "###   the sum\n"
    "func define add a b\n"
    "    return a + b\n"
    "endfunc\n"
    "\n"
    "record define Point x:int y:int\n"
    "record create Point p 1 2\n"
    "define var total: int = add(1, 2)\n"
)
server.documents[uri] = source


def call(method, params):
    return server.handle({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})[0]["result"]


print("format", call("textDocument/formatting", {"textDocument": {"uri": uri}, "options": {"tabSize": 2, "insertSpaces": True}}))
print("semantic", len(call("textDocument/semanticTokens/full", {"textDocument": {"uri": uri}})["data"]))
print("folding", call("textDocument/foldingRange", {"textDocument": {"uri": uri}}))
print("highlight", call("textDocument/documentHighlight", {"textDocument": {"uri": uri}, "position": {"line": 5, "character": 12}}))
print("hints", call("textDocument/inlayHint", {"textDocument": {"uri": uri}, "range": {"start": {"line": 0, "character": 0}, "end": {"line": 12, "character": 0}}}))
print("hover", call("textDocument/hover", {"textDocument": {"uri": uri}, "position": {"line": 5, "character": 12}}))
print("prepare", call("textDocument/prepareCallHierarchy", {"textDocument": {"uri": uri}, "position": {"line": 5, "character": 12}}))
print("completion", call("textDocument/completion", {"textDocument": {"uri": uri}, "position": {"line": 11, "character": 0}})["items"][:2])
print("rename", call("textDocument/rename", {"textDocument": {"uri": uri}, "position": {"line": 10, "character": 18}, "newName": "px"}))
print("actions", call("textDocument/codeAction", {"textDocument": {"uri": uri}, "context": {"diagnostics": []}, "range": {"start": {"line": 11, "character": 28}, "end": {"line": 11, "character": 34}}}))
