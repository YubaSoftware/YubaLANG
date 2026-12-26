"""A lightweight stdio Language Server Protocol implementation for YubaLANG."""

import json
import difflib
from pathlib import Path
import re
import sys
from typing import Any, BinaryIO
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from .interpreter import _module_file, _split
from .expressions import parse_expression
from .packages import PackageError, find_project_root
from .runtime import Runtime, TYPES
from .standard_library import is_standard_module
from .typecheck import check_types_detailed
from .type_system import is_known_type, parse_type


_IDENTIFIER = re.compile(r"[A-Za-z_]\w*")
_LEXEME = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|#[^\r\n]*|[A-Za-z_]\w*')
_COMMANDS = {
    "all", "any", "arith", "ascii", "assert", "bool", "break", "bytearray", "bytes",
    "callable", "chr", "close", "compare", "continue", "convert", "define", "dict",
    "enumerate", "ffi", "file", "filter", "format", "func", "getattr", "hasattr", "if",
    "id", "import", "iter", "len", "list", "loop", "map", "next", "open", "ord",
    "range", "record", "repr",
    "return", "reversed", "set", "setattr", "slice", "sorted", "text",
    "throw", "try", "catch", "finally", "endtry", "tuple", "type", "vars",
    "error", "async", "spawn", "cancel", "channel", "task", "deadline",
    "select", "timeout",
    "wait", "zip", "enum", "match", "case", "endmatch",
    "defer", "enddefer", "endmethod", "endconstructor", "endtest",
    "test", "expect",
}
_ARITY: dict[str, tuple[int, ...]] = {
    "all": (3,), "any": (3,), "ascii": (3,), "bool": (3,),
    "bytearray": (3,), "bytes": (3,), "callable": (3,), "chr": (3,),
    "convert": (3, 4), "enumerate": (3, 4),
    "filter": (4,), "format": (3, 4), "getattr": (4,), "hasattr": (4,),
    "id": (3,), "import": (2, 4),
    "iter": (3,), "len": (3,), "map": (4,), "next": (3, 4),
    "ord": (3,), "range": (3, 4, 5), "repr": (3,), "reversed": (3,),
    "setattr": (4,), "slice": (5, 6), "sorted": (3, 4), "type": (3,),
    "vars": (1,), "wait": (2,),
    "spawn": (4,), "cancel": (2, 3, 5), "channel": (3, 4, 5),
    "task": (6,),     "deadline": (5,), "timeout": (5,), "select": (5,),
}
_HOVER: dict[str, str] = {
    "define": (
        "**`define var <name>: <type> = <value>`** declares a variable; "
        "**`define const <name>: <type> = <value>`** declares an immutable one."
    ),
    "assert": "**`assert <boolean> [message]`** raises a source-located error when false.",
    "close": "**`close <file_variable>`** closes an open file.",
    "record": (
        "**`record define <name> <field>:<type>...`** defines a record; "
        "**`record create <type> <variable> <values>...`** constructs one."
    ),
    "convert": "**`convert <variable> to <type>`** changes a variable's value and type.",
    "arith": "**`arith <operation> <value> [value]`** performs arithmetic and prints the result.",
    "compare": "**`compare <left> <operator> <right> <bool_variable>`** stores a comparison.",
    "dict": (
        "**`dict set <variable> <key> <value>`** or "
        "**`dict get <variable> <key> <destination>`** accesses a dictionary."
    ),
    "list": (
        "**`list append <variable> <value>`**, "
        "**`list get <variable> <index> <destination>`**, and "
        "**`list len <variable> <destination>`** operate on lists."
    ),
    "set": (
        "**`set add <variable> <value>`** and "
        "**`set remove <variable> <value>`** modify a set."
    ),
    "tuple": "**`tuple get <variable> <index> <destination>`** reads a tuple value.",
    "text": (
        "**`text output <value>`** prints a value; "
        "**`text input <string_variable>`** reads a line."
    ),
    "input": "**`text input <string_variable>`** reads a line into a string variable.",
    "output": "**`text output <value>`** prints a value.",
    "func": (
        "**`func define <name> [parameters] ... endfunc`** defines a public function; "
        "`func private define <name> ... endfunc` defines a module-private one. "
        "use `func call` to call it."
    ),
    "async": (
        "**`async func define <name> [parameters] ... endfunc`** defines an "
        "eager async function. Use `await` inside another async function."
    ),
    "await": (
        "**`await <task>`** resolves a task value or re-raises its error. It is "
        "valid only inside an async function and is a cancellation point."
    ),
    "spawn": "**`spawn <function> [arguments] -> <destination>`** creates a task.",
    "cancel": "**`cancel <task-or-token>`** requests cancellation.",
    "channel": "**`channel create bounded|unbounded ...`** creates a channel.",
    "task": "**`task group create|spawn|wait|cancel ...`** manages structured tasks.",
    "deadline": "**`deadline create <seconds> -> <destination>`** creates a deadline.",
    "timeout": "**`timeout create <seconds> -> <destination>`** creates a timeout.",
    "select": "**`select channel <channel> ... -> <destination>`** selects a ready event.",
    "import": (
        "**`import <module> [as <namespace>]`** loads a local or installed "
        "module; call its functions with `func call namespace.function`."
    ),
    "if": "**`if <condition>`** starts a conditional block. Close it with `endif`.",
    "elseif": "**`elseif <condition>`** adds a conditional branch.",
    "else": "**`else`** adds the fallback branch to an `if` block.",
    "endif": "**`endif`** closes an `if` block.",
    "loop": (
        "**`loop for <count>`**, **`loop for <target> in <iterable>`**, or "
        "**`loop while <condition>`** starts a loop. Close it with `endloop`."
    ),
    "endloop": "**`endloop`** closes a loop.",
    "return": "**`return [value]`** exits the current function.",
    "break": "**`break`** exits the current loop.",
    "continue": "**`continue`** advances to the next loop iteration.",
    "endfunc": "**`endfunc`** closes a function definition.",
    "append": "**`list append <variable> <value>`** adds a value to the end of a list.",
    "get": "**`list get <variable> <index> <destination>`** reads a collection value.",
    "add": "**`set add <variable> <value>`** adds a value to a set.",
    "remove": "**`set remove <variable> <value>`** removes a value from a set.",
    "all": (
        "**`all <collection> <bool_destination>`** tests whether every "
        "collection value is truthy."
    ),
    "any": (
        "**`any <collection> <bool_destination>`** tests whether any "
        "collection value is truthy."
    ),
    "bool": "**`bool <value> <bool_destination>`** converts a value to boolean.",
    "bytearray": (
        "**`bytearray <value> <destination>`** converts a value to bytes in "
        "a mutable byte array."
    ),
    "bytes": "**`bytes <value> <destination>`** converts a value to bytes.",
    "callable": "**`callable <name> <bool_destination>`** checks whether a function exists.",
    "chr": "**`chr <integer> <string_destination>`** converts a code point to a character.",
    "enumerate": (
        "**`enumerate <iterable> <list_destination> [start]`** creates "
        "index/value pairs."
    ),
    "filter": (
        "**`filter <function> <iterable> <list_destination>`** keeps values "
        "accepted by a function."
    ),
    "format": "**`format <value> <format_spec> <string_destination>`** formats a value.",
    "ffi": (
        "**`ffi call <library> <symbol> <return-type> [<argument-type> <value> ...] "
        "[varargs <type> <value> ...] [-> <destination>] [calling=cdecl] "
        "[error <kind> <comparison> <code>] "
        "[error errno <kind> <comparison> <code>]`** "
        "calls a local C ABI function using FFI v2 descriptors: scalars, "
        "`cstring`, `ptr<T>`, `borrow<ptr<T>>`/`mut<ptr<T>>`/`owned<ptr<T>>`, "
        "`out<T>`, `array<T,N>`, `struct<RecordName>`, and `callback<ret(args)>`. "
        "`out<cstring>` writes a decoded string, `out<ptr<T>>` writes a pointer "
        "handle, and `varargs` accepts explicit C variadic argument types. "
        "**`ffi abi <library> <symbol> <return-type> [<argument-type> ...] "
        "[varargs] [-> <dict-destination>] [calling=cdecl]`** validates a native "
        "signature against the host platform and records struct layouts."
    ),
    "getattr": "**`getattr <variable> <attribute> <destination>`** reads an attribute.",
    "hasattr": "**`hasattr <variable> <attribute> <bool_destination>`** checks an attribute.",
    "id": "**`id <variable> <integer_destination>`** returns the identity of a value.",
    "iter": "**`iter <iterable> <iterator_destination>`** creates an iterator.",
    "len": "**`len <variable> <integer_destination>`** stores the length of a value.",
    "map": "**`map <function> <iterable> <list_destination>`** applies a function to each value.",
    "next": "**`next <iterator> <destination> [default]`** gets the next iterator value.",
    "open": "**`open <path> <mode> <file_variable>`** opens a file and stores its handle.",
    "ord": "**`ord <character> <integer_destination>`** converts a character to its code point.",
    "range": "**`range <stop> <list_destination>`** creates a list of integers.",
    "repr": "**`repr <value> <string_destination>`** stores the representation of a value.",
    "reversed": "**`reversed <iterable> <list_destination>`** stores values in reverse order.",
    "slice": (
        "**`slice <sequence> <start> <stop> <destination> [step]`** selects "
        "a sequence slice; start is included and stop is excluded."
    ),
    "sorted": "**`sorted <iterable> <list_destination> [reverse]`** sorts an iterable.",
    "type": (
        "**`type <variable> <string_destination>`** stores the declared type; "
        "**`type define <name> = <type>`** declares a type alias."
    ),
    "enum": (
        "**`enum define <name> <variant>...`** defines an enum; "
        "**`enum create <type>.<variant> <variable> [values]`** constructs a "
        "value, and **`enum value <type>.<variant> <variable>`** constructs a "
        "fieldless value."
    ),
    "match": (
        "**`match <expression>`** starts pattern dispatch. Add `case` branches "
        "or `else`, then close with `endmatch`."
    ),
    "case": (
        "**`case <pattern>`** adds a match branch; patterns support literals, "
        "tuples, type names, bindings, and enum variants."
    ),
    "endmatch": "**`endmatch`** closes a `match` block.",
    "vars": "**`vars`** prints active variables and functions.",
    "wait": "**`wait <seconds>`** pauses execution.",
    "zip": "**`zip <iterable1> <iterable2> [...] <list_destination>`** combines iterables.",
    "abs": "**`arith abs <value>`** returns the absolute value.",
    "bin": "**`arith bin <integer>`** prints the binary representation.",
    "divmod": "**`arith divmod <left> <right>`** returns the quotient and remainder.",
    "hex": "**`arith hex <integer>`** prints the hexadecimal representation.",
    "max": "**`arith max <collection>`** returns the largest value.",
    "min": "**`arith min <collection>`** returns the smallest value.",
    "oct": "**`arith oct <integer>`** prints the octal representation.",
    "pow": "**`arith pow <base> <exponent>`** raises a value to a power.",
    "round": "**`arith round <value>`** rounds a number.",
    "sum": "**`arith sum <collection>`** totals a collection.",
}
for _type_name in TYPES:
    _HOVER[_type_name] = (
        _HOVER.get(_type_name, "")
        + f"\n\nYubaLANG **`{_type_name}`** type."
    ).strip()


