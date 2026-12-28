import io
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname
from unittest.mock import patch

from lang.lsp import LanguageServer, _read_message, analyze_document, serve
from lang.packages import install


def _frame(message):
    content = json.dumps(message).encode("utf-8")
    return f"Content-Length: {len(content)}\r\n\r\n".encode("ascii") + content


def _read_frames(stream):
    stream.seek(0)
    messages = []
    while stream.tell() < len(stream.getvalue()):
        messages.append(_read_message(stream))
    return messages


def _path_from_file_uri(uri):
    return Path(url2pathname(unquote(urlparse(uri).path)))


class LanguageServerTests(unittest.TestCase):
    def test_manual_editor_smoke_fixture_has_expected_diagnostic(self):
        fixture = (
            Path(__file__).parent / "fixtures" / "lsp" / "manual_smoke.yl"
        )
        diagnostics = analyze_document(fixture.read_text(encoding="utf-8"))
        self.assertEqual([item["code"] for item in diagnostics], ["type-mismatch"])

    def test_initialize_advertises_editor_features(self):
        server = LanguageServer()
        response, _ = server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        capabilities = response["result"]["capabilities"]
        for feature in (
            "completionProvider", "signatureHelpProvider", "referencesProvider",
            "renameProvider", "documentSymbolProvider", "workspaceSymbolProvider",
            "codeActionProvider",
        ):
            self.assertIn(feature, capabilities)

    def test_completion_includes_commands_and_document_symbols(self):
        server = LanguageServer()
        uri = "file:///completion.yl"
        server.documents[uri] = "define var count: int = 1\nfunc define calculate value\nendfunc\n"
        response, _ = server.handle({
            "jsonrpc": "2.0", "id": 1, "method": "textDocument/completion",
            "params": {
                "textDocument": {"uri": uri},
                "position": {"line": 0, "character": 0},
            },
        })
        labels = {item["label"] for item in response["result"]["items"]}
        self.assertIn("compare", labels)
        self.assertIn("count", labels)
        self.assertIn("calculate", labels)

    def test_async_completion_hover_semantic_tokens_and_folding(self):
        server = LanguageServer()
        uri = "file:///async.yl"
        source = (
            "async func define load task\n"
            "    define var value: int = await task\n"
            "    return value\n"
            "endfunc\n"
            "async func private define hidden\n"
            "    return 1\n"
            "endfunc\n"
        )
        server.documents[uri] = source

        completion, _ = server.handle({
            "jsonrpc": "2.0", "id": 1, "method": "textDocument/completion",
            "params": {
                "textDocument": {"uri": uri},
                "position": {"line": 0, "character": 0},
            },
        })
        labels = {item["label"] for item in completion["result"]["items"]}
        for keyword in (
            "async", "await", "spawn", "cancel", "channel", "task",
            "deadline", "select", "timeout", "wait",
        ):
            self.assertIn(keyword, labels)

        hover, _ = server.handle({
            "jsonrpc": "2.0", "id": 2, "method": "textDocument/hover",
            "params": {
                "textDocument": {"uri": uri},
                "position": {
                    "line": 1,
                    "character": source.splitlines()[1].index("await") + 1,
                },
            },
        })
        self.assertIn("resolves a task", hover["result"]["contents"]["value"])

        semantic, _ = server.handle({
            "jsonrpc": "2.0", "id": 3,
            "method": "textDocument/semanticTokens/full",
            "params": {"textDocument": {"uri": uri}},
        })
        data = semantic["result"]["data"]
        self.assertTrue(data)
        tokens = []
        line = 0
        start = 0
        for index in range(0, len(data), 5):
            delta_line, delta_start, length, token_type, _ = data[
                index:index + 5
            ]
            line += delta_line
            start = delta_start if delta_line else start + delta_start
            tokens.append((line, start, length, token_type))
        keyword_type = server.handle({
            "jsonrpc": "2.0", "id": 4, "method": "initialize",
        })[0]["result"]["capabilities"]["semanticTokensProvider"]["legend"][
            "tokenTypes"
        ].index("keyword")
        self.assertIn((0, 0, 5, keyword_type), tokens)
        self.assertIn((1, 28, 5, keyword_type), tokens)
        self.assertTrue(
            any(token[0] == 4 and token[1] == 0 and token[3] == keyword_type
                for token in tokens)
        )

        folding, _ = server.handle({
            "jsonrpc": "2.0", "id": 5, "method": "textDocument/foldingRange",
            "params": {"textDocument": {"uri": uri}},
        })
        self.assertEqual(
            [(item["startLine"], item["endLine"]) for item in folding["result"]],
            [(0, 2), (4, 5)],
        )

    def test_signature_help_for_user_function(self):
        server = LanguageServer()
        uri = "file:///signature.yl"
        server.documents[uri] = (
            "func define greet name greeting=hello\nendfunc\n"
            "func call greet Ada "
        )
        response, _ = server.handle({
            "jsonrpc": "2.0", "id": 1, "method": "textDocument/signatureHelp",
            "params": {
                "textDocument": {"uri": uri},
                "position": {"line": 2, "character": len("func call greet Ada ")},
            },
        })
        self.assertEqual(response["result"]["signatures"][0]["label"], "greet(name, greeting=hello)")
        self.assertEqual(response["result"]["activeParameter"], 1)

    def test_private_function_definitions_are_analyzed_and_visible_to_editor_tools(self):
        source = (
            "func private define helper value:int -> int\n"
            "    return value\n"
            "endfunc\n"
            "func call helper "
        )
        self.assertEqual(analyze_document(source), [])

        server = LanguageServer()
        uri = "file:///private-function.yl"
        server.documents[uri] = source
        signature, _ = server.handle({
            "jsonrpc": "2.0", "id": 1, "method": "textDocument/signatureHelp",
            "params": {
                "textDocument": {"uri": uri},
                "position": {"line": 3, "character": len("func call helper ")},
            },
        })
        self.assertEqual(
            signature["result"]["signatures"][0]["label"],
            "helper(value:int) -> int",
        )
        symbols, _ = server.handle({
            "jsonrpc": "2.0", "id": 2, "method": "textDocument/documentSymbol",
            "params": {"textDocument": {"uri": uri}},
        })
        self.assertIn("helper", {item["name"] for item in symbols["result"]})

    def test_signature_help_and_parameter_symbols_support_types(self):
        server = LanguageServer()
        uri = "file:///typed-signature.yl"
        server.documents[uri] = (
            "func define increment value:int -> int\n"
            "    return value\n"
            "endfunc\n"
            "func call increment "
        )
        signature, _ = server.handle({
            "jsonrpc": "2.0", "id": 1, "method": "textDocument/signatureHelp",
            "params": {
                "textDocument": {"uri": uri},
                "position": {"line": 3, "character": len("func call increment ")},
            },
        })
        self.assertEqual(
            signature["result"]["signatures"][0]["label"],
            "increment(value:int) -> int",
        )
        references, _ = server.handle({
            "jsonrpc": "2.0", "id": 2, "method": "textDocument/references",
            "params": {
                "textDocument": {"uri": uri},
                "position": {"line": 1, "character": 12},
                "context": {"includeDeclaration": True},
            },
        })
        self.assertEqual(len(references["result"]), 2)

    def test_references_rename_and_document_symbols(self):
        server = LanguageServer()
        uri = "file:///symbols.yl"
        server.documents[uri] = (
            "define var count: int = 1\n"
            "func define read_count\n"
            "    return count\n"
            "endfunc\n"
            "text output count\n"
        )
        params = {
            "textDocument": {"uri": uri},
            "position": {"line": 0, "character": 13},
        }
        references, _ = server.handle({
            "jsonrpc": "2.0", "id": 1, "method": "textDocument/references",
            "params": {**params, "context": {"includeDeclaration": True}},
        })
        self.assertEqual(len(references["result"]), 3)
        rename, _ = server.handle({
            "jsonrpc": "2.0", "id": 2, "method": "textDocument/rename",
            "params": {**params, "newName": "total"},
        })
        self.assertEqual(len(rename["result"]["changes"][uri]), 3)
        symbols, _ = server.handle({
            "jsonrpc": "2.0", "id": 3, "method": "textDocument/documentSymbol",
            "params": {"textDocument": {"uri": uri}},
        })
        self.assertEqual({item["name"] for item in symbols["result"]}, {"count", "read_count"})

    def test_workspace_symbols_and_unknown_command_quick_fix(self):
        server = LanguageServer()
        uri = "file:///quickfix.yl"
        source = "func define calculate\nendfunc\ntex output count\n"
        server.documents[uri] = source
        workspace, _ = server.handle({
            "jsonrpc": "2.0", "id": 1, "method": "workspace/symbol",
            "params": {"query": "calcul"},
        })
        self.assertEqual(workspace["result"][0]["name"], "calculate")
        diagnostic = analyze_document(source)[0]
        actions, _ = server.handle({
            "jsonrpc": "2.0", "id": 2, "method": "textDocument/codeAction",
            "params": {
                "textDocument": {"uri": uri},
                "context": {"diagnostics": [diagnostic]},
            },
        })
        self.assertIn("Replace 'tex' with 'text'", actions["result"][0]["title"])
        edit = actions["result"][0]["edit"]["changes"][uri][0]
        self.assertEqual(edit["newText"], "text")
        self.assertEqual(edit["range"]["start"], {"line": 2, "character": 0})
        self.assertEqual(edit["range"]["end"], {"line": 2, "character": 3})

    def test_reports_syntax_diagnostics_with_source_ranges(self):
        diagnostics = analyze_document(
            'define var value: mystery = 1\n'
            'unknown command\n'
            'text output "unterminated\n'
            'if true\n'
        )

        self.assertEqual(
            [item["code"] for item in diagnostics],
            ["unknown-type", "unknown-command", "invalid-quoting", "unclosed-block"],
        )
        self.assertEqual(diagnostics[1]["range"]["start"], {"line": 1, "character": 0})
        self.assertEqual(diagnostics[1]["range"]["end"], {"line": 1, "character": 15})

    def test_reports_definite_type_mismatches_without_executing_source(self):
        diagnostics = analyze_document(
            'define var label: string = ""\n'
            "define var values: list = [1, 2]\n"
            "list len values label\n"
        )
        mismatch = next(item for item in diagnostics if item["code"] == "type-mismatch")
        self.assertEqual(mismatch["range"]["start"], {"line": 2, "character": 0})
        self.assertIn("destination 'label' has type 'string'", mismatch["message"])

    def test_reports_invalid_assert_types_and_unknown_conversion_types(self):
        diagnostics = analyze_document(
            "assert 1\n"
            "convert value to integer\n"
        )
        self.assertEqual(
            [item["code"] for item in diagnostics],
            ["type-mismatch", "unknown-type"],
        )
        self.assertIn("assert condition has type 'int'", diagnostics[0]["message"])
        self.assertIn("Unknown type: integer", diagnostics[1]["message"])

    def test_record_types_are_recognized_and_field_mismatches_reported(self):
        diagnostics = analyze_document(
            "record define Point x:int y:string\n"
            "define var origin: Point = origin\n"
            "record create Point point 1 false\n"
        )
        self.assertTrue(any(item["code"] == "type-mismatch" for item in diagnostics))
        self.assertFalse(any(item["code"] == "unknown-type" for item in diagnostics))
        mismatch = next(item for item in diagnostics if item["code"] == "type-mismatch")
        self.assertIn("field 'y' requires 'string'", mismatch["message"])

    def test_function_parameter_defaults_are_validated(self):
        self.assertEqual(
            analyze_document(
                "func define greet name greeting=hello\n"
                "endfunc\n"
            ),
            [],
        )
        diagnostic = analyze_document(
            "func define greet greeting=hello name\n"
        )[0]
        self.assertIn("required parameters must come first", diagnostic["message"])
        self.assertEqual(
            analyze_document("func define collect first *rest\nendfunc\n"),
            [],
        )

    def test_exception_blocks_are_recognized_and_checked(self):
        self.assertEqual(
            analyze_document(
                'try\nthrow "problem"\ncatch error\nfinally\nendtry\n'
            ),
            [],
        )
        diagnostics = analyze_document("catch error\n")
        self.assertIn("without an open try block", diagnostics[0]["message"])

    def test_recognizes_ffi_command_and_provides_hover(self):
        source = 'ffi call "./libnative.so" add i32 i32 1 -> result\n'
        self.assertEqual(analyze_document(source), [])

        server = LanguageServer()
        uri = "file:///ffi.yl"
        server.documents[uri] = source
        hover, _ = server.handle({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "textDocument/hover",
            "params": {
                "textDocument": {"uri": uri},
                "position": {"line": 0, "character": 1},
            },
        })
        self.assertIn("C ABI function", hover["result"]["contents"]["value"])

    def test_recognizes_assert_command_and_validates_arity(self):
        self.assertEqual(analyze_document('assert ready "not ready"\n'), [])
        diagnostics = analyze_document("assert\n")
        self.assertEqual(diagnostics[0]["message"], "Usage: assert <boolean> [message]")

    def test_recognizes_close_command_and_validates_arity(self):
        self.assertEqual(analyze_document("close handle\n"), [])
        diagnostics = analyze_document("close\n")
        self.assertEqual(diagnostics[0]["message"], "Usage: close <file_variable>")

    def test_recognizes_import_syntax_and_provides_hover(self):
        self.assertEqual(analyze_document("import helpers as tools\n"), [])
        self.assertEqual(
            analyze_document("import helpers from somewhere\n")[0]["message"],
            "Usage: import <module> [as <namespace>]",
        )

        server = LanguageServer()
        uri = "file:///imports.yl"
        server.documents[uri] = "import helpers\n"
        hover, _ = server.handle({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "textDocument/hover",
            "params": {
                "textDocument": {"uri": uri},
                "position": {"line": 0, "character": 1},
            },
        })
        self.assertIn("loads a local or installed module", hover["result"]["contents"]["value"])

    def test_definition_and_hover_for_variable_function_and_builtin(self):
        server = LanguageServer()
        uri = "file:///sample.yl"
        source = (
            "define var number: int = 1\n"
            "func define identity value\n"
            "    return value\n"
            "endfunc\n"
            "func call identity number\n"
            "text output number\n"
        )
        server.documents[uri] = source

        definition, _ = server.handle({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "textDocument/definition",
            "params": {"textDocument": {"uri": uri}, "position": {"line": 5, "character": 13}},
        })
        self.assertEqual(definition["result"][0]["range"]["start"]["line"], 0)

        function_definition, _ = server.handle({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "textDocument/definition",
            "params": {"textDocument": {"uri": uri}, "position": {"line": 4, "character": 11}},
        })
        self.assertEqual(function_definition["result"][0]["range"]["start"]["line"], 1)

        hover, _ = server.handle({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "textDocument/hover",
            "params": {"textDocument": {"uri": uri}, "position": {"line": 5, "character": 2}},
        })
        self.assertIn("prints a value", hover["result"]["contents"]["value"])

    def test_project_dependency_language_features_resolve_offline(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / "project"
            dependency = root / "widgets"
            project.mkdir()
            dependency.mkdir()
            (dependency / "yuba.json").write_text(
                json.dumps({
                    "name": "widgets",
                    "version": "0.1.0",
                    "entry": "main.yl",
                    "yubalang": "1.3",
                    "dependencies": {},
                }),
                encoding="utf-8",
            )
            (dependency / "main.yl").write_text(
                "func define answer value:int -> int\n"
                "    return value\n"
                "endfunc\n"
                "func private define hidden\n"
                "endfunc\n",
                encoding="utf-8",
            )
            (project / "yuba.json").write_text(
                json.dumps({
                    "name": "app",
                    "version": "0.1.0",
                    "entry": "main.yl",
                    "yubalang": "1.3",
                    "dependencies": {"widgets": {"path": "../widgets"}},
                }),
                encoding="utf-8",
            )
            install(project)
            source = "import widgets as kit\nfunc call kit.answer "
            (project / "main.yl").write_text(source, encoding="utf-8")
            uri = (project / "main.yl").as_uri()
            server = LanguageServer()
            _, published = server.handle({
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": uri, "text": source}},
            })
            self.assertEqual(published[0]["params"]["diagnostics"], [])

            with (
                patch.object(
                    socket, "create_connection",
                    side_effect=AssertionError("LSP attempted network access"),
                ),
                patch.object(
                    socket, "getaddrinfo",
                    side_effect=AssertionError("LSP attempted network access"),
                ),
            ):
                completion, _ = server.handle({
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "textDocument/completion",
                    "params": {
                        "textDocument": {"uri": uri},
                        "position": {
                            "line": 1,
                            "character": len("func call kit."),
                        },
                    },
                })
                self.assertEqual(
                    {item["label"] for item in completion["result"]["items"]},
                    {"answer"},
                )
                signature, _ = server.handle({
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "textDocument/signatureHelp",
                    "params": {
                        "textDocument": {"uri": uri},
                        "position": {
                            "line": 1,
                            "character": len("func call kit.answer "),
                        },
                    },
                })
                self.assertEqual(
                    signature["result"]["signatures"][0]["label"],
                    "answer(value:int) -> int",
                )
                definition, _ = server.handle({
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "textDocument/definition",
                    "params": {
                        "textDocument": {"uri": uri},
                        "position": {
                            "line": 1,
                            "character": len("func call kit.") + 2,
                        },
                    },
                })
                definition_path = _path_from_file_uri(definition["result"][0]["uri"])
                self.assertTrue(
                    definition_path.samefile(dependency / "main.yl"),
                    f"Definition URI resolved to {definition_path}",
                )
                hover, _ = server.handle({
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "textDocument/hover",
                    "params": {
                        "textDocument": {"uri": uri},
                        "position": {
                            "line": 1,
                            "character": len("func call kit.") + 2,
                        },
                    },
                })
                self.assertIn(
                    "Imported function",
                    hover["result"]["contents"]["value"],
                )
                symbols, _ = server.handle({
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "workspace/symbol",
                    "params": {"query": "answer"},
                })
                self.assertEqual(symbols["result"][0]["name"], "answer")
                symbol_path = _path_from_file_uri(
                    symbols["result"][0]["location"]["uri"]
                )
                self.assertTrue(
                    symbol_path.samefile(dependency / "main.yl"),
                    f"Workspace symbol URI resolved to {symbol_path}",
                )

    def test_project_import_resolution_failures_are_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            (project / "yuba.json").write_text(
                json.dumps({
                    "name": "app",
                    "version": "0.1.0",
                    "entry": "main.yl",
                    "yubalang": "1.3",
                    "dependencies": {},
                }),
                encoding="utf-8",
            )
            uri = (project / "main.yl").as_uri()
            _, published = LanguageServer().handle({
                "jsonrpc": "2.0",
                "method": "textDocument/didOpen",
                "params": {
                    "textDocument": {
                        "uri": uri,
                        "text": "import missing_module\n",
                    },
                },
            })
            diagnostic = published[0]["params"]["diagnostics"][0]
            self.assertEqual(diagnostic["code"], "import-resolution")
            self.assertIn("missing_module", diagnostic["message"])

    def test_document_sync_publishes_and_clears_diagnostics(self):
        server = LanguageServer()
        uri = "file:///sample.yl"
        _, published = server.handle({
            "jsonrpc": "2.0",
            "method": "textDocument/didOpen",
            "params": {"textDocument": {"uri": uri, "text": "not_a_command\n"}},
        })
        self.assertEqual(published[0]["params"]["diagnostics"][0]["code"], "unknown-command")

        _, changed = server.handle({
            "jsonrpc": "2.0",
            "method": "textDocument/didChange",
            "params": {
                "textDocument": {"uri": uri, "version": 2},
                "contentChanges": [{"text": "text output \"ok\"\n"}],
            },
        })
        self.assertEqual(changed[0]["params"]["diagnostics"], [])

        _, closed = server.handle({
            "jsonrpc": "2.0",
            "method": "textDocument/didClose",
            "params": {"textDocument": {"uri": uri}},
        })
        self.assertEqual(closed[0]["params"]["diagnostics"], [])
        self.assertNotIn(uri, server.documents)

    def test_stale_document_changes_do_not_replace_newer_text(self):
        server = LanguageServer()
        uri = "file:///versioned.yl"
        server.handle({
            "jsonrpc": "2.0", "method": "textDocument/didOpen",
            "params": {"textDocument": {"uri": uri, "version": 4, "text": "text output 4\n"}},
        })
        _, stale = server.handle({
            "jsonrpc": "2.0", "method": "textDocument/didChange",
            "params": {
                "textDocument": {"uri": uri, "version": 3},
                "contentChanges": [{"text": "unknown\n"}],
            },
        })
        self.assertEqual(stale, [])
        self.assertEqual(server.documents[uri], "text output 4\n")

    def test_workspace_index_resolves_unopened_files_and_invalidates(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            util = root / "util.yl"
            util.write_text(
                "func define remote value:int -> int\n"
                "    return helper(value)\n"
                "endfunc\n"
                "func define unused\n"
                "endfunc\n",
                encoding="utf-8",
            )
            main = root / "main.yl"
            main_text = (
                "func define helper value:int -> int\n"
                "    return value\n"
                "endfunc\n"
                "func call helper 1\n"
                "func call remote 2\n"
            )
            main.write_text(main_text, encoding="utf-8")
            main_uri = main.as_uri()
            util_uri = util.as_uri()
            server = LanguageServer()
            initialized, _ = server.handle({
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"rootUri": root.as_uri()},
            })
            self.assertIn("workspace", initialized["result"]["capabilities"])
            server.handle({
                "jsonrpc": "2.0", "method": "textDocument/didOpen",
                "params": {"textDocument": {"uri": main_uri, "text": main_text}},
            })

            references, _ = server.handle({
                "jsonrpc": "2.0", "id": 2, "method": "textDocument/references",
                "params": {
                    "textDocument": {"uri": main_uri},
                    "position": {"line": 0, "character": 13},
                    "context": {"includeDeclaration": True},
                },
            })
            reference_uris = {
                location["uri"] for location in references["result"]
            }
            self.assertEqual(reference_uris, {main_uri, util_uri})

            rename, _ = server.handle({
                "jsonrpc": "2.0", "id": 3, "method": "textDocument/rename",
                "params": {
                    "textDocument": {"uri": main_uri},
                    "position": {"line": 0, "character": 13},
                    "newName": "helper_two",
                },
            })
            self.assertEqual(len(rename["result"]["changes"][main_uri]), 2)
            self.assertEqual(len(rename["result"]["changes"][util_uri]), 1)

            local_rename, _ = server.handle({
                "jsonrpc": "2.0", "id": 4, "method": "textDocument/rename",
                "params": {
                    "textDocument": {"uri": main_uri},
                    "position": {"line": 0, "character": 19},
                    "newName": "amount",
                },
            })
            self.assertNotIn(util_uri, local_rename["result"]["changes"])

            definition, _ = server.handle({
                "jsonrpc": "2.0", "id": 5, "method": "textDocument/definition",
                "params": {
                    "textDocument": {"uri": main_uri},
                    "position": {"line": 4, "character": 11},
                },
            })
            self.assertEqual(definition["result"][0]["uri"], util_uri)

            symbols, _ = server.handle({
                "jsonrpc": "2.0", "id": 6, "method": "workspace/symbol",
                "params": {"query": "remote"},
            })
            self.assertEqual(symbols["result"][0]["name"], "remote")

            completion, _ = server.handle({
                "jsonrpc": "2.0", "id": 7, "method": "textDocument/completion",
                "params": {
                    "textDocument": {"uri": main_uri},
                    "position": {"line": 0, "character": 0},
                },
            })
            labels = {item["label"] for item in completion["result"]["items"]}
            self.assertIn("unused", labels)

            util.write_text(
                "func define renamed value:int -> int\n"
                "    return value + 1\n"
                "endfunc\n",
                encoding="utf-8",
            )
            server.handle({
                "jsonrpc": "2.0",
                "method": "workspace/didChangeWatchedFiles",
                "params": {"changes": [{"uri": util_uri, "type": 2}]},
            })
            stale, _ = server.handle({
                "jsonrpc": "2.0", "id": 8, "method": "workspace/symbol",
                "params": {"query": "remote"},
            })
            self.assertEqual(
                [symbol for symbol in stale["result"] if symbol["name"] == "remote"],
                [],
            )
            fresh, _ = server.handle({
                "jsonrpc": "2.0", "id": 9, "method": "workspace/symbol",
                "params": {"query": "renamed"},
            })
            self.assertEqual(fresh["result"][0]["name"], "renamed")

    def test_initialize_advertises_test_explorer_and_new_block_syntax(self):
        server = LanguageServer()
        initialized, _ = server.handle({
            "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {},
        })
        explorer = initialized["result"]["capabilities"]["experimental"]["testExplorer"]
        self.assertTrue(explorer["supported"])
        self.assertEqual(explorer["listTests"], "yubalang/listTests")
        self.assertEqual(explorer["runTests"], "yubalang/runTests")

        source = (
            "record define Person name:string\n"
            "record constructor Person name:string\n"
            "    setattr self name name\n"
            "endconstructor\n"
            "record method Person label -> string\n"
            "    return self.name\n"
            "endmethod\n"
            "defer\n"
            "    text output \"done\"\n"
            "enddefer\n"
            "test example\n"
            "    assert true\n"
            "endtest\n"
        )
        self.assertEqual(analyze_document(source), [])
        folding, _ = server.handle({
            "jsonrpc": "2.0", "id": 2, "method": "textDocument/foldingRange",
            "params": {"textDocument": {"uri": "file:///blocks.yl"}},
        })
        self.assertIsInstance(folding["result"], list)

    def test_list_and_run_in_language_tests(self):
        server = LanguageServer()
        uri = "file:///tests.yl"
        source = (
            "test passing\n"
            "    assert true\n"
            "endtest\n"
            "test failing\n"
            "    assert false\n"
            "endtest\n"
        )
        server.handle({
            "jsonrpc": "2.0", "method": "textDocument/didOpen",
            "params": {"textDocument": {"uri": uri, "text": source}},
        })
        listed, _ = server.handle({
            "jsonrpc": "2.0", "id": 1, "method": "yubalang/listTests",
            "params": {"textDocument": {"uri": uri}},
        })
        self.assertEqual(
            [(item["name"], item["line"]) for item in listed["result"]["tests"]],
            [("passing", 1), ("failing", 4)],
        )

        run, _ = server.handle({
            "jsonrpc": "2.0", "id": 2, "method": "yubalang/runTests",
            "params": {"textDocument": {"uri": uri}},
        })
        result = run["result"]
        self.assertEqual(result["counts"], {"PASS": 1, "FAIL": 1, "ERROR": 0})
        statuses = {item["name"]: item["status"] for item in result["tests"]}
        self.assertEqual(statuses, {"passing": "PASS", "failing": "FAIL"})

        filtered, _ = server.handle({
            "jsonrpc": "2.0", "id": 3, "method": "yubalang/runTests",
            "params": {"textDocument": {"uri": uri}, "filter": "pass"},
        })
        self.assertEqual(filtered["result"]["counts"]["PASS"], 1)
        self.assertEqual(len(filtered["result"]["tests"]), 1)

    def test_async_diagnostics_are_deterministically_ordered_and_versioned(self):
        server = LanguageServer()
        uri = (Path(tempfile.gettempdir()) / "async_order.yl").as_uri()
        source = (
            "async func define compute task -> int\n"
            "    text output \"blocking\"\n"
            "    return await task\n"
            "endfunc\n"
            "define var bad: mystery = 1\n"
            "unknown command\n"
            "tex output value\n"
        )
        _, published = server.handle({
            "jsonrpc": "2.0", "method": "textDocument/didOpen",
            "params": {
                "textDocument": {"uri": uri, "version": 7, "text": source},
            },
        })
        diagnostics = published[0]["params"]["diagnostics"]
        self.assertEqual(published[0]["params"]["version"], 7)
        self.assertTrue(diagnostics)
        first = analyze_document(source, strict=True)
        again = analyze_document(source, strict=True)
        self.assertEqual(first, again)
        keys = [
            (
                item["range"]["start"]["line"],
                item["range"]["start"]["character"],
                item["range"]["end"]["line"],
                item["range"]["end"]["character"],
                item.get("severity", 0),
                item.get("code", ""),
                item.get("message", ""),
            )
            for item in first
        ]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(
            [item["range"]["start"]["line"] for item in first],
            sorted(item["range"]["start"]["line"] for item in first),
        )

    def test_large_workspace_indexing_reuses_cache_and_invalidates(self):
        import time

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            count = 150
            for index in range(count):
                (root / f"module_{index:03d}.yl").write_text(
                    f"func define remote_{index:03d} value:int -> int\n"
                    f"    return value + {index}\n"
                    "endfunc\n",
                    encoding="utf-8",
                )
            server = LanguageServer()
            server.handle({
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"rootUri": root.as_uri()},
            })
            original_read_text = Path.read_text
            reads = []

            def counting_read_text(path, *args, **kwargs):
                reads.append(path)
                return original_read_text(path, *args, **kwargs)

            with patch.object(Path, "read_text", counting_read_text):
                started = time.perf_counter()
                first, _ = server.handle({
                    "jsonrpc": "2.0", "id": 2, "method": "workspace/symbol",
                    "params": {"query": "remote_149"},
                })
                first_elapsed = time.perf_counter() - started
                self.assertEqual(first["result"][0]["name"], "remote_149")
                first_reads = len(reads)
                self.assertEqual(first_reads, count)
                self.assertLess(first_elapsed, 10.0)

                reads.clear()
                second, _ = server.handle({
                    "jsonrpc": "2.0", "id": 3, "method": "workspace/symbol",
                    "params": {"query": "remote_149"},
                })
                self.assertEqual(second["result"][0]["name"], "remote_149")
                self.assertEqual(reads, [])

                target = root / "module_149.yl"
                target.write_text(
                    "func define fresh_name value:int -> int\n"
                    "    return value\n"
                    "endfunc\n",
                    encoding="utf-8",
                )
                server.handle({
                    "jsonrpc": "2.0", "method": "workspace/didChangeWatchedFiles",
                    "params": {"changes": [{"uri": target.as_uri(), "type": 2}]},
                })
                reads.clear()
                third, _ = server.handle({
                    "jsonrpc": "2.0", "id": 4, "method": "workspace/symbol",
                    "params": {"query": "fresh_name"},
                })
                self.assertEqual(third["result"][0]["name"], "fresh_name")
                self.assertEqual(
                    [path.resolve() for path in reads], [target.resolve()]
                )

    def test_stdio_protocol_initializes_and_exits(self):
        incoming = io.BytesIO(
            _frame({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            + _frame({"jsonrpc": "2.0", "method": "exit"})
        )
        outgoing = io.BytesIO()

        serve(incoming, outgoing)

        responses = _read_frames(outgoing)
        self.assertEqual(responses[0]["result"]["capabilities"]["textDocumentSync"]["change"], 1)
        self.assertTrue(responses[0]["result"]["capabilities"]["definitionProvider"])

    def test_cli_starts_stdio_server(self):
        incoming = (
            _frame({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            + _frame({"jsonrpc": "2.0", "method": "exit"})
        )
        process = subprocess.run(
            [sys.executable, "YubaLANG.py", "--lsp"],
            input=incoming,
            capture_output=True,
            check=False,
        )

        self.assertEqual(process.returncode, 0, process.stderr.decode("utf-8"))
        self.assertTrue(process.stdout.startswith(b"Content-Length: "))


if __name__ == "__main__":
    unittest.main()
