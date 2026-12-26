"""Evaluation of YubaLANG's expression grammar without Python eval."""

import ast
import operator
import re
from functools import lru_cache
from typing import Any, Callable

from .native import get_backend as _get_native_backend
from .runtime import LambdaValue, RecordValue, Runtime, UserFunction


_NATIVE = _get_native_backend()
_NATIVE_FALLBACK = _NATIVE.FALLBACK if _NATIVE is not None else None


@lru_cache(maxsize=8192)
def _compile_native_expression(source: str) -> Any:
    if _NATIVE is None:
        return None
    return _NATIVE.compile_expression(source)


_STRING_METHODS = frozenset({
    "capitalize", "casefold", "count", "endswith", "find", "format", "index",
    "isalnum", "isalpha", "isdigit", "islower", "isspace", "isupper", "join",
    "lower", "lstrip", "partition", "removeprefix", "removesuffix", "replace",
    "rfind", "rindex", "rpartition", "rsplit", "rstrip", "split", "splitlines",
    "startswith", "strip", "swapcase", "title", "upper", "zfill",
})
_LIST_METHODS = frozenset({
    "append", "clear", "copy", "count", "extend", "index", "insert", "pop",
    "remove", "reverse", "sort",
})
_DICT_METHODS = frozenset({
    "clear", "copy", "get", "items", "keys", "pop", "popitem", "setdefault",
    "update", "values",
})
_SET_METHODS = frozenset({
    "add", "clear", "copy", "difference", "discard", "intersection",
    "isdisjoint", "issubset", "issuperset", "pop", "remove", "symmetric_difference",
    "union", "update",
})
_BYTES_METHODS = frozenset({"decode", "hex", "split", "strip", "replace"})