def _utf16_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _character_offset(text: str, utf16_column: int) -> int:
    units = 0
    for offset, character in enumerate(text):
        next_units = units + (2 if ord(character) > 0xFFFF else 1)
        if next_units > utf16_column:
            return offset
        units = next_units
    return len(text)


def _position(line: int, column: int) -> dict[str, int]:
    return {"line": line, "character": column}


def _function_definition(parts: list[str]) -> tuple[str, list[str]] | None:
    if len(parts) >= 3 and parts[:2] == ["func", "define"]:
        return parts[2], parts[3:]
    if len(parts) >= 4 and parts[:3] == ["func", "private", "define"]:
        return parts[3], parts[4:]
    if len(parts) >= 4 and parts[:3] == ["async", "func", "define"]:
        return parts[3], parts[4:]
    if len(parts) >= 5 and parts[:4] == ["async", "func", "private", "define"]:
        return parts[4], parts[5:]
    return None


def _diagnostic(
    line_number: int,
    line: str,
    message: str,
    code: str,
    severity: int = 1,
) -> dict[str, Any]:
    return {
        "range": {
            "start": _position(line_number, 0),
            "end": _position(line_number, _utf16_length(line)),
        },
        "severity": severity,
        "code": code,
        "source": "YubaLANG",
        "message": message,
    }


def _diagnostic_sort_key(item: dict[str, Any]) -> tuple[Any, ...]:
    start = item.get("range", {}).get("start", {})
    end = item.get("range", {}).get("end", {})
    return (
        start.get("line", 0),
        start.get("character", 0),
        end.get("line", 0),
        end.get("character", 0),
        item.get("severity", 0),
        item.get("code", ""),
        item.get("message", ""),
    )


