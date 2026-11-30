import inspect
from lang.lsp import LanguageServer

source = inspect.getsource(LanguageServer.handle)
for number, line in enumerate(source.splitlines(), start=1):
    if "codeAction" in line or "diagnostics" in line or "result = actions" in line:
        print(number, repr(line))
