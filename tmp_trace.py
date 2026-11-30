import sys
from lang.lsp import LanguageServer

server = LanguageServer()
uri = "file:///quickfix.yl"
server.documents[uri] = "tex output count\n"
diagnostic = {
    "range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 3}},
    "code": "unknown-command",
    "message": "Unknown command: tex",
}
seen = []


def trace(frame, event, arg):
    if frame.f_code.co_name == "handle":
        if event == "line":
            seen.append(frame.f_lineno)
        elif event == "return":
            print("RETURN", arg)
    return trace


sys.settrace(trace)
server.handle({
    "jsonrpc": "2.0", "id": 2, "method": "textDocument/codeAction",
    "params": {"textDocument": {"uri": uri}, "context": {"diagnostics": [diagnostic]}},
})
sys.settrace(None)
print("last lines", seen[-20:])