def analyze_document(source: str, strict: bool = False) -> list[dict[str, Any]]:
    """Return static syntax diagnostics without executing the document."""
    lines = source.splitlines()
    diagnostics: list[dict[str, Any]] = []
    blocks: list[tuple[str, int]] = []
    record_types: set[str] = set()

    # Discover record names first so forward references resolve consistently.
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            parts = _split(line)
        except SyntaxError:
            continue
        if (
            len(parts) >= 3 and parts[:2] == ["record", "define"]
            and _IDENTIFIER.fullmatch(parts[2])
        ):
            record_types.add(parts[2])
        elif (
            len(parts) >= 3 and parts[:2] == ["enum", "define"]
            and _IDENTIFIER.fullmatch(parts[2])
        ):
            record_types.add(parts[2])
        elif (
            len(parts) >= 5 and parts[1] in ("define", "alias")
            and parts[0] == "type" and "=" in parts[2:]
            and _IDENTIFIER.fullmatch(parts[2])
        ):
            record_types.add(parts[2])

    for line_number, raw_line in enumerate(lines):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            parts = _split(line)
        except SyntaxError as error:
            diagnostics.append(_diagnostic(line_number, raw_line, str(error), "invalid-quoting"))
            continue
        if not parts:
            continue

        command = parts[0]
        if command == "async":
            if len(parts) < 2 or parts[1] != "func":
                diagnostics.append(
                    _diagnostic(
                        line_number,
                        raw_line,
                        "Usage: async func define <name> [parameters]",
                        "invalid-syntax",
                    )
                )
                continue
            parts = parts[1:]
            command = "func"
        error: str | None = None
        code = "invalid-syntax"
        if command == "try":
            if len(parts) != 1:
                error = "Usage: try"
            else:
                blocks.append(("try", line_number))
        elif command in ("catch", "finally"):
            if not blocks or blocks[-1][0] != "try":
                error = f"Unexpected '{command}' without an open try block."
            elif command == "catch" and (
                len(parts) not in (1, 2, 4)
                or (len(parts) == 2 and not _IDENTIFIER.fullmatch(parts[1]))
                or (
                    len(parts) == 4
                    and (
                        parts[2] != "as"
                        or not _IDENTIFIER.fullmatch(parts[1])
                        or not _IDENTIFIER.fullmatch(parts[3])
                    )
                )
            ):
                error = "Usage: catch [exception_variable] or catch <kind> as <variable>"
            elif command == "finally" and len(parts) != 1:
                error = "Usage: finally"
        elif command == "throw" and len(parts) != 2:
            error = "Usage: throw <value>"
        elif command == "defer":
            if len(parts) == 1:
                blocks.append(("defer", line_number))
            elif len(parts) != 3 or parts[1] != "close":
                error = "Usage: defer [close <resource-variable>]"
        elif command == "test":
            if len(parts) < 2:
                error = "Usage: test <name>"
            else:
                blocks.append(("test", line_number))
        elif command == "error" and len(parts) not in (4, 5):
            error = (
                "Usage: error <kind> <message> <dict_destination> [cause]"
            )
        elif command == "if":
            if len(parts) < 2:
                error = "Usage: if <condition>"
            else:
                try:
                    parse_expression(" ".join(parts[1:]))
                except SyntaxError as expression_error:
                    error = str(expression_error)
                else:
                    blocks.append(("if", line_number))
        elif command == "func":
            definition = _function_definition(parts)
            if definition is not None:
                function_name, declarations = definition
                if "->" in declarations:
                    declarations = declarations[:declarations.index("->")]
                variadic = [declaration for declaration in declarations if declaration.startswith("*")]
                parameter_names = [
                    declaration[1:] if declaration.startswith("*")
                    else declaration.split("=", 1)[0]
                    for declaration in declarations
                ]
                parameter_names = [
                    parameter.partition(":")[0]
                    for parameter in parameter_names
                ]
                defaults_started = False
                invalid_defaults = False
                for declaration_index, declaration in enumerate(declarations):
                    if declaration.startswith("*"):
                        if (
                            len(variadic) != 1
                            or declaration_index != len(declarations) - 1
                        ):
                            invalid_defaults = True
                        continue
                    parameter, separator, default_value = declaration.partition("=")
                    if separator:
                        defaults_started = True
                        invalid_defaults = invalid_defaults or not default_value
                    elif defaults_started:
                        invalid_defaults = True
                if (
                    not _IDENTIFIER.fullmatch(function_name)
                    or not all(_IDENTIFIER.fullmatch(name) for name in parameter_names)
                    or len(set(parameter_names)) != len(parameter_names)
                ):
                    error = "Function name and parameters must be unique identifiers."
                elif invalid_defaults:
                    error = (
                        "Function defaults must use name=value syntax, required "
                        "parameters must come first, and *name must be final."
                    )
                else:
                    blocks.append(("func", line_number))
            elif len(parts) < 3 or parts[1] != "call":
                error = "Usage: func define <name> [parameters] or func call <name> [arguments]"
        elif command == "loop":
            if len(parts) < 3 or parts[1] not in ("for", "while"):
                error = "Usage: loop for <count> or loop while <condition>"
            else:
                blocks.append(("loop", line_number))
                if parts[1] == "while":
                    try:
                        parse_expression(" ".join(parts[2:]))
                    except SyntaxError as expression_error:
                        error = str(expression_error)
        elif command == "match":
            if len(parts) < 2:
                error = "Usage: match <value>"
            else:
                try:
                    parse_expression(" ".join(parts[1:]))
                except SyntaxError as expression_error:
                    error = str(expression_error)
                else:
                    blocks.append(("match", line_number))
        elif command == "case":
            if not blocks or blocks[-1][0] != "match":
                error = "Unexpected 'case' without an open match block."
            elif len(parts) < 2:
                error = "Usage: case <pattern>"
        elif command == "endmatch":
            if len(parts) != 1:
                error = "'endmatch' does not take arguments."
            elif not blocks or blocks[-1][0] != "match":
                error = "Unexpected 'endmatch' without an open match block."
            else:
                blocks.pop()
        elif command in (
            "elseif", "else", "endif", "endfunc", "endloop", "endtry",
            "enddefer", "endmethod", "endconstructor", "endtest",
        ):
            if command == "else" and blocks and blocks[-1][0] == "match":
                if len(parts) != 1:
                    error = "'else' does not take arguments."
            else:
                expected = {
                    "elseif": "if", "else": "if", "endif": "if",
                    "endfunc": "func", "endloop": "loop", "endtry": "try",
                    "enddefer": "defer", "endmethod": "method",
                    "endconstructor": "constructor", "endtest": "test",
                }[command]
                if len(parts) != 1 and command != "elseif":
                    error = f"'{command}' does not take arguments."
                elif command == "elseif" and len(parts) < 2:
                    error = "Usage: elseif <condition>"
                elif command == "elseif":
                    try:
                        parse_expression(" ".join(parts[1:]))
                    except SyntaxError as expression_error:
                        error = str(expression_error)
                elif not blocks or blocks[-1][0] != expected:
                    error = f"Unexpected '{command}' without an open {expected} block."
                elif command in (
                    "endif", "endfunc", "endloop", "endtry",
                    "enddefer", "endmethod", "endconstructor", "endtest",
                ):
                    blocks.pop()
        elif command not in _COMMANDS:
            code = "unknown-command"
            error = f"Unknown command: {command}"
        elif command == "define":
            equal_index = next(
                (index for index in range(2, len(parts)) if parts[index] == "="),
                -1,
            )
            declaration = (
                " ".join(parts[2:equal_index]) if equal_index >= 3 else ""
            )
            target_source, _, type_source = declaration.partition(":")
            target_source, type_source = (
                target_source.strip(), type_source.strip()
            )
            if (
                len(parts) < 4 or parts[1] not in ("var", "const")
                or equal_index < 3 or not target_source or not type_source
            ):
                error = (
                    "Usage: define var|const <name>: <type> = <value>"
                )
            elif (
                not any(character in target_source for character in "([,")
                and not _IDENTIFIER.fullmatch(target_source)
            ):
                error = "Variable name must be an identifier."
            else:
                try:
                    value_type = parse_type(type_source)
                except ValueError:
                    value_type = None
                if value_type is None or not is_known_type(
                    value_type, set(record_types)
                ):
                    code = "unknown-type"
                    error = f"Unknown type: {type_source}"
        elif command == "compare":
            if len(parts) < 4:
                error = "Usage: compare <expression> <bool_variable>"
            else:
                try:
                    parse_expression(" ".join(parts[1:-1]))
                except SyntaxError as expression_error:
                    error = str(expression_error)
        elif command == "set" and len(parts) >= 2 and parts[1] not in ("add", "remove"):
            operators = (
                "=", "+=", "-=", "*=", "/=", "//=", "%=", "**=",
                "&=", "|=", "^=", "<<=", ">>=",
            )
            operator_index = next(
                (index for index in range(1, len(parts)) if parts[index] in operators),
                -1,
            )
            target_source = (
                " ".join(parts[1:operator_index]) if operator_index >= 2 else ""
            )
            if operator_index < 0 or not target_source:
                error = "Usage: set <name> = <expression>"
            elif (
                not any(character in target_source for character in "([,")
                and not _IDENTIFIER.fullmatch(target_source)
            ):
                error = "Assignment target must be an identifier."
            else:
                try:
                    parse_expression(" ".join(parts[operator_index + 1:]))
                except SyntaxError as expression_error:
                    error = str(expression_error)
        elif command == "assert" and len(parts) not in (2, 3):
            error = "Usage: assert <boolean> [message]"
        elif command == "close" and len(parts) != 2:
            error = "Usage: close <file_variable>"
        elif command == "file":
            if len(parts) < 3:
                error = "Usage: file <operation> <file_variable> [arguments]"
            elif parts[1] == "read" and len(parts) not in (4, 5):
                error = "Usage: file read <file_variable> [count] <destination>"
            elif parts[1] == "write" and len(parts) != 4:
                error = "Usage: file write <file_variable> <value>"
            elif parts[1] in ("readline", "readlines", "tell") and len(parts) != 4:
                error = f"Usage: file {parts[1]} <file_variable> <destination>"
            elif parts[1] == "writelines" and len(parts) != 4:
                error = "Usage: file writelines <file_variable> <list>"
            elif parts[1] == "seek" and len(parts) not in (4, 5):
                error = "Usage: file seek <file_variable> <offset> [whence]"
            elif parts[1] == "flush" and len(parts) != 3:
                error = "Usage: file flush <file_variable>"
            elif parts[1] == "truncate" and len(parts) not in (3, 4):
                error = "Usage: file truncate <file_variable> [size]"
            elif parts[1] not in (
                "read", "write", "readline", "readlines", "writelines",
                "seek", "tell", "flush", "truncate",
            ):
                error = "Invalid file operation or arguments."
        elif command == "record":
            if len(parts) < 3 or parts[1] not in (
                "define", "create", "method", "constructor"
            ):
                error = (
                    "Usage: record define <name> <field>:<type>[=<default>]... or "
                    "record create <type> <variable> <field-value>..."
                )
            elif parts[1] in ("method", "constructor"):
                if parts[1] == "method" and len(parts) < 4:
                    error = "Usage: record method <Type> <name> [parameters]"
                elif parts[1] == "constructor" and len(parts) < 4:
                    error = "Usage: record constructor <Type> [parameters]"
                elif parts[2] not in record_types:
                    error = f"Unknown record type: {parts[2]}"
                else:
                    blocks.append((parts[1], line_number))
            elif parts[1] == "define" and len(parts) < 4:
                error = "A record must define at least one field."
            elif parts[1] == "define":
                for declaration in parts[3:]:
                    if declaration in ("const", "mutable"):
                        continue
                    field_name, separator, type_source = declaration.partition(":")
                    type_source = type_source.partition("=")[0]
                    if (
                        not separator or not _IDENTIFIER.fullmatch(field_name)
                        or not type_source
                    ):
                        error = (
                            "Record fields must use "
                            "<field>:<type>[=<default>] syntax."
                        )
                        break
                    try:
                        field_type = parse_type(type_source)
                    except ValueError:
                        field_type = None
                    if field_type is None or not is_known_type(
                        field_type, set(record_types)
                    ):
                        code = "unknown-type"
                        error = f"Unknown type: {type_source}"
                        break
            elif parts[1] == "create" and len(parts) < 4:
                error = "Usage: record create <type> <variable> <field-value>..."
            elif parts[1] == "create" and parts[2] not in record_types:
                error = f"Unknown record type: {parts[2]}"
        elif command == "type" and len(parts) >= 2 and parts[1] in ("define", "alias"):
            equal_index = next(
                (index for index in range(2, len(parts)) if parts[index] == "="),
                -1,
            )
            if len(parts) < 5 or equal_index < 3:
                error = "Usage: type define <name> = <type>"
            elif not _IDENTIFIER.fullmatch(parts[2]):
                error = "Type alias name must be an identifier."
            else:
                type_source = " ".join(parts[equal_index + 1:])
                try:
                    alias_type = parse_type(type_source)
                except ValueError:
                    alias_type = None
                if alias_type is None or not is_known_type(
                    alias_type, set(record_types)
                ):
                    code = "unknown-type"
                    error = f"Unknown type: {type_source}"
        elif command == "enum":
            if len(parts) < 3 or parts[1] not in ("define", "create", "value"):
                error = (
                    "Usage: enum define <name> <variant>... or "
                    "enum create <type>.<variant> <variable> [values]"
                )
            elif parts[1] == "define" and len(parts) < 4:
                error = "An enum must declare at least one variant."
            elif parts[1] in ("create", "value") and (
                len(parts) < 4 or "." not in parts[2]
            ):
                error = "Usage: enum create <type>.<variant> <variable> [values]"
        elif command in _ARITY and len(parts) not in _ARITY[command]:
            error = f"Invalid {command} command or arguments."
        elif command == "import" and len(parts) == 4 and parts[2] != "as":
            error = "Usage: import <module> [as <namespace>]"
        elif command == "convert" and len(parts) == 4 and parts[2] != "to":
            error = "Usage: convert <variable> to <type>"
        elif command == "convert" and parts[-1] not in TYPES:
            code = "unknown-type"
            error = f"Unknown type: {parts[-1]}"
        elif command == "arith" and len(parts) not in (3, 4):
            error = "Usage: arith <operation> <value> [value]"
        elif command == "text":
            if len(parts) < 3 or parts[1] not in ("input", "output"):
                error = "Usage: text output <value> or text input <string_variable>"
            elif parts[1] == "input" and len(parts) != 3:
                error = "Usage: text input <string_variable>"
        elif command == "open" and len(parts) != 4:
            error = "Usage: open <path> <mode> <file_variable>"
        elif command in ("list", "dict", "set", "tuple"):
            operation_lengths = {
                "list": {"append": (4,), "get": (5,), "len": (4,)},
                "dict": {"get": (5,), "set": (5,)},
                "set": {"add": (4,), "remove": (4,)},
                "tuple": {"get": (5,)},
            }
            if len(parts) < 2 or len(parts) not in operation_lengths[command].get(parts[1], ()):
                error = f"Invalid {command} operation or arguments."

        if error is not None:
            diagnostics.append(_diagnostic(line_number, raw_line, error, code))

    for block, line_number in blocks:
        diagnostics.append(
            _diagnostic(
                line_number, lines[line_number],
                f"Missing closing command for {block} block.", "unclosed-block",
            )
        )
    for diagnostic in check_types_detailed(lines, strict):
        severity = 2 if diagnostic.severity == "warning" else 1
        diagnostics.append(
            _diagnostic(
                diagnostic.line,
                lines[diagnostic.line],
                diagnostic.message,
                diagnostic.code,
                severity,
            )
        )
    diagnostics.sort(key=_diagnostic_sort_key)
    return diagnostics


def _identifier_positions(line: str) -> list[tuple[str, int]]:
    result = []
    for match in _LEXEME.finditer(line):
        value = match.group()
        if value.startswith("#") or value.startswith(("'", '"')):
            continue
        result.append((value, _utf16_length(line[:match.start()])))
    return result


def _symbols(source: str) -> dict[str, dict[str, int]]:
    definitions: dict[str, dict[str, int]] = {}
    for line_number, line in enumerate(source.splitlines()):
        try:
            parts = _split(line.strip())
        except SyntaxError:
            continue
        identifiers = _identifier_positions(line)
        name: str | None = None
        if len(parts) >= 3 and parts[:2] == ["define", "var"]:
            name = parts[2].removesuffix(":")
        definition = _function_definition(parts)
        if definition is not None:
            name = definition[0]
        if name:
            location = next(((word, column) for word, column in identifiers if word == name), None)
            if location:
                definitions.setdefault(name, {"line": line_number, "character": location[1]})
        if definition is not None:
            declarations = definition[1]
            if "->" in declarations:
                declarations = declarations[:declarations.index("->")]
            for parameter in declarations:
                parameter = parameter.lstrip("*").split("=", 1)[0].partition(":")[0]
                location = next(
                    ((word, column) for word, column in identifiers if word == parameter), None
                )
                if location:
                    definitions.setdefault(
                        parameter, {"line": line_number, "character": location[1]}
                    )
    return definitions


def _function_signatures(source: str) -> dict[str, tuple[list[str], str | None]]:
    signatures = {}
    for line in source.splitlines():
        try:
            parts = _split(line.strip())
        except SyntaxError:
            continue
        definition = _function_definition(parts)
        if definition is not None:
            function_name, declarations = definition
            return_type = None
            if "->" in declarations:
                return_index = declarations.index("->")
                return_type = " ".join(declarations[return_index + 1:])
                declarations = declarations[:return_index]
            signatures[function_name] = (declarations, return_type)
    return signatures