_OPERATORS: dict[type[ast.operator], Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_COMPARISONS: dict[type[ast.cmpop], Callable[[Any, Any], bool]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}


def _normalize(source: str) -> str:
    result = []
    quote = None
    escaped = False
    index = 0
    replacements = {"true": "True", "false": "False", "none": "None"}
    while index < len(source):
        char = source[index]
        if quote is not None:
            result.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            index += 1
            continue
        if char in ("'", '"'):
            quote = char
            result.append(char)
            index += 1
            continue
        match = re.match(r"[A-Za-z_]\w*", source[index:])
        if match is None:
            result.append(char)
            index += 1
            continue
        token = match.group()
        before = source[index - 1] if index else ""
        after_index = index + len(token)
        after = source[after_index] if after_index < len(source) else ""
        if (
            token.lower() in replacements
            and not (before.isalnum() or before == "_")
            and not (after.isalnum() or after == "_")
        ):
            token = replacements[token.lower()]
        result.append(token)
        index = after_index
    return "".join(result)


def _callable_name(node: ast.expr) -> str | None:
    """Return a simple or dotted call target, or None for an unsupported target."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    parts.append(node.id)
    return ".".join(reversed(parts))


def _read_attribute(value: Any, name: str) -> Any:
    if isinstance(value, RecordValue):
        if name in value.fields:
            return value.fields[name]
        raise AttributeError(
            f"Record '{value.record_type}' has no field named '{name}'."
        )
    if isinstance(value, dict):
        if name in value:
            return value[name]
        raise AttributeError(f"Dictionary has no key named '{name}'.")
    raise AttributeError(
        f"Values of type '{_describe(value)}' have no attribute '{name}'."
    )


def _read_index(value: Any, index: Any) -> Any:
    if _NATIVE is not None:
        indexed = _NATIVE.get_index(value, index)
        if indexed is not _NATIVE_FALLBACK:
            return indexed
    if isinstance(value, (list, tuple, str, bytes, bytearray)):
        if not isinstance(index, int) or isinstance(index, bool):
            raise TypeError("Collection indices must be integers.")
        try:
            return value[index]
        except IndexError as error:
            raise IndexError("Collection index is out of range.") from error
    if isinstance(value, dict):
        if index not in value:
            raise KeyError(f"Dictionary has no key {index!r}.")
        return value[index]
    raise TypeError(
        f"Values of type '{_describe(value)}' cannot be indexed."
    )


def _read_slice(source: Any, start: Any, stop: Any, step: Any) -> Any:
    if not isinstance(source, (list, tuple, str, bytes, bytearray)):
        raise TypeError(
            f"Values of type '{_describe(source)}' cannot be sliced."
        )
    for value in (start, stop, step):
        if value is not None and (not isinstance(value, int) or isinstance(value, bool)):
            raise TypeError("Slice bounds must be integers or none.")
    return source[slice(start, stop, step)]


def _describe(value: Any) -> str:
    if isinstance(value, RecordValue):
        return value.record_type
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, dict):
        return "dict"
    for name, python_type in (
        ("string", str), ("int", int), ("float", float), ("list", list),
        ("tuple", tuple), ("set", set), ("bytes", bytes),
        ("bytearray", bytearray),
    ):
        if isinstance(value, python_type):
            return name
    return type(value).__name__


def _invoke_record_method(
    runtime: Runtime,
    receiver: RecordValue,
    method: UserFunction,
    arguments: tuple[Any, ...],
    function_name: str | None = None,
) -> Any:
    if runtime.coverage is not None:
        record_function = getattr(runtime.coverage, "record_function", None)
        if record_function is not None:
            record_function(
                method.source_name,
                function_name or f"{receiver.record_type}.__init__",
            )
    if len(arguments) > len(method.parameters) and method.variadic_parameter is None:
        raise TypeError(
            f"Record method expects {len(method.parameters)} argument(s), "
            f"but got {len(arguments)}."
        )
    if len(arguments) < len(method.parameters):
        missing = [
            parameter
            for parameter in method.parameters[len(arguments):]
            if parameter not in method.defaults
        ]
        if missing:
            raise TypeError(
                f"Record method is missing required argument(s): "
                f"{', '.join(missing)}."
            )
    bound = dict(zip(method.parameters, arguments))
    for parameter, value in method.defaults.items():
        bound.setdefault(parameter, value)
    from .interpreter import ReturnException, execute_lines

    with runtime.scope():
        runtime.define_var("self", receiver.record_type, receiver)
        for parameter, value in bound.items():
            expected = method.parameter_types.get(parameter)
            if expected is not None and not runtime.value_matches_type(expected, value):
                raise TypeError(
                    f"Record method parameter '{parameter}' requires type "
                    f"'{expected}'."
                )
            runtime.define_var(
                parameter,
                expected or runtime.type_name(value),
                value,
            )
        try:
            execute_lines(
                method.body,
                runtime,
                method.source_name,
                method.line_numbers or None,
                method.namespace or None,
            )
        except ReturnException as result:
            if method.return_type is not None:
                if not runtime.value_matches_type(method.return_type, result.value):
                    raise TypeError(
                        f"Record method must return '{method.return_type}'."
                    )
            return result.value if result.has_value else None
    if method.return_type is not None:
        if not runtime.value_matches_type(method.return_type, None):
            raise TypeError(
                f"Record method must return '{method.return_type}'."
            )
    return None


def _method(runtime: Runtime, receiver: Any, name: str) -> Callable[..., Any]:
    if isinstance(receiver, RecordValue):
        definition = runtime.records.get(receiver.record_type)
        if definition is not None and name in definition.methods:
            method = definition.methods[name]
            return lambda *arguments: _invoke_record_method(
                runtime, receiver, method, arguments,
                f"{receiver.record_type}.{name}",
            )
        raise AttributeError(
            f"Record '{receiver.record_type}' has no method '{name}'."
        )
    if isinstance(receiver, str):
        allowed = _STRING_METHODS
    elif isinstance(receiver, list):
        allowed = _LIST_METHODS
    elif isinstance(receiver, dict):
        allowed = _DICT_METHODS
    elif isinstance(receiver, set):
        allowed = _SET_METHODS
    elif isinstance(receiver, (bytes, bytearray)):
        allowed = _BYTES_METHODS
    else:
        raise AttributeError(
            f"Values of type '{_describe(receiver)}' have no methods."
        )
    if name not in allowed:
        raise AttributeError(
            f"'{_describe(receiver)}' values have no supported method '{name}'."
        )
    method = getattr(receiver, name)
    if isinstance(receiver, dict) and name in ("keys", "values", "items"):
        return lambda: list(getattr(receiver, name)())
    return method


def _validate_mutation(
    runtime: Runtime, receiver: Any, name: str, arguments: list[Any]
) -> None:
    if isinstance(receiver, RecordValue):
        return
    if name == "append" and arguments:
        runtime.validate_container_mutation(
            receiver,
            candidate_factory=lambda: [*receiver, arguments[0]],
            new_size=len(receiver) + 1,
        )
    elif name == "insert" and len(arguments) >= 2:
        candidate = list(receiver)
        candidate.insert(arguments[0], arguments[1])
        runtime.validate_container_mutation(receiver, candidate)
    elif name == "extend" and arguments:
        candidate = [*receiver, *arguments[0]]
        runtime.validate_container_mutation(
            receiver, candidate, new_size=len(candidate)
        )
    elif name == "add" and arguments:
        runtime.validate_container_mutation(
            receiver,
            candidate_factory=lambda: receiver | {arguments[0]},
            new_size=len(receiver) + (arguments[0] not in receiver),
        )
    elif name == "update" and isinstance(receiver, set) and arguments:
        candidate = receiver | set(arguments[0])
        runtime.validate_container_mutation(
            receiver, candidate, new_size=len(candidate)
        )


def _sequence_items(
    elts: list[ast.expr], runtime: Runtime, local_values: dict[str, Any] | None
) -> list[Any]:
    items: list[Any] = []
    for item in elts:
        if isinstance(item, ast.Starred):
            expanded = _evaluate_node(item.value, runtime, local_values)
            if not isinstance(expanded, (list, tuple, set)):
                raise TypeError(
                    "Starred values must be a list, tuple, or set."
                )
            items.extend(expanded)
        else:
            items.append(_evaluate_node(item, runtime, local_values))
    return items


def _call_arguments(
    node: ast.Call, runtime: Runtime, local_values: dict[str, Any] | None
) -> tuple[list[Any], dict[str, Any]]:
    arguments: list[Any] = []
    for argument in node.args:
        if isinstance(argument, ast.Starred):
            expanded = _evaluate_node(argument.value, runtime, local_values)
            if not isinstance(expanded, (list, tuple)):
                raise TypeError(
                    "Starred call arguments must be a list or tuple."
                )
            arguments.extend(expanded)
        else:
            arguments.append(_evaluate_node(argument, runtime, local_values))
    keyword_arguments: dict[str, Any] = {}
    for keyword in node.keywords:
        if keyword.arg is None:
            expanded = _evaluate_node(keyword.value, runtime, local_values)
            if not isinstance(expanded, dict):
                raise TypeError("Keyword unpacking requires a dictionary.")
            if not all(isinstance(key, str) for key in expanded):
                raise TypeError("Keyword argument names must be strings.")
            keyword_arguments.update(expanded)
        else:
            keyword_arguments[keyword.arg] = _evaluate_node(
                keyword.value, runtime, local_values
            )
    return arguments, keyword_arguments


def _invoke_callback(runtime: Runtime, callback: Any, value: Any) -> Any:
    if isinstance(callback, LambdaValue):
        return callback(value)
    from .type_system import FunctionReference

    if isinstance(callback, FunctionReference):
        invoker = runtime.function_invoker
        if invoker is None:
            from .interpreter import _invoke_function

            invoker = lambda name, args, kwargs: _invoke_function(
                name, args, runtime, kwargs
            )
        return invoker(callback.name, [value], {})
    if callable(callback):
        return callback(value)
    raise TypeError(
        "map(), filter(), and sorted() callbacks must be functions."
    )


def _expression_collection_builtin(
    name: str,
    arguments: list[Any],
    keyword_arguments: dict[str, Any],
    runtime: Runtime,
) -> Any:
    if name == "map":
        if len(arguments) != 2 or keyword_arguments:
            raise TypeError("map() requires a callback and an iterable.")
        callback, iterable = arguments
        return [
            _invoke_callback(runtime, callback, item) for item in iterable
        ]
    if name == "filter":
        if len(arguments) != 2 or keyword_arguments:
            raise TypeError("filter() requires a callback and an iterable.")
        callback, iterable = arguments
        return [
            item for item in iterable
            if _invoke_callback(runtime, callback, item)
        ]
    if len(arguments) != 1:
        raise TypeError("sorted() requires exactly one iterable argument.")
    iterable = arguments[0]
    unexpected = set(keyword_arguments) - {"key", "reverse"}
    if unexpected:
        raise TypeError(
            f"sorted() got unexpected keyword arguments: "
            f"{', '.join(sorted(unexpected))}."
        )
    key = keyword_arguments.get("key")
    reverse = keyword_arguments.get("reverse", False)
    if not isinstance(reverse, bool):
        raise TypeError("sorted() reverse option must be boolean.")
    if key is None:
        return sorted(iterable, reverse=reverse)
    return sorted(
        iterable,
        key=lambda item: _invoke_callback(runtime, key, item),
        reverse=reverse,
    )


_OPTIONAL_MARKER = "__yl_optional__"


def _rewrite_coalesce(source: str) -> str:
    quote: str | None = None
    escaped = False
    depth = 0
    index = 0
    while index < len(source) - 1:
        character = source[index]
        if quote is not None:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == quote:
                quote = None
            index += 1
            continue
        if character in ("'", '"'):
            quote = character
            index += 1
            continue
        if character in "([{":
            depth += 1
        elif character in ")]}":
            depth -= 1
        elif depth == 0 and source[index:index + 2] == "?:":
            left = _rewrite_coalesce(source[:index]).strip()
            right = _rewrite_coalesce(source[index + 2:]).strip()
            return f"__yl_coalesce({left}, {right})"
        index += 1
    return source


def _rewrite_optional(source: str) -> str:
    result: list[str] = []
    quote: str | None = None
    escaped = False
    index = 0
    while index < len(source):
        character = source[index]
        if quote is not None:
            result.append(character)
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == quote:
                quote = None
            index += 1
            continue
        if character in ("'", '"'):
            quote = character
            result.append(character)
            index += 1
            continue
        if source[index:index + 2] == "?.":
            following = source[index + 2:index + 3]
            if following in ("[", "("):
                result.append(f".{_OPTIONAL_MARKER}")
            else:
                result.append(f".{_OPTIONAL_MARKER}.")
            index += 2
            continue
        result.append(character)
        index += 1
    return "".join(result)


@lru_cache(maxsize=8192)
def parse_expression(source: str) -> ast.expr:
    """Parse and validate an expression, reusing trees for identical source.

    The cache is keyed by the normalized source text, so editing a source line
    produces a new key automatically; no cross-run invalidation is required. The
    returned tree is treated as immutable by every caller, so sharing it is safe.
    """
    normalized = _normalize(_rewrite_optional(_rewrite_coalesce(source)))
    try:
        if normalized.strip().startswith("await "):
            wrapper = ast.parse(
                "async def __yuba_await__():\n"
                f"    return {normalized}",
                mode="exec",
            )
            function = wrapper.body[0]
            if not isinstance(function, ast.AsyncFunctionDef):
                raise SyntaxError("Invalid await expression.")
            statement = function.body[0]
            if not isinstance(statement, ast.Return):
                raise SyntaxError("Invalid await expression.")
            expression = statement.value
        else:
            expression = ast.parse(normalized, mode="eval").body
    except SyntaxError as error:
        raise SyntaxError(f"Invalid expression: {error.msg}.") from error

    def validate(node: ast.AST) -> None:
        if isinstance(node, ast.Constant):
            if not isinstance(node.value, (str, int, float, bool, type(None))):
                raise SyntaxError("Unsupported literal in expression.")
            return
        if isinstance(node, ast.Name):
            return
        if isinstance(node, ast.Await):
            validate(node.value)
            return
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            for item in node.elts:
                validate(item)
            return
        if isinstance(node, ast.Starred):
            validate(node.value)
            return
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if key is not None:
                    validate(key)
                validate(value)
            return
        if isinstance(node, ast.JoinedStr):
            for value in node.values:
                validate(value)
            return
        if isinstance(node, ast.FormattedValue):
            validate(node.value)
            if node.format_spec is not None:
                validate(node.format_spec)
            if node.conversion not in (-1, ord("s"), ord("r"), ord("a")):
                raise SyntaxError("Unsupported conversion in f-string.")
            return
        if isinstance(node, ast.ListComp):
            if (
                len(node.generators) != 1
                or not isinstance(node.generators[0].target, ast.Name)
                or node.generators[0].is_async
            ):
                raise SyntaxError(
                    "List comprehensions require one synchronous identifier target."
                )
            generator = node.generators[0]
            validate(generator.iter)
            for condition in generator.ifs:
                validate(condition)
            validate(node.elt)
            return
        if isinstance(node, ast.UnaryOp):
            if not isinstance(node.op, (ast.UAdd, ast.USub, ast.Not)):
                raise SyntaxError("Unsupported unary operator in expression.")
            validate(node.operand)
            return
        if isinstance(node, ast.BinOp):
            if type(node.op) not in _OPERATORS:
                raise SyntaxError("Unsupported operator in expression.")
            validate(node.left)
            validate(node.right)
            return
        if isinstance(node, ast.BoolOp):
            if not isinstance(node.op, (ast.And, ast.Or)):
                raise SyntaxError("Unsupported boolean operator in expression.")
            for value in node.values:
                validate(value)
            return
        if isinstance(node, ast.Compare):
            if any(type(operation) not in _COMPARISONS for operation in node.ops):
                raise SyntaxError("Unsupported comparison in expression.")
            validate(node.left)
            for comparator in node.comparators:
                validate(comparator)
            return
        if isinstance(node, ast.Attribute):
            validate(node.value)
            return
        if isinstance(node, ast.Subscript):
            validate(node.value)
            validate(node.slice)
            return
        if isinstance(node, ast.Slice):
            for value in (node.lower, node.upper, node.step):
                if value is not None:
                    validate(value)
            return
        if isinstance(node, ast.Lambda):
            if (
                node.args.vararg is not None
                or node.args.kwarg is not None
                or node.args.kwonlyargs
                or node.args.posonlyargs
                or node.args.defaults
            ):
                raise SyntaxError(
                    "Anonymous functions require simple positional parameters."
                )
            for argument in node.args.args:
                if argument.annotation is not None:
                    raise SyntaxError(
                        "Anonymous function parameters cannot have annotations."
                    )
            validate(node.body)
            return
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Lambda):
                validate(node.func)
            elif isinstance(node.func, ast.Attribute):
                validate(node.func.value)
            else:
                name = _callable_name(node.func)
                if name is None:
                    raise SyntaxError(
                        "Function calls in expressions require a name, "
                        "qualified name, method receiver, or anonymous function."
                    )
            name = (
                _callable_name(node.func)
                if not isinstance(node.func, ast.Attribute)
                else None
            )
            if name == "range" and (
                node.keywords or not 1 <= len(node.args) <= 3
            ):
                raise SyntaxError(
                    "range() requires one to three positional arguments."
                )
            if any(isinstance(argument, ast.Starred) for argument in node.args):
                for argument in node.args:
                    if isinstance(argument, ast.Starred):
                        validate(argument.value)
                    else:
                        validate(argument)
            else:
                for argument in node.args:
                    validate(argument)
            for keyword in node.keywords:
                validate(keyword.value)
            return
        if isinstance(node, ast.Load):
            return
        raise SyntaxError("Unsupported syntax in expression.")

    validate(expression)
    return expression


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _evaluate_node(
    node: ast.expr,
    runtime: Runtime,
    local_values: dict[str, Any] | None,
) -> Any:
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (str, int, float, bool, type(None))):
            return node.value
        raise SyntaxError("Unsupported literal in expression.")
    if isinstance(node, ast.Name):
        if local_values is not None and node.id in local_values:
            return local_values[node.id]
        variable = runtime.get_var(node.id)
        if variable is None:
            raise ValueError(f"Variable '{node.id}' is not defined.")
        return variable["value"]
    if isinstance(node, ast.Await):
        if runtime.async_context_depth <= 0:
            raise SyntaxError("await requires an async function context.")
        value = _evaluate_node(node.value, runtime, local_values)
        resolve = getattr(value, "resolve", None)
        if resolve is None:
            return value
        return resolve()
    if isinstance(node, ast.List):
        return _sequence_items(node.elts, runtime, local_values)
    if isinstance(node, ast.Tuple):
        return tuple(_sequence_items(node.elts, runtime, local_values))
    if isinstance(node, ast.Set):
        return set(_sequence_items(node.elts, runtime, local_values))
    if isinstance(node, ast.Dict):
        result: dict[Any, Any] = {}
        for key, value in zip(node.keys, node.values):
            if key is None:
                expanded = _evaluate_node(value, runtime, local_values)
                if not isinstance(expanded, dict):
                    raise TypeError(
                        "Dictionary unpacking requires a dictionary."
                    )
                result.update(expanded)
            else:
                result[_evaluate_node(key, runtime, local_values)] = _evaluate_node(
                    value, runtime, local_values
                )
        return result
    if isinstance(node, ast.JoinedStr):
        return "".join(
            str(_evaluate_node(value, runtime, local_values))
            for value in node.values
        )
    if isinstance(node, ast.FormattedValue):
        value = _evaluate_node(node.value, runtime, local_values)
        if node.conversion == ord("s"):
            value = str(value)
        elif node.conversion == ord("r"):
            value = repr(value)
        elif node.conversion == ord("a"):
            value = ascii(value)
        elif node.conversion != -1:
            raise SyntaxError("Unsupported conversion in f-string.")
        format_spec = (
            _evaluate_node(node.format_spec, runtime, local_values)
            if node.format_spec is not None else ""
        )
        return format(value, format_spec)
    if isinstance(node, ast.ListComp):
        generator = node.generators[0]
        iterable = _evaluate_node(generator.iter, runtime, local_values)
        result = []
        for value in iterable:
            comprehension_values = dict(local_values or ())
            comprehension_values[generator.target.id] = value
            include_value = True
            for condition in generator.ifs:
                condition_value = _evaluate_node(
                    condition, runtime, comprehension_values
                )
                if not isinstance(condition_value, bool):
                    raise TypeError(
                        "List comprehension conditions must evaluate to booleans."
                    )
                if not condition_value:
                    include_value = False
                    break
            if include_value:
                result.append(
                    _evaluate_node(node.elt, runtime, comprehension_values)
                )
        return result
    if isinstance(node, ast.Attribute):
        if (
            isinstance(node.value, ast.Attribute)
            and node.value.attr == _OPTIONAL_MARKER
        ):
            base = _evaluate_node(node.value.value, runtime, local_values)
            if base is None:
                return None
            return _read_attribute(base, node.attr)
        return _read_attribute(
            _evaluate_node(node.value, runtime, local_values), node.attr
        )
    if isinstance(node, ast.Subscript):
        if (
            isinstance(node.value, ast.Attribute)
            and node.value.attr == _OPTIONAL_MARKER
        ):
            source = _evaluate_node(node.value.value, runtime, local_values)
            if source is None:
                return None
        else:
            source = _evaluate_node(node.value, runtime, local_values)
        if isinstance(node.slice, ast.Slice):
            start = (
                _evaluate_node(node.slice.lower, runtime, local_values)
                if node.slice.lower is not None else None
            )
            stop = (
                _evaluate_node(node.slice.upper, runtime, local_values)
                if node.slice.upper is not None else None
            )
            step = (
                _evaluate_node(node.slice.step, runtime, local_values)
                if node.slice.step is not None else None
            )
            return _read_slice(source, start, stop, step)
        return _read_index(
            source, _evaluate_node(node.slice, runtime, local_values)
        )
    if isinstance(node, ast.Lambda):
        parameters = tuple(argument.arg for argument in node.args.args)
        closure = dict(local_values or ())

        def invoke(*arguments: Any) -> Any:
            values = dict(closure)
            values.update(zip(parameters, arguments))
            return _evaluate_node(node.body, runtime, values)

        return LambdaValue(parameters, invoke)
    if isinstance(node, ast.Call):
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == _OPTIONAL_MARKER
        ):
            function_value = _evaluate_node(
                node.func.value, runtime, local_values
            )
            if function_value is None:
                return None
            arguments, keyword_arguments = _call_arguments(
                node, runtime, local_values
            )
            if keyword_arguments:
                raise TypeError(
                    "Optional calls do not accept named arguments."
                )
            if not callable(function_value):
                raise TypeError("Optional call target is not callable.")
            return function_value(*arguments)
        if (
            isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Attribute)
            and node.func.value.attr == _OPTIONAL_MARKER
        ):
            receiver = _evaluate_node(
                node.func.value.value, runtime, local_values
            )
            if receiver is None:
                return None
            arguments, keyword_arguments = _call_arguments(
                node, runtime, local_values
            )
            method = _method(runtime, receiver, node.func.attr)
            _validate_mutation(
                runtime, receiver, node.func.attr, arguments
            )
            return method(*arguments, **keyword_arguments)
        if isinstance(node.func, ast.Lambda):
            function_value = _evaluate_node(node.func, runtime, local_values)
            arguments, keyword_arguments = _call_arguments(
                node, runtime, local_values
            )
            if keyword_arguments:
                raise TypeError(
                    "Anonymous functions do not accept named arguments."
                )
            return function_value(*arguments)
        if isinstance(node.func, ast.Attribute):
            dotted = _callable_name(node.func)
            first = dotted.split(".")[0] if dotted else None
            if dotted is not None and (
                first is None or runtime.get_var(first) is None
            ):
                name = dotted
            else:
                receiver = _evaluate_node(
                    node.func.value, runtime, local_values
                )
                arguments, keyword_arguments = _call_arguments(
                    node, runtime, local_values
                )
                method = _method(runtime, receiver, node.func.attr)
                _validate_mutation(
                    runtime, receiver, node.func.attr, arguments
                )
                return method(*arguments, **keyword_arguments)
        else:
            name = _callable_name(node.func)
            assert name is not None
        if name == "set" and not node.args and not node.keywords:
            return set()
        if name == "__yl_coalesce":
            if (
                len(node.args) != 2
                or node.keywords
            ):
                raise SyntaxError(
                    "Null-coalescing requires two operands."
                )
            left_value = _evaluate_node(node.args[0], runtime, local_values)
            if left_value is not None:
                return left_value
            return _evaluate_node(node.args[1], runtime, local_values)
        arguments, keyword_arguments = _call_arguments(
            node, runtime, local_values
        )
        if name == "range":
            if keyword_arguments:
                raise TypeError("range() does not accept named arguments.")
            return range(*arguments)
        if local_values is not None and name in local_values and isinstance(
            local_values[name], LambdaValue
        ):
            if keyword_arguments:
                raise TypeError(
                    "Anonymous functions do not accept named arguments."
                )
            return local_values[name](*arguments)
        variable = runtime.get_var(name)
        if variable is not None and isinstance(
            variable["value"], LambdaValue
        ):
            if keyword_arguments:
                raise TypeError(
                    "Anonymous functions do not accept named arguments."
                )
            return variable["value"](*arguments)
        if runtime.resolve_function(name) is None and name in (
            "map", "filter", "sorted",
        ):
            return _expression_collection_builtin(
                name, arguments, keyword_arguments, runtime
            )
        invoker = runtime.function_invoker
        if invoker is None:
            from .interpreter import _invoke_function

            invoker = lambda function_name, args, kwargs: _invoke_function(
                function_name, args, runtime, kwargs
            )
        return invoker(name, arguments, keyword_arguments)
    if isinstance(node, ast.UnaryOp):
        value = _evaluate_node(node.operand, runtime, local_values)
        if isinstance(node.op, ast.UAdd) and _number(value):
            return value
        if isinstance(node.op, ast.USub) and _number(value):
            return -value
        if isinstance(node.op, ast.Not) and isinstance(value, bool):
            return not value
        raise TypeError("Unary operators require a number or boolean.")
    if isinstance(node, ast.BinOp):
        left = _evaluate_node(node.left, runtime, local_values)
        right = _evaluate_node(node.right, runtime, local_values)
        if type(left) is int and type(right) is int:
            operation_type = type(node.op)
            if operation_type is ast.Add:
                return left + right
            if operation_type is ast.Sub:
                return left - right
            if operation_type is ast.Mult:
                return left * right
            if operation_type is ast.Div:
                return left / right
            if operation_type is ast.FloorDiv:
                return left // right
            if operation_type is ast.Mod:
                return left % right
            if operation_type is ast.Pow:
                return left ** right
        operation = _OPERATORS.get(type(node.op))
        if operation is None:
            raise SyntaxError("Unsupported operator in expression.")
        if not _number(left) or not _number(right):
            raise TypeError("Arithmetic operators require numeric operands.")
        result = operation(left, right)
        if not _number(result):
            raise TypeError("Arithmetic result is outside the supported numeric types.")
        return result
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            for item in node.values:
                value = _evaluate_node(item, runtime, local_values)
                if not isinstance(value, bool):
                    raise TypeError("Boolean operators require boolean operands.")
                if not value:
                    return False
            return True
        if isinstance(node.op, ast.Or):
            for item in node.values:
                value = _evaluate_node(item, runtime, local_values)
                if not isinstance(value, bool):
                    raise TypeError("Boolean operators require boolean operands.")
                if value:
                    return True
            return False
        raise SyntaxError("Unsupported boolean operator in expression.")
    if isinstance(node, ast.Compare):
        left = _evaluate_node(node.left, runtime, local_values)
        for operation_node, comparator in zip(node.ops, node.comparators):
            right = _evaluate_node(comparator, runtime, local_values)
            operation_type = type(operation_node)
            if type(left) is int and type(right) is int:
                if operation_type is ast.Eq:
                    matched = left == right
                elif operation_type is ast.NotEq:
                    matched = left != right
                elif operation_type is ast.Lt:
                    matched = left < right
                elif operation_type is ast.LtE:
                    matched = left <= right
                elif operation_type is ast.Gt:
                    matched = left > right
                elif operation_type is ast.GtE:
                    matched = left >= right
                else:
                    raise SyntaxError("Unsupported comparison in expression.")
            else:
                operation = _COMPARISONS.get(operation_type)
                if operation is None:
                    raise SyntaxError("Unsupported comparison in expression.")
                matched = operation(left, right)
            if not matched:
                return False
            left = right
        return True
    raise SyntaxError("Unsupported value in expression.")


def evaluate_expression(source: str, runtime: Runtime) -> Any:
    if _NATIVE is not None:
        plan = _compile_native_expression(source)
        if plan is not None:
            result = _NATIVE.eval_expression(plan, runtime)
            if result is not _NATIVE_FALLBACK:
                return result
    return _evaluate_node(parse_expression(source), runtime, None)