def _document_symbols(source: str, uri: str) -> list[dict[str, Any]]:
    result = []
    for line_number, line in enumerate(source.splitlines()):
        try:
            parts = _split(line.strip())
        except SyntaxError:
            continue
        definition = _function_definition(parts)
        is_variable = len(parts) >= 3 and parts[:2] == ["define", "var"]
        is_record = len(parts) >= 3 and parts[:2] == ["record", "define"]
        if is_variable or is_record or definition is not None:
            name = (
                parts[2].removesuffix(":") if is_variable
                else definition[0] if definition is not None
                else parts[2]
            )
            token = next(
                ((word, column) for word, column in _identifier_positions(line) if word == name),
                None,
            )
            if token is None:
                continue
            kind = 13 if is_variable else 12 if definition is not None else 23
            result.append({
                "name": name,
                "kind": kind,
                "detail": (
                    "Variable" if kind == 13 else
                    "Function" if kind == 12 else "Record"
                ),
                "uri": uri,
                "range": _range(line_number, 0, _utf16_length(line)),
                "selectionRange": _range(
                    line_number, token[1], token[1] + _utf16_length(name)
                ),
            })
    return result


def _references(
    documents: dict[str, str],
    name: str,
    include_declaration: bool,
) -> list[dict[str, Any]]:
    locations = []
    definitions = {
        uri: _symbols(source).get(name)
        for uri, source in documents.items()
    }
    for uri, source in documents.items():
        for line_number, line in enumerate(source.splitlines()):
            for word, start in _identifier_positions(line):
                if word != name:
                    continue
                definition = definitions[uri]
                if (
                    not include_declaration and definition is not None
                    and definition["line"] == line_number
                    and definition["character"] == start
                ):
                    continue
                locations.append({
                    "uri": uri,
                    "range": _range(line_number, start, start + _utf16_length(name)),
                })
    return locations


def _word_at(source: str, line_number: int, utf16_column: int) -> tuple[str, int, int] | None:
    lines = source.splitlines()
    if line_number < 0 or line_number >= len(lines):
        return None
    line = lines[line_number]
    column = _character_offset(line, utf16_column)
    for word, start in _identifier_positions(line):
        start_character = _character_offset(line, start)
        end = start + _utf16_length(word)
        if start_character <= column <= _character_offset(line, end):
            return word, start, end
    return None


def _text_in_range(
    source: str,
    start: dict[str, int],
    end: dict[str, int],
) -> str:
    lines = source.splitlines()
    start_line = max(0, min(start.get("line", 0), len(lines) - 1)) if lines else 0
    end_line = max(0, min(end.get("line", start_line), len(lines) - 1)) if lines else 0
    if not lines:
        return ""
    if start_line == end_line:
        line = lines[start_line]
        return line[
            _character_offset(line, start.get("character", 0)):
            _character_offset(line, end.get("character", len(line)))
        ]
    parts = [
        lines[start_line][
            _character_offset(lines[start_line], start.get("character", 0)):
        ]
    ]
    parts.extend(lines[start_line + 1:end_line])
    last = lines[end_line]
    parts.append(last[:_character_offset(last, end.get("character", len(last)))])
    return "\n".join(parts)


def _document_range(source: str) -> dict[str, dict[str, int]]:
    lines = source.splitlines()
    if not lines:
        return _range(0, 0, 0)
    return {
        "start": _position(0, 0),
        "end": _position(len(lines) - 1, _utf16_length(lines[-1])),
    }


def _span_range(
    start_line: int,
    start_column: int,
    end_line: int,
    end_column: int,
) -> dict[str, dict[str, int]]:
    return {
        "start": _position(start_line, start_column),
        "end": _position(end_line, end_column),
    }


def _range(line: int, start: int, end: int) -> dict[str, dict[str, int]]:
    return {"start": _position(line, start), "end": _position(line, end)}


def _apply_change(source: str, change: dict[str, Any]) -> str:
    if "range" not in change:
        return change["text"]
    lines = source.splitlines(keepends=True)
    start = change["range"]["start"]
    end = change["range"]["end"]
    if (
        start["line"] < 0 or end["line"] < 0
        or start["line"] >= len(lines) or end["line"] >= len(lines)
        or (start["line"], start["character"]) > (end["line"], end["character"])
    ):
        raise ValueError("Text document change range is outside the document.")

    def offset(position: dict[str, int]) -> int:
        return sum(len(part) for part in lines[:position["line"]]) + _character_offset(
            lines[position["line"]].rstrip("\r\n"), position["character"]
        )

    start_offset, end_offset = offset(start), offset(end)
    return source[:start_offset] + change["text"] + source[end_offset:]


def _file_path(uri: str) -> Path | None:
    parsed = urlparse(uri)
    if parsed.scheme != "file":
        return None
    return Path(url2pathname(unquote(parsed.path)))


def _public_function_symbols(source: str) -> dict[str, dict[str, int]]:
    result: dict[str, dict[str, int]] = {}
    for line_number, line in enumerate(source.splitlines()):
        try:
            parts = _split(line.strip())
        except SyntaxError:
            continue
        if parts[:3] == ["func", "private", "define"]:
            continue
        definition = _function_definition(parts)
        if definition is None:
            continue
        name = definition[0]
        location = next(
            (
                (word, character)
                for word, character in _identifier_positions(line)
                if word == name
            ),
            None,
        )
        if location is not None:
            result[name] = {"line": line_number, "character": location[1]}
    return result


def _qualified_alias(
    source: str, line_number: int, character: int
) -> str | None:
    lines = source.splitlines()
    if not 0 <= line_number < len(lines):
        return None
    prefix = lines[line_number][:_character_offset(lines[line_number], character)]
    match = re.search(r"\b([A-Za-z_]\w*)\.[A-Za-z_]\w*$", prefix)
    return match.group(1) if match is not None else None


def _project_modules(
    uri: str, source: str
) -> tuple[dict[str, tuple[Path, str]], list[dict[str, Any]]]:
    document_path = _file_path(uri)
    if document_path is None:
        return {}, []
    project_root = find_project_root(document_path)
    if project_root is None:
        return {}, []

    runtime = Runtime(project_root=project_root)
    modules: dict[str, tuple[Path, str]] = {}
    diagnostics = []
    for line_number, line in enumerate(source.splitlines()):
        try:
            parts = _split(line.strip())
        except SyntaxError:
            continue
        if (
            len(parts) not in (2, 4)
            or parts[0] != "import"
            or (len(parts) == 4 and parts[2] != "as")
            or not all(part.isidentifier() for part in parts[1].split("."))
        ):
            continue
        module_name = parts[1]
        if is_standard_module(module_name):
            continue
        alias = parts[3] if len(parts) == 4 else module_name.split(".")[-1]
        try:
            module_path = _module_file(module_name, runtime, str(document_path))
            module_source = module_path.read_text(encoding="utf-8-sig")
        except (PackageError, OSError, UnicodeError, ValueError) as error:
            diagnostics.append(
                _diagnostic(
                    line_number,
                    line,
                    f"Cannot resolve import '{module_name}': {error}",
                    "import-resolution",
                )
            )
            continue
        previous = modules.get(alias)
        if previous is not None and previous[0] != module_path:
            diagnostics.append(
                _diagnostic(
                    line_number,
                    line,
                    f"Import namespace '{alias}' refers to more than one module.",
                    "import-resolution",
                )
            )
            continue
        modules[alias] = (module_path, module_source)
    return modules, diagnostics


_INDEX_EXCLUDED_DIRECTORIES = frozenset({
    ".git", ".yuba", "__pycache__", "node_modules", ".venv", "venv", "env",
})
_MAX_INDEXED_SOURCE_BYTES = 1_048_576


def _top_level_names(source: str) -> set[str]:
    """Return top-level declarations, which are safe to match workspace-wide."""
    names: set[str] = set()
    for line in source.splitlines():
        if not line or line[0].isspace() or line.lstrip().startswith("#"):
            continue
        try:
            parts = _split(line.strip())
        except SyntaxError:
            continue
        if len(parts) >= 3 and parts[:2] == ["define", "var"]:
            names.add(parts[2].removesuffix(":"))
        definition = _function_definition(parts)
        if definition is not None:
            names.add(definition[0])
        if len(parts) >= 3 and parts[:2] == ["record", "define"]:
            names.add(parts[2])
    return names


_SEMANTIC_TOKEN_TYPES = [
    "namespace", "type", "class", "enum", "interface", "struct",
    "typeParameter", "parameter", "variable", "property", "enumMember",
    "event", "function", "method", "macro", "keyword", "modifier",
    "comment", "string", "number", "regexp", "operator",
]
_KEYWORDS = _COMMANDS | {
    "and", "or", "not", "in", "as", "true", "false", "none",
    "endfunc", "endif", "endloop", "endtry", "endmatch", "endtest",
    "enddefer", "endmethod", "endconstructor",
    "await", "private",
    "else", "elseif", "finally", "test", "expect",
}
_TOKEN = re.compile(
    r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|#[^\r\n]*'
    r'|\d+(?:\.\d+)?|[A-Za-z_]\w*'
)
_SNIPPETS = {
    "if": "if ${1:condition}\n\t$0\nendif",
    "func": "func define ${1:name} ${2:parameters}\n\t$0\nendfunc",
    "async": "async func define ${1:name} ${2:parameters}\n\t$0\nendfunc",
    "loop": "loop for ${1:count}\n\t$0\nendloop",
    "try": "try\n\t$0\ncatch\nendtry",
    "match": "match ${1:value}\n\tcase ${2:pattern}\n\t\t$0\nendmatch",
    "record": "record define ${1:Name} ${2:field}:${3:int}",
    "define": "define var ${1:name}: ${2:int} = ${3:value}",
}


def _semantic_tokens(source: str) -> dict[str, Any]:
    """Encode semantic tokens as LSP relative integer deltas."""
    data: list[int] = []
    previous_line = 0
    previous_start = 0
    for line_number, line in enumerate(source.splitlines()):
        for match in _TOKEN.finditer(line):
            value = match.group()
            start = _utf16_length(line[:match.start()])
            length = _utf16_length(value)
            if value.startswith("#"):
                token_type = "comment"
            elif value[0] in ("'", '"'):
                token_type = "string"
            elif value[0].isdigit():
                token_type = "number"
            elif value in _KEYWORDS:
                token_type = "keyword"
            elif value[0].isupper():
                token_type = "type"
            elif match.end() < len(line) and line[match.end()] == "(":
                token_type = "function"
            else:
                token_type = "variable"
            delta_line = line_number - previous_line
            delta_start = start - previous_start if delta_line == 0 else start
            data.extend([
                delta_line, delta_start, length,
                _SEMANTIC_TOKEN_TYPES.index(token_type), 0,
            ])
            previous_line = line_number
            previous_start = start
    return {"data": data}


def _folding_ranges(source: str) -> list[dict[str, Any]]:
    """Return region folding ranges for blocks and contiguous comments."""
    ranges: list[dict[str, Any]] = []
    stack: list[tuple[int, str]] = []
    for line_number, line in enumerate(source.splitlines()):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            continue
        try:
            parts = _split(stripped)
        except SyntaxError:
            continue
        command = parts[0] if parts else ""
        is_function = (
            len(parts) >= 3 and parts[0] == "func" and parts[1] == "define"
            or len(parts) >= 4 and parts[0] == "func"
            and parts[1:3] == ["private", "define"]
            or len(parts) >= 4 and parts[0:3] == ["async", "func", "define"]
            or len(parts) >= 5 and parts[0:4] == [
                "async", "func", "private", "define"
            ]
        )
        if command == "if" or command == "loop" or command == "try" or command == "match":
            stack.append((line_number, command))
        elif is_function:
            stack.append((line_number, "func"))
        elif command == "defer" and len(parts) == 1:
            stack.append((line_number, "defer"))
        elif command == "test" and len(parts) >= 2:
            stack.append((line_number, "test"))
        elif command == "record" and len(parts) >= 4 and parts[1] in (
            "method", "constructor"
        ):
            stack.append((line_number, parts[1]))
        elif command in (
            "endif", "endloop", "endtry", "endmatch", "endfunc",
            "enddefer", "endtest", "endmethod", "endconstructor",
        ):
            if stack:
                start, _ = stack.pop()
                if line_number - start > 1:
                    ranges.append({
                        "startLine": start,
                        "endLine": line_number - 1,
                        "kind": "region",
                    })
    while stack:
        start, _ = stack.pop()
        if len(source.splitlines()) - start > 1:
            ranges.append({
                "startLine": start,
                "endLine": len(source.splitlines()) - 1,
                "kind": "region",
            })
    lines = source.splitlines()
    index = 0
    while index < len(lines):
        if lines[index].strip().startswith("###"):
            start = index
            while index + 1 < len(lines) and lines[index + 1].strip().startswith("###"):
                index += 1
            if index > start:
                ranges.append({
                    "startLine": start,
                    "endLine": index,
                    "kind": "comment",
                })
        index += 1
    ranges.sort(key=lambda item: (item["startLine"], item["endLine"]))
    return ranges


def _document_highlights(
    source: str, line_number: int, utf16_column: int
) -> list[dict[str, Any]]:
    word = _word_at(source, line_number, utf16_column)
    if word is None:
        return []
    name = word[0]
    highlights = []
    for current_line, line in enumerate(source.splitlines()):
        for candidate, start in _identifier_positions(line):
            if candidate == name:
                highlights.append({
                    "range": _range(current_line, start, start + _utf16_length(name)),
                    "kind": 1,
                })
    return highlights


def _inlay_hints(
    source: str, start_line: int, end_line: int
) -> list[dict[str, Any]]:
    hints = []
    for line_number, line in enumerate(source.splitlines()):
        if line_number < start_line or line_number > end_line:
            continue
        stripped = line.strip()
        if not stripped:
            continue
        try:
            parts = _split(stripped)
        except SyntaxError:
            continue
        if len(parts) < 5 or parts[:2] not in (["define", "var"], ["define", "const"]):
            continue
        equal_index = parts.index("=") if "=" in parts else len(parts)
        declaration = " ".join(parts[2:equal_index])
        if ":" not in declaration:
            continue
        name, _, declared_type = declaration.partition(":")
        name = name.strip()
        declared_type = declared_type.strip()
        if not name or not declared_type:
            continue
        token = next(
            ((word, column) for word, column in _identifier_positions(line) if word == name),
            None,
        )
        if token is None:
            continue
        hints.append({
            "position": _position(line_number, token[1] + _utf16_length(name)),
            "label": f": {declared_type}",
            "kind": 1,
            "paddingLeft": True,
        })
    return hints


def _function_ranges(source: str) -> dict[str, tuple[int, int, int]]:
    """Map function names to (start line, end line, selection column)."""
    result: dict[str, tuple[int, int, int]] = {}
    current: tuple[str, int, int] | None = None
    for line_number, line in enumerate(source.splitlines()):
        stripped = line.strip()
        try:
            parts = _split(stripped) if stripped else []
        except SyntaxError:
            parts = []
        definition = _function_definition(parts)
        if definition is not None and current is None:
            name = definition[0]
            token = next(
                ((word, column) for word, column in _identifier_positions(line) if word == name),
                None,
            )
            if token is not None:
                current = (name, line_number, token[1])
        elif parts and parts[0] == "endfunc" and current is not None:
            name, start, column = current
            result[name] = (start, line_number, column)
            current = None
    return result


def _calls_within(
    source: str, start_line: int, end_line: int
) -> list[tuple[str, int, int]]:
    calls = []
    for line_number in range(start_line, min(end_line + 1, len(source.splitlines()))):
        line = source.splitlines()[line_number]
        for match in re.finditer(r"\bfunc\s+call\s+([\w.]+)", line):
            name = match.group(1).split(".")[-1]
            calls.append((name, line_number, match.start(1)))
    return calls


def _record_fields(source: str) -> dict[str, list[tuple[int, int]]]:
    """Return record field names mapped to their declaration positions."""
    fields: dict[str, list[tuple[int, int]]] = {}
    for line_number, line in enumerate(source.splitlines()):
        stripped = line.strip()
        try:
            parts = _split(stripped) if stripped else []
        except SyntaxError:
            continue
        if len(parts) < 3 or parts[:2] != ["record", "define"]:
            continue
        identifiers = _identifier_positions(line)
        for word, column in identifiers:
            if word in (parts[0], parts[1], parts[2], "const"):
                continue
            fields.setdefault(word, []).append((line_number, column))
    return fields


def _literal_type(source: str) -> str:
    value = source.strip()
    if not value:
        return "string"
    if value[0] in ("'", '"') and value[-1:] == value[0]:
        return "string"
    if value in ("true", "false"):
        return "bool"
    if re.fullmatch(r"[+-]?\d+", value):
        return "int"
    if re.fullmatch(r"[+-]?(?:\d+\.\d*|\.\d+)", value):
        return "float"
    if value.startswith("[") and value.endswith("]"):
        return "list"
    if value.startswith("{") and value.endswith("}"):
        return "dict"
    return "string"


class LanguageServer:
    def __init__(self) -> None:
        self.documents: dict[str, str] = {}
        self.document_versions: dict[str, int] = {}
        self.workspace_roots: list[Path] = []
        self.workspace_cache: dict[Path, tuple[int, str]] = {}
        self.shutdown_requested = False
        self.exit_requested = False

    def _set_workspace_roots(self, params: dict[str, Any]) -> None:
        roots: list[Path] = []
        for folder in params.get("workspaceFolders") or []:
            if isinstance(folder, dict):
                path = _file_path(str(folder.get("uri", "")))
                if path is not None:
                    roots.append(path)
        if not roots:
            for key in ("rootUri", "rootPath"):
                value = params.get(key)
                if isinstance(value, str) and value:
                    path = (
                        _file_path(value)
                        if value.startswith("file:")
                        else Path(value)
                    )
                    if path is not None:
                        roots.append(path)
                    break
        self.workspace_roots = [
            root.absolute() for root in roots if root.is_dir()
        ]
        self.workspace_cache.clear()

    def _workspace_documents(self) -> dict[str, str]:
        documents: dict[str, str] = {}
        for root in self.workspace_roots:
            try:
                candidates = sorted(root.rglob("*.yl"))
            except OSError:
                continue
            for candidate in candidates:
                try:
                    relative = candidate.relative_to(root)
                except ValueError:
                    continue
                if any(
                    part.startswith(".") or part in _INDEX_EXCLUDED_DIRECTORIES
                    for part in relative.parts[:-1]
                ):
                    continue
                try:
                    resolved = candidate.resolve()
                    stat = resolved.stat()
                except OSError:
                    continue
                if not resolved.is_file() or stat.st_size > _MAX_INDEXED_SOURCE_BYTES:
                    continue
                cached = self.workspace_cache.get(resolved)
                if cached is not None and cached[0] == stat.st_mtime_ns:
                    documents[candidate.as_uri()] = cached[1]
                    continue
                try:
                    text = resolved.read_text(encoding="utf-8-sig")
                except (OSError, UnicodeError):
                    continue
                self.workspace_cache[resolved] = (stat.st_mtime_ns, text)
                documents[candidate.as_uri()] = text
        return documents

    def _indexed_documents(self) -> dict[str, str]:
        documents = self._workspace_documents()
        documents.update(self.documents)
        return documents

    def _workspace_definitions(
        self, name: str, exclude_uri: str
    ) -> list[tuple[str, dict[str, int]]]:
        definitions = []
        for uri, source in self._indexed_documents().items():
            if uri == exclude_uri:
                continue
            definition = _symbols(source).get(name)
            if definition is not None:
                definitions.append((uri, definition))
        return definitions

    def _invalidate_workspace_uri(self, uri: str) -> None:
        path = _file_path(uri)
        if path is None:
            return
        try:
            self.workspace_cache.pop(path.resolve(), None)
        except OSError:
            self.workspace_cache.pop(path, None)

    def handle(
        self, message: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        method = message.get("method")
        request_id = message.get("id")
        params = message.get("params", {})
        notifications: list[dict[str, Any]] = []

        if method == "initialize":
            self._set_workspace_roots(params)
            result: Any = {
                "capabilities": {
                    "textDocumentSync": {"openClose": True, "change": 1},
                    "definitionProvider": True,
                    "hoverProvider": True,
                    "completionProvider": {
                        "triggerCharacters": [".", " "],
                        "resolveProvider": False,
                    },
                    "signatureHelpProvider": {"triggerCharacters": [" ", "="]},
                    "referencesProvider": True,
                    "renameProvider": {"prepareProvider": True},
                    "documentSymbolProvider": True,
                    "workspaceSymbolProvider": True,
                    "codeActionProvider": {
                        "codeActionKinds": ["quickfix", "refactor.extract"],
                    },
                    "documentFormattingProvider": True,
                    "documentRangeFormattingProvider": True,
                    "semanticTokensProvider": {
                        "legend": {
                            "tokenTypes": _SEMANTIC_TOKEN_TYPES,
                            "tokenModifiers": [],
                        },
                        "full": True,
                        "range": True,
                    },
                    "foldingRangeProvider": True,
                    "documentHighlightProvider": True,
                    "inlayHintProvider": True,
                    "callHierarchyProvider": True,
                    "experimental": {
                        "testExplorer": {
                            "supported": True,
                            "listTests": "yubalang/listTests",
                            "runTests": "yubalang/runTests",
                        },
                    },
                    "workspace": {
                        "workspaceFolders": {
                            "supported": True,
                            "changeNotifications": True,
                        },
                    },
                },
                "serverInfo": {"name": "YubaLANG"},
            }
        elif method == "shutdown":
            self.shutdown_requested = True
            result = None
        elif method == "exit":
            self.exit_requested = True
            result = None
        elif method == "textDocument/didOpen":
            document = params["textDocument"]
            uri, text = document["uri"], document["text"]
            self.documents[uri] = text
            self._invalidate_workspace_uri(uri)
            if "version" in document:
                self.document_versions[uri] = document["version"]
            notifications.append(self._publish(uri, text))
            result = None
        elif method == "textDocument/didChange":
            document = params["textDocument"]
            uri = document["uri"]
            version = document.get("version")
            current_version = self.document_versions.get(uri)
            if (
                uri in self.documents
                and (version is None or current_version is None or version > current_version)
            ):
                text = self.documents[uri]
                for change in params["contentChanges"]:
                    text = _apply_change(text, change)
                self.documents[uri] = text
                self._invalidate_workspace_uri(uri)
                if version is not None:
                    self.document_versions[uri] = version
                notifications.append(self._publish(uri, text))
            result = None
        elif method == "textDocument/didClose":
            uri = params["textDocument"]["uri"]
            self.documents.pop(uri, None)
            self.document_versions.pop(uri, None)
            self._invalidate_workspace_uri(uri)
            notifications.append({
                "jsonrpc": "2.0",
                "method": "textDocument/publishDiagnostics",
                "params": {"uri": uri, "diagnostics": []},
            })
            result = None
        elif method == "workspace/didChangeWatchedFiles":
            for change in params.get("changes", []):
                uri = change.get("uri")
                if isinstance(uri, str):
                    self._invalidate_workspace_uri(uri)
            result = None
        elif method == "workspace/didChangeWorkspaceFolders":
            event = params.get("event", {})
            removed = {
                folder.get("uri") for folder in event.get("removed", [])
                if isinstance(folder, dict)
            }
            remaining = [
                root for root in self.workspace_roots
                if root.as_uri() not in removed
            ]
            for folder in event.get("added", []):
                if not isinstance(folder, dict):
                    continue
                path = _file_path(str(folder.get("uri", "")))
                if path is not None and path.is_dir():
                    remaining.append(path.absolute())
            self.workspace_roots = remaining
            self.workspace_cache.clear()
            result = None
        elif method == "textDocument/formatting":
            uri = params["textDocument"]["uri"]
            source = self.documents.get(uri)
            result = None
            if source is not None:
                from .formatter import FormatError, FormatterConfig, format_source

                options = params.get("options", {})
                tab_size = options.get("tabSize", 4)
                insert_spaces = options.get("insertSpaces", True)
                indent = tab_size if insert_spaces else 4
                try:
                    formatted = format_source(
                        source, FormatterConfig(indent=int(indent))
                    )
                except (FormatError, ValueError):
                    formatted = source
                if formatted != source:
                    result = [{
                        "range": _document_range(source),
                        "newText": formatted,
                    }]
                else:
                    result = []
        elif method == "textDocument/rangeFormatting":
            uri = params["textDocument"]["uri"]
            source = self.documents.get(uri)
            result = None
            if source is not None:
                from .formatter import FormatError, FormatterConfig, format_source

                options = params.get("options", {})
                tab_size = options.get("tabSize", 4)
                insert_spaces = options.get("insertSpaces", True)
                indent = tab_size if insert_spaces else 4
                requested = params.get("range", {})
                start_line = requested.get("start", {}).get("line", 0)
                end_line = requested.get("end", {}).get(
                    "line", len(source.splitlines()) - 1
                )
                lines = source.splitlines()
                start_line = max(0, min(start_line, len(lines)))
                end_line = max(start_line, min(end_line, len(lines) - 1))
                try:
                    selected = "\n".join(lines[start_line:end_line + 1])
                    formatted_selected = format_source(
                        selected, FormatterConfig(indent=int(indent))
                    ).rstrip("\n")
                    formatted_lines = formatted_selected.split("\n")
                    lines[start_line:end_line + 1] = formatted_lines
                    formatted = "\n".join(lines)
                    if source.endswith("\n"):
                        formatted += "\n"
                except (FormatError, ValueError):
                    formatted = source
                if formatted != source:
                    result = [{
                        "range": _document_range(source),
                        "newText": formatted,
                    }]
                else:
                    result = []
        elif method == "textDocument/semanticTokens/full":
            uri = params["textDocument"]["uri"]
            result = _semantic_tokens(self.documents.get(uri, ""))
        elif method == "textDocument/semanticTokens/range":
            uri = params["textDocument"]["uri"]
            result = _semantic_tokens(self.documents.get(uri, ""))
        elif method == "textDocument/foldingRange":
            uri = params["textDocument"]["uri"]
            result = _folding_ranges(self.documents.get(uri, ""))
        elif method == "textDocument/documentHighlight":
            uri = params["textDocument"]["uri"]
            source = self.documents.get(uri, "")
            position = params["position"]
            result = _document_highlights(
                source, position["line"], position["character"]
            )
        elif method == "textDocument/inlayHint":
            uri = params["textDocument"]["uri"]
            source = self.documents.get(uri, "")
            requested = params.get("range", {})
            start_line = requested.get("start", {}).get("line", 0)
            end_line = requested.get("end", {}).get("line", len(source.splitlines()))
            result = _inlay_hints(source, start_line, end_line)
        elif method == "textDocument/prepareCallHierarchy":
            uri = params["textDocument"]["uri"]
            source = self.documents.get(uri, "")
            position = params["position"]
            word = _word_at(source, position["line"], position["character"])
            result = None
            if word is not None and word[0] in _function_ranges(source):
                start, end, column = _function_ranges(source)[word[0]]
                result = [{
                    "name": word[0],
                    "kind": 12,
                    "uri": uri,
                    "range": _span_range(
                        start, 0, end,
                        _utf16_length(source.splitlines()[end]),
                    ),
                    "selectionRange": _range(
                        start, column, column + _utf16_length(word[0])
                    ),
                    "data": {"name": word[0], "uri": uri},
                }]
        elif method == "callHierarchy/incomingCalls":
            item = params.get("item", {})
            name = item.get("name", "")
            calls = []
            for uri, source in self._indexed_documents().items():
                for caller, (start, end, _) in _function_ranges(source).items():
                    for called, line_number, column in _calls_within(
                        source, start, end
                    ):
                        if called != name:
                            continue
                        calls.append({
                            "from": {
                                "name": caller,
                                "kind": 12,
                                "uri": uri,
                                "range": _span_range(
                                    start, 0, end,
                                    _utf16_length(source.splitlines()[end]),
                                ),
                                "selectionRange": _range(
                                    start, 0,
                                    _utf16_length(
                                        source.splitlines()[start].strip()
                                    ),
                                ),
                                "data": {"name": caller, "uri": uri},
                            },
                            "fromRanges": [
                                _range(
                                    line_number, column,
                                    column + _utf16_length(called),
                                )
                            ],
                        })
            result = calls
        elif method == "callHierarchy/outgoingCalls":
            item = params.get("item", {})
            name = item.get("name", "")
            uri = item.get("uri", "")
            source = self.documents.get(uri)
            if source is None:
                path = _file_path(uri)
                if path is not None:
                    try:
                        source = path.read_text(encoding="utf-8-sig")
                    except (OSError, UnicodeError):
                        source = None
            result = []
            if source is not None and name in _function_ranges(source):
                start, end, _ = _function_ranges(source)[name]
                documents = self._indexed_documents()
                for called, line_number, column in _calls_within(
                    source, start, end
                ):
                    target_uri, target_source = uri, source
                    if called not in _function_ranges(source):
                        for candidate_uri, candidate_source in documents.items():
                            if called in _function_ranges(candidate_source):
                                target_uri, target_source = (
                                    candidate_uri, candidate_source
                                )
                                break
                    if called not in _function_ranges(target_source):
                        continue
                    target_start, target_end, target_column = (
                        _function_ranges(target_source)[called]
                    )
                    result.append({
                        "to": {
                            "name": called,
                            "kind": 12,
                            "uri": target_uri,
                            "range": _span_range(
                                target_start, 0, target_end,
                                _utf16_length(
                                    target_source.splitlines()[target_end]
                                ),
                            ),
                            "selectionRange": _range(
                                target_start, target_column,
                                target_column + _utf16_length(called),
                            ),
                            "data": {"name": called, "uri": target_uri},
                        },
                        "fromRanges": [
                            _range(
                                line_number, column,
                                column + _utf16_length(called),
                            )
                        ],
                    })
        elif method == "textDocument/definition":
            uri = params["textDocument"]["uri"]
            source = self.documents.get(uri)
            word = (
                _word_at(source, params["position"]["line"], params["position"]["character"])
                if source is not None else None
            )
            definition = _symbols(source).get(word[0]) if source is not None and word else None
            result = None
            if definition is not None:
                definition_line = definition["line"]
                start = definition["character"]
                result = [{
                    "uri": uri,
                    "range": _range(
                        definition_line, start,
                        start + _utf16_length(word[0]),
                    ),
                }]
            elif source is not None and word:
                position = params["position"]
                alias = _qualified_alias(
                    source, position["line"], position["character"]
                )
                modules, _ = _project_modules(uri, source)
                module = modules.get(alias) if alias is not None else None
                if module is not None:
                    module_path, module_source = module
                    imported_definition = _public_function_symbols(
                        module_source
                    ).get(word[0])
                    if imported_definition is not None:
                        definition_line = imported_definition["line"]
                        start = imported_definition["character"]
                        result = [{
                            "uri": module_path.as_uri(),
                            "range": _range(
                                definition_line,
                                start,
                                start + _utf16_length(word[0]),
                            ),
                        }]
                if result is None:
                    workspace_definitions = self._workspace_definitions(
                        word[0], uri
                    )
                    if len(workspace_definitions) == 1:
                        definition_uri, workspace_definition = (
                            workspace_definitions[0]
                        )
                        start = workspace_definition["character"]
                        result = [{
                            "uri": definition_uri,
                            "range": _range(
                                workspace_definition["line"],
                                start,
                                start + _utf16_length(word[0]),
                            ),
                        }]
        elif method == "textDocument/hover":
            uri = params["textDocument"]["uri"]
            source = self.documents.get(uri)
            word = (
                _word_at(source, params["position"]["line"], params["position"]["character"])
                if source is not None else None
            )
            result = None
            if word:
                hover_text = None
                if source is not None:
                    from .doc_comments import (
                        declaration_for_line,
                        declaration_named,
                    )
                    from .docgen import declaration_markdown

                    declaration = declaration_for_line(
                        source, params["position"]["line"]
                    )
                    if declaration is None:
                        declaration = declaration_named(source, word[0])
                    if declaration is not None and declaration.doc is not None:
                        hover_text = declaration_markdown(declaration)
                if hover_text is None:
                    hover_text = _HOVER.get(word[0])
                if hover_text is None:
                    definition = _symbols(source).get(word[0]) if source is not None else None
                    if definition is not None:
                        hover_text = f"YubaLANG symbol **`{word[0]}`**."
                    elif source is not None:
                        position = params["position"]
                        alias = _qualified_alias(
                            source, position["line"], position["character"]
                        )
                        modules, _ = _project_modules(uri, source)
                        module = modules.get(alias) if alias is not None else None
                        if module is not None and (
                            word[0] in _public_function_symbols(module[1])
                        ):
                            hover_text = (
                                f"Imported function **`{word[0]}`** from the "
                                f"project dependency `{alias}`."
                            )
                if hover_text:
                    result = {
                        "contents": {"kind": "markdown", "value": hover_text},
                        "range": _range(params["position"]["line"], word[1], word[2]),
                    }
        elif method == "textDocument/completion":
            uri = params["textDocument"]["uri"]
            source = self.documents.get(uri, "")
            line_number = params["position"]["line"]
            lines = source.splitlines()
            line = lines[line_number] if 0 <= line_number < len(lines) else ""
            column = _character_offset(line, params["position"]["character"])
            prefix_match = re.search(r"[A-Za-z_]\w*$", line[:column])
            prefix = prefix_match.group() if prefix_match else ""
            modules, _ = _project_modules(uri, source)
            namespace_match = re.search(
                r"\b([A-Za-z_]\w*)\.([A-Za-z_]\w*)?$", line[:column]
            )
            module = (
                modules.get(namespace_match.group(1))
                if namespace_match is not None else None
            )
            if module is not None:
                candidates = set(_public_function_symbols(module[1]))
                prefix = namespace_match.group(2) or ""
            else:
                candidates = (
                    set(_COMMANDS)
                    | set(TYPES)
                    | set(_symbols(source))
                    | {"await"}
                )
                for alias, (_, module_source) in modules.items():
                    candidates.update(
                        f"{alias}.{name}"
                        for name in _public_function_symbols(module_source)
                    )
                for source_text in self._indexed_documents().values():
                    candidates.update(_symbols(source_text))
                    candidates.update(
                        match.group(1)
                        for match in re.finditer(
                            r"(?m)^\s*import\s+[\w.]+\s+as\s+(\w+)",
                            source_text,
                        )
                    )
            items = []
            for name in sorted(candidates):
                if not name.startswith(prefix):
                    continue
                item: dict[str, Any] = {
                    "label": name,
                    "kind": 14 if name in _COMMANDS or name == "await" else 6,
                }
                if module is None and name in _SNIPPETS:
                    item["insertText"] = _SNIPPETS[name]
                    item["insertTextFormat"] = 2
                    item["detail"] = "YubaLANG snippet"
                items.append(item)
            result = {
                "isIncomplete": False,
                "items": items,
            }
        elif method == "textDocument/signatureHelp":
            uri = params["textDocument"]["uri"]
            source = self.documents.get(uri, "")
            line_number = params["position"]["line"]
            lines = source.splitlines()
            line = lines[line_number] if 0 <= line_number < len(lines) else ""
            prefix = line[:_character_offset(line, params["position"]["character"])]
            call = re.search(r"\bfunc\s+call\s+([\w.]+)(?:\s+(.*))?$", prefix)
            result = None
            if call:
                qualified_name = call.group(1)
                function_name = qualified_name.split(".")[-1]
                signature = _function_signatures(source).get(function_name)
                if "." in qualified_name:
                    alias = qualified_name.split(".", 1)[0]
                    module = _project_modules(uri, source)[0].get(alias)
                    if (
                        module is not None
                        and function_name in _public_function_symbols(module[1])
                    ):
                        signature = _function_signatures(module[1]).get(
                            function_name
                        )
                if signature is not None:
                    parameter_names, return_type = signature
                    label = f"{function_name}({', '.join(parameter_names)})"
                    if return_type:
                        label += f" -> {return_type}"
                    parameters = [{"label": parameter} for parameter in parameter_names]
                    documentation = None
                    signature_source = source
                    if "." in qualified_name:
                        module = _project_modules(uri, source)[0].get(
                            qualified_name.split(".", 1)[0]
                        )
                        if module is not None:
                            signature_source = module[1]
                    try:
                        from .doc_comments import declaration_named
                        from .docgen import declaration_markdown

                        declaration = declaration_named(
                            signature_source, function_name
                        )
                        if declaration is not None and declaration.doc is not None:
                            documentation = {
                                "kind": "markdown",
                                "value": declaration_markdown(declaration),
                            }
                    except Exception:
                        documentation = None
                    signature_info: dict[str, Any] = {
                        "label": label,
                        "parameters": parameters,
                        "activeParameter": min(
                            len((call.group(2) or "").split()),
                            max(0, len(parameters) - 1),
                        ),
                    }
                    if documentation is not None:
                        signature_info["documentation"] = documentation
                    result = {
                        "signatures": [signature_info],
                        "activeSignature": 0,
                        "activeParameter": min(
                            len((call.group(2) or "").split()),
                            max(0, len(parameters) - 1),
                        ),
                    }
        elif method == "textDocument/references":
            uri = params["textDocument"]["uri"]
            source = self.documents.get(uri)
            word = (
                _word_at(source, params["position"]["line"], params["position"]["character"])
                if source is not None else None
            )
            documents = self.documents
            if (
                source is not None and word
                and word[0] in _top_level_names(source)
            ):
                documents = self._indexed_documents()
            result = (
                _references(
                    documents, word[0],
                    params.get("context", {}).get("includeDeclaration", False),
                )
                if word else []
            )
        elif method in ("textDocument/prepareRename", "textDocument/rename"):
            uri = params["textDocument"]["uri"]
            source = self.documents.get(uri)
            word = (
                _word_at(source, params["position"]["line"], params["position"]["character"])
                if source is not None else None
            )

            def field_position() -> bool:
                if source is None or word is None:
                    return False
                lines = source.splitlines()
                line_number = params["position"]["line"]
                if line_number >= len(lines):
                    return False
                line = lines[line_number]
                before = line[:_character_offset(line, word[1])].rstrip()
                if before.endswith("."):
                    return True
                try:
                    parts = _split(line.strip())
                except SyntaxError:
                    return False
                return (
                    len(parts) >= 3
                    and parts[:2] == ["record", "define"]
                    and word[0] not in (parts[0], parts[1], parts[2], "const")
                )

            is_field = field_position()
            if method == "textDocument/prepareRename":
                result = (
                    {"range": _range(params["position"]["line"], word[1], word[2]), "placeholder": word[0]}
                    if word and (word[0] in _symbols(source) or is_field) else None
                )
            else:
                new_name = params["newName"]
                if not _IDENTIFIER.fullmatch(new_name):
                    return ({
                        "jsonrpc": "2.0", "id": request_id,
                        "error": {"code": -32602, "message": "New name must be an identifier."},
                    }, [])
                if not word or (word[0] not in _symbols(source) and not is_field):
                    result = None
                elif is_field:
                    documents = self._indexed_documents()
                    edits: dict[str, list[dict[str, Any]]] = {}
                    pattern = re.compile(
                        r"\.\s*\b" + re.escape(word[0]) + r"\b"
                    )
                    accessor = re.compile(
                        r"\b(?:getattr|setattr)\s+\S+\s+\b"
                        + re.escape(word[0]) + r"\b"
                    )
                    for document_uri, document_source in documents.items():
                        lines = document_source.splitlines()
                        fields = _record_fields(document_source)
                        for line_number, line in enumerate(lines):
                            field_columns = [
                                column for (field_line, column) in fields.get(word[0], [])
                                if field_line == line_number
                            ]
                            for column in field_columns:
                                edits.setdefault(document_uri, []).append({
                                    "range": _range(
                                        line_number, column,
                                        column + _utf16_length(word[0]),
                                    ),
                                    "newText": new_name,
                                })
                            for match in pattern.finditer(line):
                                start = _utf16_length(line[:match.end()]) - _utf16_length(word[0])
                                edits.setdefault(document_uri, []).append({
                                    "range": _range(
                                        line_number, start,
                                        start + _utf16_length(word[0]),
                                    ),
                                    "newText": new_name,
                                })
                            for match in accessor.finditer(line):
                                start = _utf16_length(line[:match.end()]) - _utf16_length(word[0])
                                edits.setdefault(document_uri, []).append({
                                    "range": _range(
                                        line_number, start,
                                        start + _utf16_length(word[0]),
                                    ),
                                    "newText": new_name,
                                })
                    result = {"changes": edits}
                else:
                    documents = self.documents
                    if word[0] in _top_level_names(source):
                        documents = self._indexed_documents()
                    edits = {}
                    for location in _references(documents, word[0], True):
                        edits.setdefault(location["uri"], []).append({
                            "range": location["range"], "newText": new_name,
                        })
                    result = {"changes": edits}
        elif method == "yubalang/listTests":
            result = {"tests": self._list_tests(params)}
        elif method == "yubalang/runTests":
            result = self._run_tests(params)
        elif method == "textDocument/documentSymbol":
            uri = params["textDocument"]["uri"]
            result = _document_symbols(self.documents.get(uri, ""), uri)
        elif method == "workspace/symbol":
            query = params.get("query", "").casefold()
            result = [
                symbol
                for uri, source in self._indexed_documents().items()
                for symbol in _document_symbols(source, uri)
                if query in symbol["name"].casefold()
            ]
            for uri, source in self.documents.items():
                modules, _ = _project_modules(uri, source)
                for alias, (module_path, module_source) in modules.items():
                    for name, definition in _public_function_symbols(
                        module_source
                    ).items():
                        if query not in name.casefold():
                            continue
                        line_number = definition["line"]
                        start = definition["character"]
                        result.append({
                            "name": name,
                            "kind": 12,
                            "location": {
                                "uri": module_path.as_uri(),
                                "range": _range(
                                    line_number,
                                    start,
                                    start + _utf16_length(name),
                                ),
                            },
                            "containerName": alias,
                        })
        elif method == "textDocument/codeAction":
            uri = params["textDocument"]["uri"]
            source = self.documents.get(uri, "")
            diagnostics = params.get("context", {}).get("diagnostics", [])
            actions = []
            for diagnostic in diagnostics:
                diagnostic_message = diagnostic.get("message", "")
                code = diagnostic.get("code")
                if code == "unknown-command":
                    match = re.search(
                        r"Unknown command: ([A-Za-z_]\w*)", diagnostic_message
                    )
                    if not match:
                        continue
                    typo = match.group(1)
                    suggestion = difflib.get_close_matches(
                        typo, sorted(_COMMANDS), n=1, cutoff=0.65
                    )
                    if suggestion:
                        line_number = diagnostic["range"]["start"]["line"]
                        lines = source.splitlines()
                        if line_number >= len(lines):
                            continue
                        line = lines[line_number]
                        character_start = line.find(typo)
                        if character_start < 0:
                            continue
                        start_column = _utf16_length(line[:character_start])
                        start = _position(line_number, start_column)
                        end = _position(line_number, start_column + _utf16_length(typo))
                        actions.append({
                            "title": f"Replace '{typo}' with '{suggestion[0]}'",
                            "kind": "quickfix",
                            "diagnostics": [diagnostic],
                            "edit": {"changes": {uri: [{
                                "range": {"start": start, "end": end},
                                "newText": suggestion[0],
                            }]}},
                        })
                    continue
                undefined = re.search(
                    r"(?:Function|Variable) '([A-Za-z_]\w*)' is not defined\.",
                    diagnostic_message,
                )
                if undefined:
                    name = undefined.group(1)
                    for candidate_uri, candidate_source in self._indexed_documents().items():
                        if candidate_uri == uri:
                            continue
                        if name not in _symbols(candidate_source):
                            continue
                        candidate_path = _file_path(candidate_uri)
                        if candidate_path is None:
                            continue
                        alias = re.sub(
                            r"[^A-Za-z0-9_]", "_", candidate_path.stem
                        )
                        if not alias or alias[0].isdigit():
                            alias = f"module_{alias}"
                        actions.append({
                            "title": f"Import '{alias}' for '{name}'",
                            "kind": "quickfix",
                            "diagnostics": [diagnostic],
                            "edit": {"changes": {uri: [{
                                "range": _range(0, 0, 0),
                                "newText": f"import {candidate_path.stem} as {alias}\n",
                            }]}},
                        })
                        break
                    continue
                unknown_type = re.search(
                    r"Unknown type: ([A-Za-z_]\w*)", diagnostic_message
                )
                if unknown_type and unknown_type.group(1) not in TYPES:
                    name = unknown_type.group(1)
                    actions.append({
                        "title": f"Implement record '{name}'",
                        "kind": "quickfix",
                        "diagnostics": [diagnostic],
                        "edit": {"changes": {uri: [{
                            "range": _range(0, 0, 0),
                            "newText": f"record define {name} field:int\n",
                        }]}},
                    })

            selection = params.get("range")
            if isinstance(selection, dict):
                start = selection.get("start", {})
                end = selection.get("end", {})
                if (start.get("line"), start.get("character")) != (
                    end.get("line"), end.get("character")
                ):
                    lines = source.splitlines()
                    start_line = start.get("line", 0)
                    selected = _text_in_range(source, start, end)
                    if selected.strip():
                        inferred = _literal_type(selected)
                        actions.append({
                            "title": "Extract variable",
                            "kind": "refactor.extract",
                            "edit": {"changes": {uri: [
                                {
                                    "range": _range(start_line, 0, 0),
                                    "newText": (
                                        f"define var extracted_value: {inferred} = "
                                        f"{selected}\n"
                                    ),
                                },
                                {
                                    "range": {"start": start, "end": end},
                                    "newText": "extracted_value",
                                },
                            ]}},
                        })
                        indented = "\n".join(
                            "    " + line for line in selected.splitlines()
                        )
                        actions.append({
                            "title": "Extract function",
                            "kind": "refactor.extract",
                            "edit": {"changes": {uri: [
                                {
                                    "range": _range(start_line, 0, 0),
                                    "newText": (
                                        "func define extracted_function\n"
                                        f"{indented}\n"
                                        "endfunc\n"
                                    ),
                                },
                                {
                                    "range": {"start": start, "end": end},
                                    "newText": "func call extracted_function",
                                },
                            ]}},
                        })
            result = actions
        else:
            result = None
            if "id" in message and method is not None:
                return ({
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }, [])
            return None, []

        response = (
            {"jsonrpc": "2.0", "id": request_id, "result": result}
            if "id" in message else None
        )
        return response, notifications

    def _document_for_request(
        self, params: dict[str, Any]
    ) -> tuple[str, str, str] | None:
        document = params.get("textDocument")
        uri = (
            document.get("uri") if isinstance(document, dict)
            else params.get("uri")
        )
        if not isinstance(uri, str) or not uri:
            return None
        source = self.documents.get(uri)
        path = _file_path(uri)
        source_name = str(path) if path is not None else uri
        if source is None:
            if path is None:
                return None
            try:
                source = path.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError):
                return None
        return uri, source, source_name

    def _list_tests(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        from .in_language_tests import split_tests

        requested = self._document_for_request(params)
        if requested is not None:
            documents = {requested[0]: requested[1]}
        else:
            documents = self._indexed_documents()
        tests: list[dict[str, Any]] = []
        for uri, source in sorted(documents.items()):
            try:
                _, blocks = split_tests(source)
            except SyntaxError as error:
                return [{
                    "name": "<parse>",
                    "uri": uri,
                    "line": 1,
                    "error": str(error),
                }]
            for block in blocks:
                tests.append({
                    "name": block.name,
                    "uri": uri,
                    "line": block.line,
                })
        tests.sort(key=lambda item: (item["uri"], item["line"], item["name"]))
        return tests

    def _run_tests(self, params: dict[str, Any]) -> dict[str, Any]:
        from .in_language_tests import run_in_language_tests

        requested = self._document_for_request(params)
        if requested is None:
            return {
                "tests": [],
                "counts": {"PASS": 0, "FAIL": 0, "ERROR": 0},
                "error": "yubalang/runTests requires a document uri",
            }
        uri, source, source_name = requested
        filter_pattern = params.get("filter")
        if not isinstance(filter_pattern, str):
            filter_pattern = None
        timeout = params.get("timeout")
        if timeout is not None:
            try:
                timeout = float(timeout)
            except (TypeError, ValueError):
                timeout = None
        results = run_in_language_tests(
            source,
            source_name,
            filter_pattern,
            bool(params.get("coverage", False)),
            None,
            timeout,
        )
        counts = {"PASS": 0, "FAIL": 0, "ERROR": 0}
        tests = []
        for result in results:
            counts[result.status] = counts.get(result.status, 0) + 1
            tests.append({
                "name": result.name,
                "uri": uri,
                "line": result.line,
                "status": result.status,
                "detail": result.detail,
                "output": result.output,
            })
        return {"tests": tests, "counts": counts}

    def _publish(self, uri: str, text: str) -> dict[str, Any]:
        diagnostics = analyze_document(text)
        _, import_diagnostics = _project_modules(uri, text)
        diagnostics.extend(import_diagnostics)
        diagnostics.sort(key=_diagnostic_sort_key)
        params: dict[str, Any] = {"uri": uri, "diagnostics": diagnostics}
        version = self.document_versions.get(uri)
        if version is not None:
            params["version"] = version
        return {
            "jsonrpc": "2.0",
            "method": "textDocument/publishDiagnostics",
            "params": params,
        }


def _write_message(stream: BinaryIO, message: dict[str, Any]) -> None:
    content = json.dumps(message, separators=(",", ":")).encode("utf-8")
    stream.write(f"Content-Length: {len(content)}\r\n\r\n".encode("ascii"))
    stream.write(content)
    stream.flush()


def _read_message(stream: BinaryIO) -> dict[str, Any] | None:
    headers: dict[str, str] = {}
    while True:
        line = stream.readline()
        if not line:
            if headers:
                raise ValueError("Unexpected end of stream in LSP headers.")
            return None
        if line in (b"\r\n", b"\n"):
            break
        try:
            key, value = line.decode("ascii").split(":", 1)
        except (UnicodeDecodeError, ValueError) as error:
            raise ValueError("Malformed LSP header.") from error
        headers[key.lower().strip()] = value.strip()
    try:
        content_length = int(headers["content-length"])
    except (KeyError, ValueError) as error:
        raise ValueError("LSP message is missing a valid Content-Length header.") from error
    if content_length < 0:
        raise ValueError("LSP Content-Length cannot be negative.")
    content = stream.read(content_length)
    if len(content) != content_length:
        raise ValueError("Unexpected end of stream in LSP message body.")
    try:
        message = json.loads(content.decode("utf-8"))
    except UnicodeDecodeError as error:
        raise ValueError("LSP message body is not valid UTF-8.") from error
    if not isinstance(message, dict):
        raise ValueError("LSP message must be a JSON object.")
    return message


def serve(input_stream: BinaryIO | None = None, output_stream: BinaryIO | None = None) -> None:
    input_stream = input_stream or sys.stdin.buffer
    output_stream = output_stream or sys.stdout.buffer
    server = LanguageServer()
    while not server.shutdown_requested and not server.exit_requested:
        try:
            message = _read_message(input_stream)
        except (ValueError, json.JSONDecodeError) as error:
            print(f"YubaLANG LSP protocol error: {error}", file=sys.stderr)
            return
        if message is None:
            return
        response, notifications = server.handle(message)
        for notification in notifications:
            _write_message(output_stream, notification)
        if response is not None:
            _write_message(output_stream, response)
