"""Bytecode compiler, VM, and safe on-disk cache for YubaLANG 1.5.

The bytecode engine is an experimental alternative to the tree-walking
interpreter. It lowers already-tokenized command lines and parsed expression
trees into a compact instruction stream with source maps. The interpreter
remains the authoritative reference engine and is used automatically whenever a
program cannot be compiled or when a cache entry is invalid.

Cache artifacts are JSON derived data. They contain no executable Python, no
pickle payloads, and no installation metadata. Loading validates the format,
versions, source hash, instruction shape, and an integrity digest before use;
anything else is ignored and the source is compiled or interpreted again.
"""

from __future__ import annotations

import ast
import hashlib
import json
import operator
import os
from dataclasses import dataclass, field
from enum import IntEnum
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Sequence

from .expressions import (
    _method,
    _number,
    _read_attribute,
    _read_index,
    _read_slice,
    _validate_mutation,
    evaluate_expression,
    parse_expression,
)
from .patterns import parse_pattern, unpack_pattern
from .runtime import LambdaValue, Runtime
from .string_builtins import resolve
from .syntax import tokenize_line
from .type_system import parse_type


BYTECODE_VERSION = 1
BYTECODE_SCHEMA_VERSION = 1
CACHE_FORMAT_VERSION = 1
ENGINES = ("auto", "interpreter", "bytecode")
CACHE_DIR_ENV = "YUBALANG_CACHE_DIR"
DISABLE_CACHE_ENV = "YUBALANG_NO_BYTECODE_CACHE"
_MISSING = object()
_OPTIONAL_MARKER = "__yl_optional__"


class Op(IntEnum):
    """Bytecode opcodes. Numeric values are part of the cache format."""

    NOP = 0
    LINE = 1
    LOAD_CONST = 2
    LOAD_NAME = 3
    LOAD_RESOLVE = 4
    STORE_ASSIGN = 5
    BINARY = 6
    UNARY = 7
    COMPARE = 8
    JUMP = 9
    JUMP_IF_FALSE = 10
    JUMP_IF_FALSE_OR_POP = 11
    JUMP_IF_TRUE_OR_POP = 12
    CHECK_BOOL = 13
    POP = 14
    DUP = 15
    BUILD_LIST = 16
    BUILD_TUPLE = 17
    BUILD_SET = 18
    BUILD_DICT = 19
    BUILD_STRING = 20
    LOAD_ATTR = 21
    LOAD_INDEX = 22
    LOAD_SLICE = 23
    FORMAT_VALUE = 24
    LOAD_RECEIVER = 25
    CALL_METHOD_OR_FUNC = 26
    CALL_METHOD = 27
    CALL_NAME_EXPR = 28
    CALL_RANGE = 29
    EVAL_SOURCE = 30
    RAW_LINES = 31
    RETURN = 32
    YIELD = 33
    ENTER_SCOPE = 34
    POP_SCOPE = 35
    RECORD_BRANCH = 36
    LOOP_PUSH = 37
    LOOP_POP = 38
    FOR_ITER_INIT = 39
    FOR_ITER_NEXT = 40
    FOR_COUNT_INIT = 41
    FOR_COUNT_NEXT = 42
    BIND_LOOP_NAME = 43
    BIND_LOOP_PATTERN = 44
    CALL_FUNC = 45
    LIST_APPEND = 46
    DICT_INSERT = 47


_OP_VALUES = tuple(int(op) for op in Op)


class BytecodeCompileFallback(Exception):
    """Internal signal that the interpreter should execute a program."""


class _ExpressionFallback(Exception):
    """Internal signal that one expression should use EVAL_SOURCE."""


@dataclass(frozen=True)
class Instruction:
    """One instruction and the source line it belongs to."""

    op: Op
    arg: Any = None
    line: int = 1


@dataclass(frozen=True)
class SourceMapEntry:
    """Maps an instruction index to a 1-based source line number."""

    instruction: int
    line: int


@dataclass(frozen=True)
class BytecodeProgram:
    """A compiled top-level program or function body."""

    instructions: tuple[Instruction, ...]
    constants: tuple[Any, ...]
    source_name: str
    source_by_line: dict[int, str] = field(
        default_factory=dict, repr=False, compare=False
    )
    source_hash: str = ""
    bytecode_version: int = BYTECODE_VERSION
    schema_version: int = BYTECODE_SCHEMA_VERSION
    runtime_version: str = ""
    language_version: str = ""
    source_map: tuple[SourceMapEntry, ...] = ()

    def to_artifact(self) -> dict[str, Any]:
        payload = {
            "constants": list(self.constants),
            "instructions": [
                [int(item.op), item.arg, item.line]
                for item in self.instructions
            ],
            "source_map": [
                [entry.instruction, entry.line] for entry in self.source_map
            ],
        }
        artifact = {
            "schema_version": self.schema_version,
            "cache_format_version": CACHE_FORMAT_VERSION,
            "bytecode_version": self.bytecode_version,
            "runtime_version": self.runtime_version,
            "language_version": self.language_version,
            "source_hash": self.source_hash,
            **payload,
        }
        artifact["program_hash"] = _artifact_digest(payload)
        return artifact


_BINOP_CODES = {
    ast.Add: 0,
    ast.Sub: 1,
    ast.Mult: 2,
    ast.Div: 3,
    ast.FloorDiv: 4,
    ast.Mod: 5,
    ast.Pow: 6,
}
_BINOP_FUNCTIONS: tuple[Callable[[Any, Any], Any], ...] = (
    operator.add,
    operator.sub,
    operator.mul,
    operator.truediv,
    operator.floordiv,
    operator.mod,
    operator.pow,
)
_CMP_CODES = {
    ast.Eq: 0,
    ast.NotEq: 1,
    ast.Lt: 2,
    ast.LtE: 3,
    ast.Gt: 4,
    ast.GtE: 5,
}
_CMP_FUNCTIONS: tuple[Callable[[Any, Any], bool], ...] = (
    operator.eq,
    operator.ne,
    operator.lt,
    operator.le,
    operator.gt,
    operator.ge,
)
_UNOP_CODES = {ast.UAdd: 0, ast.USub: 1, ast.Not: 2}
_COMPOUND_ASSIGN = frozenset({
    "+=", "-=", "*=", "/=", "//=", "%=", "**=", "&=", "|=", "^=", "<<=", ">>=",
})


class _LabelRef(tuple):
    def __new__(cls, label: int) -> "_LabelRef":
        return tuple.__new__(cls, ("label", label))


class _Compiler:
    """Lower already-parsed command/expression nodes to bytecode."""

    def __init__(
        self,
        lines: Sequence[str],
        line_numbers: Sequence[int],
        source_name: str,
    ) -> None:
        self.lines = list(lines)
        self.line_numbers = list(line_numbers)
        self.source_name = source_name
        self.instructions: list[Instruction] = []
        self.constants: list[Any] = []
        self._constant_indices: dict[tuple[type, Any], int] = {}
        self._labels: list[int | None] = []
        self._scope_depth = 0
        self._scope_lines: list[int] = []
        self._loops: list[dict[str, Any]] = []

    # -- emission helpers -------------------------------------------------
    def emit(self, op: Op, arg: Any = None, line: int = 1) -> None:
        self.instructions.append(Instruction(op, arg, line))

    def label(self) -> int:
        self._labels.append(None)
        return len(self._labels) - 1

    def mark(self, label: int) -> None:
        self._labels[label] = len(self.instructions)

    def jump(self, op: Op, label: int, line: int) -> None:
        self.emit(op, _LabelRef(label), line)

    def constant_index(self, value: Any) -> int:
        key = (type(value), value)
        existing = self._constant_indices.get(key)
        if existing is not None:
            return existing
        index = len(self.constants)
        self.constants.append(value)
        self._constant_indices[key] = index
        return index

    def line_hook(self, line: int) -> None:
        self.emit(Op.LINE, None, line)

    def enter_scope(self, line: int) -> None:
        self.emit(Op.ENTER_SCOPE, None, line)
        self._scope_depth += 1
        self._scope_lines.append(line)

    def leave_scope(self, line: int) -> None:
        scope_line = self._scope_lines.pop() if self._scope_lines else line
        self.emit(Op.POP_SCOPE, None, scope_line)
        self._scope_depth -= 1

    def emit_cleanup_to(self, depth: int, line: int = 1) -> None:
        count = max(0, self._scope_depth - depth)
        for offset in range(count):
            index = len(self._scope_lines) - 1 - offset
            scope_line = self._scope_lines[index] if index >= 0 else line
            self.emit(Op.POP_SCOPE, None, scope_line)

    # -- top-level compilation -------------------------------------------
    def compile(self) -> BytecodeProgram:
        self._compile_range()
        patched = tuple(
            Instruction(
                instruction.op,
                self._resolve_labels(instruction.arg),
                instruction.line,
            )
            for instruction in self.instructions
        )
        source_by_line = {
            line_number: source_line
            for source_line, line_number in zip(self.lines, self.line_numbers)
        }
        source_map = tuple(
            SourceMapEntry(index, instruction.line)
            for index, instruction in enumerate(patched)
        )
        runtime_version, language_version = _current_versions()
        return BytecodeProgram(
            patched,
            tuple(self.constants),
            self.source_name,
            source_by_line,
            _source_hash(self.lines),
            BYTECODE_VERSION,
            BYTECODE_SCHEMA_VERSION,
            runtime_version,
            language_version,
            source_map,
        )

    def _resolve_labels(self, value: Any) -> Any:
        if isinstance(value, _LabelRef):
            target = self._labels[value[1]]
            if target is None:
                raise BytecodeCompileFallback("unresolved bytecode label")
            return target
        if isinstance(value, list):
            return [self._resolve_labels(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self._resolve_labels(item) for item in value)
        return value

    def _compile_sublines(
        self, lines: Sequence[str], line_numbers: Sequence[int]
    ) -> None:
        saved_lines = self.lines
        saved_numbers = self.line_numbers
        self.lines = list(lines)
        self.line_numbers = list(line_numbers)
        try:
            self._compile_range()
        finally:
            self.lines = saved_lines
            self.line_numbers = saved_numbers

    def _compile_range(self) -> None:
        index = 0
        while index < len(self.lines):
            source_line = self.lines[index]
            stripped = source_line.strip()
            line_number = self.line_numbers[index]
            if not stripped or stripped.startswith("#"):
                index += 1
                continue
            try:
                parts = tokenize_line(stripped)
            except SyntaxError:
                self._emit_raw(index, index + 1)
                index += 1
                continue
            if not parts:
                index += 1
                continue
            command = parts[0]

            if command == "if":
                index = self._compile_if(index, parts)
                continue
            if command == "loop" and len(parts) >= 3 and parts[1] in ("for", "while"):
                index = self._compile_loop(index, parts)
                continue
            if command == "return":
                self._compile_return(index, parts)
                index += 1
                continue
            if command == "yield":
                self._compile_yield(index, parts)
                index += 1
                continue
            if command in ("break", "continue"):
                self._compile_break_continue(index, command)
                index += 1
                continue
            if command == "set" and self._try_compile_set(index, parts):
                index += 1
                continue
            if command == "list" and len(parts) == 4 and parts[1] == "append":
                self.line_hook(line_number)
                self.emit(Op.LIST_APPEND, [parts[2], parts[3]], line_number)
                index += 1
                continue
            if command == "func" and (
                (len(parts) >= 3 and parts[1] == "define")
                or (len(parts) >= 4 and parts[1:3] == ("private", "define"))
            ):
                end = self._scan_func_definition(index)
                self._emit_raw(index, end)
                index = end
                continue
            if command == "func" and len(parts) >= 3 and parts[1] == "call":
                self.line_hook(line_number)
                self.emit(Op.CALL_FUNC, list(parts), line_number)
                index += 1
                continue
            if command == "record" and len(parts) >= 4 and parts[1] in (
                "method",
                "constructor",
            ):
                end = self._scan_record_member(index, parts[1])
                self._emit_raw(index, end)
                index = end
                continue
            if command == "try":
                end = self._scan_nested(index, "try", "endtry")
                self._emit_raw(index, end)
                index = end
                continue
            if command == "match":
                end = self._scan_nested(index, "match", "endmatch")
                self._emit_raw(index, end)
                index = end
                continue
            if command == "defer" and len(parts) == 1:
                end = self._scan_nested(index, "defer", "enddefer")
                self._emit_raw(index, end)
                index = end
                continue
            if command == "test":
                end = self._scan_nested(index, "test", "endtest")
                self._emit_raw(index, end)
                index = end
                continue
            self._emit_raw(index, index + 1)
            index += 1

    def _emit_raw(self, start: int, end: int) -> None:
        raw_lines = list(self.lines[start:end])
        raw_numbers = list(self.line_numbers[start:end])
        self.emit(
            Op.RAW_LINES,
            [raw_lines, raw_numbers],
            raw_numbers[0] if raw_numbers else 1,
        )

    # -- block scanners ---------------------------------------------------
    def _parts_at(self, index: int) -> tuple[str, ...]:
        stripped = self.lines[index].strip()
        if not stripped:
            return ()
        try:
            return tokenize_line(stripped)
        except SyntaxError as error:
            raise BytecodeCompileFallback(str(error)) from error

    def _scan_func_definition(self, start: int) -> int:
        depth = 1
        index = start + 1
        while index < len(self.lines):
            stripped = self.lines[index].strip()
            if stripped.startswith(("func define ", "func private define ")):
                depth += 1
            elif stripped == "endfunc":
                depth -= 1
                if depth == 0:
                    return index + 1
            index += 1
        raise BytecodeCompileFallback("missing endfunc")

    def _scan_record_member(self, start: int, kind: str) -> int:
        terminator = "endmethod" if kind == "method" else "endconstructor"
        index = start + 1
        while index < len(self.lines):
            if self.lines[index].strip() == terminator:
                return index + 1
            index += 1
        raise BytecodeCompileFallback(f"missing {terminator}")

    def _scan_nested(self, start: int, opener: str, closer: str) -> int:
        depth = 1
        index = start + 1
        while index < len(self.lines):
            parts = self._parts_at(index)
            command = parts[0] if parts else ""
            if command == opener:
                depth += 1
            elif command == closer:
                depth -= 1
                if depth == 0:
                    return index + 1
            index += 1
        raise BytecodeCompileFallback(f"missing {closer}")

    # -- control flow -----------------------------------------------------
    def _compile_if(self, start: int, parts: tuple[str, ...]) -> int:
        if len(parts) < 2:
            raise BytecodeCompileFallback("invalid if header")
        if_line = self.line_numbers[start]
        branches: list[tuple[str | None, list[str], list[int], int]] = [
            (" ".join(parts[1:]), [], [], if_line)
        ]
        depth = 1
        index = start + 1
        while index < len(self.lines):
            source_line = self.lines[index]
            stripped = source_line.strip()
            parts = self._parts_at(index)
            command = parts[0] if parts else ""
            line_number = self.line_numbers[index]
            if command == "if":
                depth += 1
                branches[-1][1].append(source_line)
                branches[-1][2].append(line_number)
            elif command == "endif":
                depth -= 1
                if depth == 0:
                    break
                branches[-1][1].append(source_line)
                branches[-1][2].append(line_number)
            elif depth == 1 and command == "elseif":
                if len(parts) < 2:
                    raise BytecodeCompileFallback("invalid elseif header")
                branches.append((
                    " ".join(parts[1:]), [], [], line_number,
                ))
            elif depth == 1 and command == "else":
                branches.append((None, [], [], line_number))
            else:
                branches[-1][1].append(source_line)
                branches[-1][2].append(line_number)
            index += 1
        else:
            raise BytecodeCompileFallback("missing endif")

        self.line_hook(if_line)
        end_label = self.label()
        for branch_index, (condition, body, body_numbers, branch_line) in enumerate(
            branches
        ):
            next_label: int | None = None
            if condition is not None:
                self._compile_expression_source(condition, if_line)
                self.emit(Op.CHECK_BOOL, None, if_line)
                next_label = self.label()
                self.jump(Op.JUMP_IF_FALSE, next_label, if_line)
            self.emit(Op.RECORD_BRANCH, branch_line, branch_line)
            self.enter_scope(if_line)
            self._compile_sublines(body, body_numbers)
            self.leave_scope(if_line)
            if branch_index < len(branches) - 1:
                self.jump(Op.JUMP, end_label, branch_line)
                assert next_label is not None
                self.mark(next_label)
            elif next_label is not None:
                self.mark(next_label)
        self.mark(end_label)
        return index + 1

    def _compile_loop(self, start: int, parts: tuple[str, ...]) -> int:
        loop_line = self.line_numbers[start]
        loop_type = parts[1]
        condition_source = " ".join(parts[2:])
        body: list[str] = []
        body_numbers: list[int] = []
        depth = 1
        index = start + 1
        while index < len(self.lines):
            stripped = self.lines[index].strip()
            if stripped.startswith(("loop for ", "loop while ")):
                depth += 1
            elif stripped == "endloop":
                depth -= 1
                if depth == 0:
                    break
            body.append(self.lines[index])
            body_numbers.append(self.line_numbers[index])
            index += 1
        else:
            raise BytecodeCompileFallback("missing endloop")

        if loop_type == "for":
            in_index = next(
                (
                    position
                    for position in range(2, len(parts))
                    if parts[position] == "in"
                ),
                None,
            )
            if in_index is not None:
                target_source = " ".join(parts[2:in_index])
                iterable_source = " ".join(parts[in_index + 1:])
                if not target_source or not iterable_source:
                    raise BytecodeCompileFallback("invalid loop for header")
                try:
                    parse_pattern(target_source, "loop target")
                except (SyntaxError, ValueError) as error:
                    raise BytecodeCompileFallback(str(error)) from error
                self.line_hook(loop_line)
                self._compile_expression_source(iterable_source, loop_line)
                self.enter_scope(loop_line)
                check_label = self.label()
                exit_label = self.label()
                self.emit(Op.LOOP_PUSH, [_LabelRef(exit_label), _LabelRef(check_label)], loop_line)
                self.emit(Op.FOR_ITER_INIT, None, loop_line)
                self._loops.append({
                    "scope_depth": self._scope_depth,
                    "break": exit_label,
                    "continue": check_label,
                })
                self.mark(check_label)
                self.jump(Op.FOR_ITER_NEXT, exit_label, loop_line)
                if target_source.isidentifier():
                    self.emit(Op.BIND_LOOP_NAME, target_source, loop_line)
                else:
                    self.emit(Op.BIND_LOOP_PATTERN, target_source, loop_line)
                self._compile_sublines(body, body_numbers)
                self.jump(Op.JUMP, check_label, loop_line)
                self._loops.pop()
                self.mark(exit_label)
                self.emit(Op.LOOP_POP, None, loop_line)
                self.leave_scope(loop_line)
                return index + 1

            self.line_hook(loop_line)
            self._compile_expression_source(condition_source, loop_line)
            self.enter_scope(loop_line)
            check_label = self.label()
            exit_label = self.label()
            self.emit(Op.LOOP_PUSH, [_LabelRef(exit_label), _LabelRef(check_label)], loop_line)
            self.emit(Op.FOR_COUNT_INIT, None, loop_line)
            self._loops.append({
                "scope_depth": self._scope_depth,
                "break": exit_label,
                "continue": check_label,
            })
            self.mark(check_label)
            self.jump(Op.FOR_COUNT_NEXT, exit_label, loop_line)
            self._compile_sublines(body, body_numbers)
            self.jump(Op.JUMP, check_label, loop_line)
            self._loops.pop()
            self.mark(exit_label)
            self.emit(Op.LOOP_POP, None, loop_line)
            self.leave_scope(loop_line)
            return index + 1

        self.line_hook(loop_line)
        self.enter_scope(loop_line)
        check_label = self.label()
        exit_label = self.label()
        self.emit(Op.LOOP_PUSH, [_LabelRef(exit_label), _LabelRef(check_label)], loop_line)
        self._loops.append({
            "scope_depth": self._scope_depth,
            "break": exit_label,
            "continue": check_label,
        })
        self.mark(check_label)
        self._compile_expression_source(condition_source, loop_line)
        self.emit(Op.CHECK_BOOL, None, loop_line)
        self.jump(Op.JUMP_IF_FALSE, exit_label, loop_line)
        self._compile_sublines(body, body_numbers)
        self.jump(Op.JUMP, check_label, loop_line)
        self._loops.pop()
        self.mark(exit_label)
        self.emit(Op.LOOP_POP, None, loop_line)
        self.leave_scope(loop_line)
        return index + 1

    def _compile_break_continue(self, index: int, command: str) -> None:
        line_number = self.line_numbers[index]
        if not self._loops:
            self._emit_raw(index, index + 1)
            return
        self.line_hook(line_number)
        loop = self._loops[-1]
        self.emit_cleanup_to(loop["scope_depth"], line_number)
        target = loop["break"] if command == "break" else loop["continue"]
        self.jump(Op.JUMP, target, line_number)

    def _compile_return(self, index: int, parts: tuple[str, ...]) -> None:
        line_number = self.line_numbers[index]
        self.line_hook(line_number)
        if len(parts) > 1:
            self._compile_expression_source(" ".join(parts[1:]), line_number)
            self.emit(Op.RETURN, True, line_number)
        else:
            self.emit(Op.LOAD_CONST, self.constant_index(None), line_number)
            self.emit(Op.RETURN, False, line_number)

    def _compile_yield(self, index: int, parts: tuple[str, ...]) -> None:
        line_number = self.line_numbers[index]
        self.line_hook(line_number)
        if len(parts) > 1:
            self._compile_expression_source(" ".join(parts[1:]), line_number)
        else:
            self.emit(Op.LOAD_CONST, self.constant_index(None), line_number)
        self.emit(Op.YIELD, None, line_number)

    # -- compiled command statements -------------------------------------
    def _try_compile_set(self, index: int, parts: tuple[str, ...]) -> bool:
        if any(token in _COMPOUND_ASSIGN for token in parts[2:]):
            return False
        if "=" not in parts[1:]:
            return False
        equal_index = parts.index("=", 1)
        target_source = " ".join(parts[1:equal_index])
        value_source = " ".join(parts[equal_index + 1:])
        if not target_source.isidentifier() or not value_source:
            return False
        line_number = self.line_numbers[index]
        self.line_hook(line_number)
        self._compile_expression_source(value_source, line_number)
        self.emit(Op.STORE_ASSIGN, target_source, line_number)
        return True

    # -- expression lowering ---------------------------------------------
    def _compile_expression_source(self, source: str, line: int) -> None:
        start = len(self.instructions)
        try:
            node = parse_expression(source)
            self._compile_expression(node, line)
        except Exception:
            del self.instructions[start:]
            self.emit(Op.EVAL_SOURCE, source, line)

    def _compile_expression(self, node: ast.expr, line: int) -> None:
        if isinstance(node, ast.Constant):
            if not isinstance(node.value, (str, int, float, bool, type(None))):
                raise _ExpressionFallback()
            self.emit(Op.LOAD_CONST, self.constant_index(node.value), line)
            return
        if isinstance(node, ast.Name):
            self.emit(Op.LOAD_NAME, node.id, line)
            return
        if isinstance(node, ast.List):
            self._compile_sequence(node.elts, line)
            self.emit(Op.BUILD_LIST, len(node.elts), line)
            return
        if isinstance(node, ast.Tuple):
            self._compile_sequence(node.elts, line)
            self.emit(Op.BUILD_TUPLE, len(node.elts), line)
            return
        if isinstance(node, ast.Set):
            self._compile_sequence(node.elts, line)
            self.emit(Op.BUILD_SET, len(node.elts), line)
            return
        if isinstance(node, ast.Dict):
            if any(key is None for key in node.keys):
                raise _ExpressionFallback()
            # The reference evaluator assigns ``result[key_expr] = value_expr``
            # in Python, which evaluates the value before the key and inserts
            # each pair before evaluating the next pair. Match that exact order.
            self.emit(Op.BUILD_DICT, 0, line)
            for key, value in zip(node.keys, node.values):
                assert key is not None
                self._compile_expression(value, line)
                self._compile_expression(key, line)
                self.emit(Op.DICT_INSERT, None, line)
            return
        if isinstance(node, ast.JoinedStr):
            count = 0
            for value in node.values:
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    self.emit(Op.LOAD_CONST, self.constant_index(value.value), line)
                    count += 1
                elif isinstance(value, ast.FormattedValue):
                    if value.format_spec is not None:
                        raise _ExpressionFallback()
                    self._compile_expression(value.value, line)
                    self.emit(Op.FORMAT_VALUE, value.conversion, line)
                    count += 1
                else:
                    raise _ExpressionFallback()
            self.emit(Op.BUILD_STRING, count, line)
            return
        if isinstance(node, ast.Attribute):
            if node.attr == _OPTIONAL_MARKER or (
                isinstance(node.value, ast.Attribute)
                and node.value.attr == _OPTIONAL_MARKER
            ):
                raise _ExpressionFallback()
            self._compile_expression(node.value, line)
            self.emit(Op.LOAD_ATTR, node.attr, line)
            return
        if isinstance(node, ast.Subscript):
            if (
                isinstance(node.value, ast.Attribute)
                and node.value.attr == _OPTIONAL_MARKER
            ):
                raise _ExpressionFallback()
            self._compile_expression(node.value, line)
            if isinstance(node.slice, ast.Slice):
                for part in (node.slice.lower, node.slice.upper, node.slice.step):
                    if part is None:
                        self.emit(Op.LOAD_CONST, self.constant_index(None), line)
                    else:
                        self._compile_expression(part, line)
                self.emit(Op.LOAD_SLICE, None, line)
            else:
                self._compile_expression(node.slice, line)
                self.emit(Op.LOAD_INDEX, None, line)
            return
        if isinstance(node, ast.UnaryOp):
            code = _UNOP_CODES.get(type(node.op))
            if code is None:
                raise _ExpressionFallback()
            self._compile_expression(node.operand, line)
            self.emit(Op.UNARY, code, line)
            return
        if isinstance(node, ast.BinOp):
            code = _BINOP_CODES.get(type(node.op))
            if code is None:
                raise _ExpressionFallback()
            self._compile_expression(node.left, line)
            self._compile_expression(node.right, line)
            self.emit(Op.BINARY, code, line)
            return
        if isinstance(node, ast.Compare):
            if len(node.ops) != 1:
                raise _ExpressionFallback()
            code = _CMP_CODES.get(type(node.ops[0]))
            if code is None:
                raise _ExpressionFallback()
            self._compile_expression(node.left, line)
            self._compile_expression(node.comparators[0], line)
            self.emit(Op.COMPARE, code, line)
            return
        if isinstance(node, ast.BoolOp):
            self._compile_boolop(node, line)
            return
        if isinstance(node, ast.Call):
            self._compile_call(node, line)
            return
        raise _ExpressionFallback()

    def _compile_sequence(self, items: list[ast.expr], line: int) -> None:
        for item in items:
            if isinstance(item, ast.Starred):
                raise _ExpressionFallback()
            self._compile_expression(item, line)

    def _compile_boolop(self, node: ast.BoolOp, line: int) -> None:
        if not isinstance(node.op, (ast.And, ast.Or)):
            raise _ExpressionFallback()
        branch = Op.JUMP_IF_FALSE_OR_POP if isinstance(node.op, ast.And) else Op.JUMP_IF_TRUE_OR_POP
        end = self.label()
        for index, value in enumerate(node.values):
            self._compile_expression(value, line)
            self.emit(Op.CHECK_BOOL, None, line)
            if index < len(node.values) - 1:
                self.jump(branch, end, line)
        self.mark(end)

    def _compile_call(self, node: ast.Call, line: int) -> None:
        if any(isinstance(argument, ast.Starred) for argument in node.args):
            raise _ExpressionFallback()
        if any(keyword.arg is None for keyword in node.keywords):
            raise _ExpressionFallback()
        func = node.func
        if isinstance(func, ast.Name):
            name = func.id
            if name in ("map", "filter", "sorted", "__yl_coalesce"):
                raise _ExpressionFallback()
            if name == "set" and not node.args and not node.keywords:
                self.emit(Op.BUILD_SET, 0, line)
                return
            if name == "range":
                for argument in node.args:
                    self._compile_expression(argument, line)
                self.emit(Op.CALL_RANGE, len(node.args), line)
                return
            for argument in node.args:
                self._compile_expression(argument, line)
            keyword_names: list[str] = []
            for keyword in node.keywords:
                assert keyword.arg is not None
                keyword_names.append(keyword.arg)
                self._compile_expression(keyword.value, line)
            self.emit(
                Op.CALL_NAME_EXPR,
                [name, len(node.args), keyword_names],
                line,
            )
            return
        if isinstance(func, ast.Attribute):
            if func.attr == _OPTIONAL_MARKER or (
                isinstance(func.value, ast.Attribute)
                and func.value.attr == _OPTIONAL_MARKER
            ):
                raise _ExpressionFallback()
            receiver = func.value
            dotted = _callable_name(func)
            keyword_names = []
            for keyword in node.keywords:
                assert keyword.arg is not None
                keyword_names.append(keyword.arg)
            if isinstance(receiver, ast.Name):
                self.emit(Op.LOAD_RECEIVER, receiver.id, line)
                for argument in node.args:
                    self._compile_expression(argument, line)
                for keyword in node.keywords:
                    self._compile_expression(keyword.value, line)
                self.emit(
                    Op.CALL_METHOD_OR_FUNC,
                    [dotted, func.attr, len(node.args), keyword_names],
                    line,
                )
                return
            if dotted is not None:
                raise _ExpressionFallback()
            self._compile_expression(receiver, line)
            for argument in node.args:
                self._compile_expression(argument, line)
            for keyword in node.keywords:
                self._compile_expression(keyword.value, line)
            self.emit(
                Op.CALL_METHOD,
                [func.attr, len(node.args), keyword_names],
                line,
            )
            return
        raise _ExpressionFallback()


def _callable_name(node: ast.expr) -> str | None:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    parts.append(node.id)
    return ".".join(reversed(parts))


def _source_hash(lines: Sequence[str]) -> str:
    digest = hashlib.sha256()
    for line in lines:
        encoded = line.encode("utf-8")
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)
    return digest.hexdigest()


def _artifact_digest(payload: dict[str, Any]) -> str:
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _current_versions() -> tuple[str, str]:
    try:
        from .version import LANGUAGE_VERSION, VERSION

        return VERSION, str(LANGUAGE_VERSION)
    except Exception:
        return "unknown", "unknown"


# ---------------------------------------------------------------------------
# Compilation and cache


@lru_cache(maxsize=256)
def _compile_cached(
    lines_tuple: tuple[str, ...],
    line_numbers_tuple: tuple[int, ...],
    source_name: str,
    allow_disk: bool,
) -> BytecodeProgram | None:
    line_numbers = list(line_numbers_tuple)
    default_mapping = tuple(line_numbers) == tuple(range(1, len(lines_tuple) + 1))
    if allow_disk and default_mapping:
        cached = load_cached_program(lines_tuple, source_name, line_numbers)
        if cached is not None:
            return cached
    try:
        program = _Compiler(lines_tuple, line_numbers, source_name).compile()
    except Exception:
        return None
    if allow_disk and default_mapping:
        save_cached_program(program)
    return program


def compile_program(
    lines: Sequence[str],
    source_name: str = "<memory>",
    line_numbers: Sequence[int] | None = None,
) -> BytecodeProgram | None:
    """Compile source lines, returning None when the interpreter must run."""
    if line_numbers is None:
        line_numbers = list(range(1, len(lines) + 1))
    if len(line_numbers) != len(lines):
        raise ValueError("Source line mapping must match the number of program lines.")
    return _compile_cached(tuple(lines), tuple(line_numbers), source_name, False)


def clear_compile_cache() -> None:
    _compile_cached.cache_clear()


def default_cache_dir() -> Path:
    configured = os.environ.get(CACHE_DIR_ENV)
    if configured:
        return Path(configured)
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("TEMP")
        if base:
            return Path(base) / "YubaLang" / "bytecode"
        return Path.home() / "AppData" / "Local" / "YubaLang" / "bytecode"
    base = os.environ.get("XDG_CACHE_HOME")
    if base:
        return Path(base) / "yubalang" / "bytecode"
    return Path.home() / ".cache" / "yubalang" / "bytecode"


def cache_file_for(lines: Sequence[str]) -> Path:
    return default_cache_dir() / f"v{BYTECODE_VERSION}" / f"{_source_hash(lines)}.json"


def cache_enabled() -> bool:
    return not bool(os.environ.get(DISABLE_CACHE_ENV))


def _is_scalar_constant(value: Any) -> bool:
    return isinstance(value, (str, int, float, bool, type(None)))


def _valid_instruction_arg(
    op: Op,
    arg: Any,
    instruction_count: int,
    constant_count: int,
    line_count: int,
) -> bool:
    def is_target(value: Any) -> bool:
        return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= instruction_count

    def is_count(value: Any) -> bool:
        return isinstance(value, int) and not isinstance(value, bool) and value >= 0

    def is_name(value: Any) -> bool:
        return isinstance(value, str)

    if op in (Op.NOP, Op.LINE, Op.CHECK_BOOL, Op.POP, Op.DUP, Op.LOAD_INDEX,
              Op.LOAD_SLICE, Op.YIELD, Op.ENTER_SCOPE, Op.POP_SCOPE,
              Op.LOOP_POP, Op.FOR_ITER_INIT, Op.FOR_COUNT_INIT,
              Op.DICT_INSERT):
        return arg is None
    if op == Op.LOAD_CONST:
        return isinstance(arg, int) and not isinstance(arg, bool) and 0 <= arg < constant_count
    if op in (Op.LOAD_NAME, Op.LOAD_RESOLVE, Op.STORE_ASSIGN, Op.BIND_LOOP_NAME,
              Op.BIND_LOOP_PATTERN, Op.LOAD_RECEIVER, Op.LOAD_ATTR):
        return is_name(arg)
    if op == Op.UNARY:
        return isinstance(arg, int) and not isinstance(arg, bool) and 0 <= arg <= 2
    if op == Op.BINARY:
        return isinstance(arg, int) and not isinstance(arg, bool) and 0 <= arg <= 6
    if op == Op.COMPARE:
        return isinstance(arg, int) and not isinstance(arg, bool) and 0 <= arg <= 5
    if op in (Op.JUMP, Op.JUMP_IF_FALSE, Op.JUMP_IF_FALSE_OR_POP,
              Op.JUMP_IF_TRUE_OR_POP, Op.FOR_ITER_NEXT, Op.FOR_COUNT_NEXT):
        return is_target(arg)
    if op in (Op.BUILD_LIST, Op.BUILD_TUPLE, Op.BUILD_SET, Op.BUILD_DICT,
              Op.BUILD_STRING, Op.CALL_RANGE):
        return is_count(arg)
    if op == Op.FORMAT_VALUE:
        return isinstance(arg, int) and not isinstance(arg, bool) and arg in (
            -1, ord("s"), ord("r"), ord("a"),
        )
    if op == Op.RETURN:
        return isinstance(arg, bool)
    if op == Op.RECORD_BRANCH:
        return isinstance(arg, int) and not isinstance(arg, bool) and 1 <= arg <= max(line_count, 1)
    if op == Op.LOOP_PUSH:
        return (
            isinstance(arg, list)
            and len(arg) == 2
            and is_target(arg[0])
            and is_target(arg[1])
        )
    if op in (Op.CALL_METHOD_OR_FUNC, Op.CALL_METHOD, Op.CALL_NAME_EXPR):
        expected = 4 if op == Op.CALL_METHOD_OR_FUNC else 3
        if not isinstance(arg, list) or len(arg) != expected:
            return False
        offset = 1 if op == Op.CALL_METHOD_OR_FUNC else 0
        if op == Op.CALL_METHOD_OR_FUNC and not (arg[0] is None or isinstance(arg[0], str)):
            return False
        if not isinstance(arg[offset], str):
            return False
        if not is_count(arg[offset + 1]):
            return False
        keywords = arg[offset + 2]
        return (
            isinstance(keywords, list)
            and all(isinstance(item, str) for item in keywords)
        )
    if op == Op.EVAL_SOURCE:
        return isinstance(arg, str)
    if op == Op.CALL_FUNC:
        return (
            isinstance(arg, list)
            and len(arg) >= 3
            and all(isinstance(item, str) for item in arg)
        )
    if op == Op.LIST_APPEND:
        return (
            isinstance(arg, list)
            and len(arg) == 2
            and all(isinstance(item, str) for item in arg)
        )
    if op == Op.RAW_LINES:
        return (
            isinstance(arg, list)
            and len(arg) == 2
            and isinstance(arg[0], list)
            and isinstance(arg[1], list)
            and len(arg[0]) == len(arg[1])
            and all(isinstance(item, str) for item in arg[0])
            and all(
                isinstance(item, int) and not isinstance(item, bool)
                and 1 <= item <= max(line_count, 1)
                for item in arg[1]
            )
        )
    return False


def _validate_cached_artifact(
    artifact: Any,
    source_hash: str,
    line_count: int,
) -> bool:
    if not isinstance(artifact, dict):
        return False
    if artifact.get("cache_format_version") != CACHE_FORMAT_VERSION:
        return False
    if artifact.get("schema_version") != BYTECODE_SCHEMA_VERSION:
        return False
    if artifact.get("bytecode_version") != BYTECODE_VERSION:
        return False
    runtime_version, language_version = _current_versions()
    if artifact.get("runtime_version") != runtime_version:
        return False
    if artifact.get("language_version") != language_version:
        return False
    if artifact.get("source_hash") != source_hash:
        return False
    constants = artifact.get("constants")
    raw_instructions = artifact.get("instructions")
    raw_map = artifact.get("source_map")
    if (
        not isinstance(constants, list)
        or not isinstance(raw_instructions, list)
        or not isinstance(raw_map, list)
    ):
        return False
    if len(raw_map) != len(raw_instructions):
        return False
    if not all(_is_scalar_constant(constant) for constant in constants):
        return False
    payload = {
        "constants": constants,
        "instructions": raw_instructions,
        "source_map": raw_map,
    }
    if artifact.get("program_hash") != _artifact_digest(payload):
        return False
    valid_ops = {int(op) for op in Op}
    for index, item in enumerate(raw_instructions):
        if not isinstance(item, list) or len(item) != 3:
            return False
        raw_op, arg, line = item
        if not isinstance(raw_op, int) or isinstance(raw_op, bool) or raw_op not in valid_ops:
            return False
        op = Op(raw_op)
        if not isinstance(line, int) or isinstance(line, bool) or not 1 <= line <= max(line_count, 1):
            return False
        if not _valid_instruction_arg(
            op, arg, len(raw_instructions), len(constants), line_count
        ):
            return False
        map_item = raw_map[index]
        if (
            not isinstance(map_item, list)
            or len(map_item) != 2
            or map_item[0] != index
            or map_item[1] != line
        ):
            return False
    return True


def load_cached_program(
    lines: Sequence[str],
    source_name: str,
    line_numbers: Sequence[int] | None = None,
) -> BytecodeProgram | None:
    """Load and validate a cache artifact; return None if it is unusable."""
    if not cache_enabled():
        return None
    if line_numbers is None:
        line_numbers = list(range(1, len(lines) + 1))
    if tuple(line_numbers) != tuple(range(1, len(lines) + 1)):
        return None
    path = cache_file_for(lines)
    try:
        artifact = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError, RecursionError):
        return None
    source_hash = _source_hash(lines)
    try:
        if not _validate_cached_artifact(artifact, source_hash, len(lines)):
            return None
    except (TypeError, ValueError, IndexError, RecursionError, OverflowError):
        return None
    try:
        constants = tuple(artifact["constants"])
        instructions = tuple(
            Instruction(Op(item[0]), item[1], item[2])
            for item in artifact["instructions"]
        )
        source_map = tuple(
            SourceMapEntry(item[0], item[1]) for item in artifact["source_map"]
        )
        runtime_version, language_version = _current_versions()
        source_by_line = {
            line_number: source_line
            for source_line, line_number in zip(lines, line_numbers)
        }
        return BytecodeProgram(
            instructions,
            constants,
            source_name,
            source_by_line,
            source_hash,
            BYTECODE_VERSION,
            BYTECODE_SCHEMA_VERSION,
            runtime_version,
            language_version,
            source_map,
        )
    except (TypeError, ValueError, IndexError):
        return None


def save_cached_program(program: BytecodeProgram) -> None:
    """Atomically write a program artifact; ignore cache/storage failures."""
    if not cache_enabled():
        return
    path = default_cache_dir() / f"v{BYTECODE_VERSION}" / f"{program.source_hash}.json"
    temporary_path: str | None = None
    try:
        import tempfile

        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{program.source_hash}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary_path = handle.name
            json.dump(program.to_artifact(), handle, ensure_ascii=False)
        os.replace(temporary_path, path)
        temporary_path = None
    except (OSError, TypeError, ValueError, RecursionError):
        pass
    finally:
        if temporary_path is not None:
            try:
                os.unlink(temporary_path)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Engine selection and execution


def validate_engine(engine: str) -> str:
    if engine not in ENGINES:
        raise ValueError(
            f"Unknown engine '{engine}'. Expected auto, interpreter, or bytecode."
        )
    return engine


def should_use_bytecode(lines: Sequence[str]) -> bool:
    """Cheap auto heuristic: compile only when a loop can amortize it.

    Straight-line scripts execute each command once, so compilation overhead
    cannot pay back on short or startup-sensitive programs. Any loop gives the
    VM repeated work to amortize that cost; the compiled program still falls
    back to the interpreter for uncompiled regions.
    """
    executable = [
        line.strip()
        for line in lines
        if line.strip() and not line.strip().startswith("#")
    ]
    if len(executable) < 2:
        return False
    return any(
        line.startswith(("loop for ", "loop while "))
        for line in executable
    )


def select_engine(
    runtime: Runtime,
    lines: Sequence[str],
    source_name: str,
    line_numbers: Sequence[int] | None = None,
    engine_override: str | None = None,
) -> str:
    engine = validate_engine(engine_override or runtime.engine)
    if engine == "interpreter":
        return "interpreter"
    if engine == "bytecode":
        return "bytecode"
    return "bytecode" if should_use_bytecode(lines) else "interpreter"


def _binary_operation(left: Any, right: Any, code: int) -> Any:
    if type(left) is int and type(right) is int:
        if code == 0:
            return left + right
        if code == 1:
            return left - right
        if code == 2:
            return left * right
        if code == 3:
            return left / right
        if code == 4:
            return left // right
        if code == 5:
            return left % right
        if code == 6:
            return left ** right
    if not _number(left) or not _number(right):
        raise TypeError("Arithmetic operators require numeric operands.")
    result = _BINOP_FUNCTIONS[code](left, right)
    if not _number(result):
        raise TypeError("Arithmetic result is outside the supported numeric types.")
    return result


def _comparison(left: Any, right: Any, code: int) -> bool:
    if type(left) is int and type(right) is int:
        if code == 0:
            return left == right
        if code == 1:
            return left != right
        if code == 2:
            return left < right
        if code == 3:
            return left <= right
        if code == 4:
            return left > right
        if code == 5:
            return left >= right
    return _CMP_FUNCTIONS[code](left, right)


@lru_cache(maxsize=1024)
def _loop_pattern(source: str) -> ast.expr:
    return parse_pattern(source, "loop target")


def _close_scopes(scopes: list[Any]) -> BaseException | None:
    # Match nested ``with runtime.scope()`` unwinding: an error raised while
    # exiting an outer scope replaces an error raised by an inner scope.
    cleanup_error: BaseException | None = None
    while scopes:
        context = scopes.pop()
        try:
            context.__exit__(None, None, None)
        except BaseException as error:
            cleanup_error = error
    return cleanup_error


def _runtime_error_types() -> tuple[type[BaseException], ...]:
    from .runtime import LanguageException

    return (
        SyntaxError,
        ValueError,
        TypeError,
        ZeroDivisionError,
        IndexError,
        KeyError,
        AttributeError,
        OverflowError,
        OSError,
        EOFError,
        RecursionError,
        AssertionError,
        MemoryError,
        LanguageException,
    )


def _invoke(name: str, arguments: list[Any], keyword_arguments: dict[str, Any], runtime: Runtime) -> Any:
    invoker = runtime.function_invoker
    if invoker is None:
        from .interpreter import _invoke_function

        invoker = lambda function_name, args, kwargs: _invoke_function(
            function_name, args, runtime, kwargs
        )
        runtime.function_invoker = invoker
    return invoker(name, arguments, keyword_arguments)


class _VirtualMachine:
    """Mutable execution state for one bytecode program."""

    __slots__ = (
        "instructions",
        "constants",
        "source_name",
        "source_by_line",
        "runtime",
        "namespace",
        "stack",
        "scopes",
        "loops",
        "pc",
        "current_line",
        "current_source",
    )

    def __init__(
        self,
        program: BytecodeProgram,
        runtime: Runtime,
        namespace: str | None,
    ) -> None:
        self.instructions = program.instructions
        self.constants = program.constants
        self.source_name = program.source_name
        self.source_by_line = program.source_by_line
        self.runtime = runtime
        self.namespace = namespace
        self.stack: list[Any] = []
        self.scopes: list[Any] = []
        self.loops: list[dict[str, Any]] = []
        self.pc = 0
        self.current_line = 0
        self.current_source = ""


_CALL_METHOD_OR_FUNC_CODE = int(Op.CALL_METHOD_OR_FUNC)
_INTERPRETER_API_READY = False
_EXECUTE_FUNCTION_CALL: Any = None
_EXECUTE_LINES_REFERENCE: Any = None
_FORMAT_DIAGNOSTIC: Any = None
_RETURN_EXCEPTION: Any = None
_BREAK_EXCEPTION: Any = None
_CONTINUE_EXCEPTION: Any = None
_RUNTIME_ERROR_SIGNAL: Any = None


def _ensure_interpreter_api() -> None:
    global _INTERPRETER_API_READY
    global _EXECUTE_FUNCTION_CALL, _EXECUTE_LINES_REFERENCE, _FORMAT_DIAGNOSTIC
    global _RETURN_EXCEPTION, _BREAK_EXCEPTION, _CONTINUE_EXCEPTION
    global _RUNTIME_ERROR_SIGNAL
    if _INTERPRETER_API_READY:
        return
    from .diagnostics import format_diagnostic
    from .interpreter import (
        BreakException,
        ContinueException,
        ReturnException,
        RuntimeErrorSignal,
        _execute_function_call,
        _execute_lines_reference,
    )

    _EXECUTE_FUNCTION_CALL = _execute_function_call
    _EXECUTE_LINES_REFERENCE = _execute_lines_reference
    _FORMAT_DIAGNOSTIC = format_diagnostic
    _RETURN_EXCEPTION = ReturnException
    _BREAK_EXCEPTION = BreakException
    _CONTINUE_EXCEPTION = ContinueException
    _RUNTIME_ERROR_SIGNAL = RuntimeErrorSignal
    _INTERPRETER_API_READY = True


def _op_nop(vm: _VirtualMachine, instruction: Instruction) -> None:
    return


def _op_line(vm: _VirtualMachine, instruction: Instruction) -> None:
    runtime = vm.runtime
    runtime.current_location = (vm.source_name, vm.current_line)
    if runtime.coverage is not None:
        runtime.coverage.record(vm.source_name, vm.current_line)
    if runtime.debugger is not None:
        runtime.debugger.on_line(runtime, vm.source_name, vm.current_line)


def _op_load_const(vm: _VirtualMachine, instruction: Instruction) -> None:
    vm.stack.append(vm.constants[instruction.arg])


def _op_load_name(vm: _VirtualMachine, instruction: Instruction) -> None:
    variable = vm.runtime.get_var(instruction.arg)
    if variable is None:
        raise ValueError(f"Variable '{instruction.arg}' is not defined.")
    vm.stack.append(variable["value"])


def _op_load_resolve(vm: _VirtualMachine, instruction: Instruction) -> None:
    vm.stack.append(resolve(instruction.arg, vm.runtime))


def _op_store_assign(vm: _VirtualMachine, instruction: Instruction) -> None:
    vm.runtime.assign_var(instruction.arg, vm.stack.pop())


def _op_binary(vm: _VirtualMachine, instruction: Instruction) -> None:
    right = vm.stack.pop()
    left = vm.stack.pop()
    vm.stack.append(_binary_operation(left, right, instruction.arg))


def _op_compare(vm: _VirtualMachine, instruction: Instruction) -> None:
    right = vm.stack.pop()
    left = vm.stack.pop()
    vm.stack.append(_comparison(left, right, instruction.arg))


def _op_unary(vm: _VirtualMachine, instruction: Instruction) -> None:
    stack = vm.stack
    value = stack.pop()
    code = instruction.arg
    if code == 0 and _number(value):
        stack.append(value)
    elif code == 1 and _number(value):
        stack.append(-value)
    elif code == 2 and isinstance(value, bool):
        stack.append(not value)
    else:
        raise TypeError("Unary operators require a number or boolean.")


def _op_jump(vm: _VirtualMachine, instruction: Instruction) -> None:
    vm.pc = instruction.arg


def _op_jump_if_false(vm: _VirtualMachine, instruction: Instruction) -> None:
    if not vm.stack.pop():
        vm.pc = instruction.arg


def _op_jump_if_false_or_pop(vm: _VirtualMachine, instruction: Instruction) -> None:
    if not vm.stack[-1]:
        vm.pc = instruction.arg
    else:
        vm.stack.pop()


def _op_jump_if_true_or_pop(vm: _VirtualMachine, instruction: Instruction) -> None:
    if vm.stack[-1]:
        vm.pc = instruction.arg
    else:
        vm.stack.pop()


def _op_check_bool(vm: _VirtualMachine, instruction: Instruction) -> None:
    if not isinstance(vm.stack[-1], bool):
        raise TypeError("Condition must evaluate to a boolean.")


def _op_pop(vm: _VirtualMachine, instruction: Instruction) -> None:
    vm.stack.pop()


def _op_dup(vm: _VirtualMachine, instruction: Instruction) -> None:
    stack = vm.stack
    stack.append(stack[-1])


def _op_build_list(vm: _VirtualMachine, instruction: Instruction) -> None:
    stack = vm.stack
    count = instruction.arg
    if count:
        items = stack[-count:]
        del stack[-count:]
        stack.append(items)
    else:
        stack.append([])


def _op_build_tuple(vm: _VirtualMachine, instruction: Instruction) -> None:
    stack = vm.stack
    count = instruction.arg
    if count:
        items = tuple(stack[-count:])
        del stack[-count:]
        stack.append(items)
    else:
        stack.append(())


def _op_build_set(vm: _VirtualMachine, instruction: Instruction) -> None:
    stack = vm.stack
    count = instruction.arg
    if count:
        items = set(stack[-count:])
        del stack[-count:]
        stack.append(items)
    else:
        stack.append(set())


def _op_build_dict(vm: _VirtualMachine, instruction: Instruction) -> None:
    stack = vm.stack
    count = instruction.arg
    result: dict[Any, Any] = {}
    if count:
        start = len(stack) - count * 2
        for position in range(start, len(stack), 2):
            result[stack[position]] = stack[position + 1]
        del stack[start:]
    stack.append(result)


def _op_dict_insert(vm: _VirtualMachine, instruction: Instruction) -> None:
    key = vm.stack.pop()
    value = vm.stack.pop()
    mapping = vm.stack[-1]
    mapping[key] = value


def _op_build_string(vm: _VirtualMachine, instruction: Instruction) -> None:
    stack = vm.stack
    count = instruction.arg
    if count:
        items = stack[-count:]
        del stack[-count:]
        stack.append("".join(items))
    else:
        stack.append("")


def _op_load_attr(vm: _VirtualMachine, instruction: Instruction) -> None:
    vm.stack.append(_read_attribute(vm.stack.pop(), instruction.arg))


def _op_load_index(vm: _VirtualMachine, instruction: Instruction) -> None:
    index_value = vm.stack.pop()
    source_value = vm.stack.pop()
    vm.stack.append(_read_index(source_value, index_value))


def _op_load_slice(vm: _VirtualMachine, instruction: Instruction) -> None:
    stack = vm.stack
    step = stack.pop()
    stop = stack.pop()
    start = stack.pop()
    source_value = stack.pop()
    stack.append(_read_slice(source_value, start, stop, step))


def _op_format_value(vm: _VirtualMachine, instruction: Instruction) -> None:
    value = vm.stack.pop()
    conversion = instruction.arg
    if conversion == ord("s"):
        value = str(value)
    elif conversion == ord("r"):
        value = repr(value)
    elif conversion == ord("a"):
        value = ascii(value)
    elif conversion != -1:
        raise SyntaxError("Unsupported conversion in f-string.")
    vm.stack.append(format(value, ""))


def _op_load_receiver(vm: _VirtualMachine, instruction: Instruction) -> None:
    variable = vm.runtime.get_var(instruction.arg)
    vm.stack.append(_MISSING if variable is None else variable["value"])


def _op_call_method_or_func(vm: _VirtualMachine, instruction: Instruction) -> None:
    if instruction.op == _CALL_METHOD_OR_FUNC_CODE:
        dotted, attr, arg_count, keyword_names = instruction.arg
    else:
        dotted = None
        attr, arg_count, keyword_names = instruction.arg
    stack = vm.stack
    total = arg_count + len(keyword_names)
    if total:
        values = stack[-total:]
        del stack[-total:]
    else:
        values = []
    receiver = stack.pop()
    arguments = values[:arg_count]
    keyword_arguments = dict(zip(keyword_names, values[arg_count:]))
    runtime = vm.runtime
    if instruction.op == _CALL_METHOD_OR_FUNC_CODE and receiver is _MISSING:
        result = _invoke(dotted, arguments, keyword_arguments, runtime)
    else:
        method = _method(runtime, receiver, attr)
        _validate_mutation(runtime, receiver, attr, arguments)
        result = method(*arguments, **keyword_arguments)
    stack.append(result)


def _op_call_name_expr(vm: _VirtualMachine, instruction: Instruction) -> None:
    name, arg_count, keyword_names = instruction.arg
    stack = vm.stack
    total = arg_count + len(keyword_names)
    if total:
        values = stack[-total:]
        del stack[-total:]
    else:
        values = []
    arguments = values[:arg_count]
    keyword_arguments = dict(zip(keyword_names, values[arg_count:]))
    runtime = vm.runtime
    variable = runtime.get_var(name)
    if variable is not None and isinstance(variable["value"], LambdaValue):
        if keyword_arguments:
            raise TypeError(
                "Anonymous functions do not accept named arguments."
            )
        result = variable["value"](*arguments)
    else:
        result = _invoke(name, arguments, keyword_arguments, runtime)
    stack.append(result)


def _op_call_range(vm: _VirtualMachine, instruction: Instruction) -> None:
    stack = vm.stack
    arg_count = instruction.arg
    if arg_count:
        arguments = stack[-arg_count:]
        del stack[-arg_count:]
    else:
        arguments = []
    stack.append(range(*arguments))


def _op_eval_source(vm: _VirtualMachine, instruction: Instruction) -> None:
    vm.stack.append(evaluate_expression(instruction.arg, vm.runtime))


def _op_return(vm: _VirtualMachine, instruction: Instruction) -> None:
    value = vm.stack.pop()
    raise _RETURN_EXCEPTION(value, has_value=bool(instruction.arg))


def _op_yield(vm: _VirtualMachine, instruction: Instruction) -> None:
    value = vm.stack.pop()
    runtime = vm.runtime
    if not runtime.in_generator:
        raise SyntaxError("yield is only valid inside a generator function.")
    runtime.yield_values.append(value)


def _op_enter_scope(vm: _VirtualMachine, instruction: Instruction) -> None:
    context = vm.runtime.scope()
    context.__enter__()
    vm.scopes.append(context)


def _op_pop_scope(vm: _VirtualMachine, instruction: Instruction) -> None:
    context = vm.scopes.pop()
    context.__exit__(None, None, None)


def _op_record_branch(vm: _VirtualMachine, instruction: Instruction) -> None:
    runtime = vm.runtime
    if runtime.coverage is not None:
        record_branch = getattr(runtime.coverage, "record_branch", None)
        if record_branch is not None:
            record_branch(vm.source_name, instruction.arg)


def _op_loop_push(vm: _VirtualMachine, instruction: Instruction) -> None:
    break_pc, continue_pc = instruction.arg
    vm.loops.append({
        "break": break_pc,
        "continue": continue_pc,
        "scope_level": len(vm.scopes),
        "remaining": 0,
        "iterator": None,
    })


def _op_loop_pop(vm: _VirtualMachine, instruction: Instruction) -> None:
    vm.loops.pop()


def _op_for_iter_init(vm: _VirtualMachine, instruction: Instruction) -> None:
    values = vm.stack.pop()
    try:
        iterator = iter(values)
    except TypeError as error:
        raise TypeError(
            "loop for ... in requires an iterable value."
        ) from error
    vm.loops[-1]["iterator"] = iterator


def _op_for_iter_next(vm: _VirtualMachine, instruction: Instruction) -> None:
    try:
        value = next(vm.loops[-1]["iterator"])
    except StopIteration:
        vm.pc = instruction.arg
    else:
        vm.stack.append(value)


def _op_for_count_init(vm: _VirtualMachine, instruction: Instruction) -> None:
    count = vm.stack.pop()
    if not isinstance(count, int) or isinstance(count, bool):
        raise TypeError("loop for count must evaluate to an integer.")
    vm.loops[-1]["remaining"] = count


def _op_for_count_next(vm: _VirtualMachine, instruction: Instruction) -> None:
    loop = vm.loops[-1]
    if loop["remaining"] > 0:
        loop["remaining"] -= 1
    else:
        vm.pc = instruction.arg


def _op_bind_loop_name(vm: _VirtualMachine, instruction: Instruction) -> None:
    value = vm.stack.pop()
    vm.runtime.define_var(
        instruction.arg, Runtime.type_name(value), value
    )


def _op_bind_loop_pattern(vm: _VirtualMachine, instruction: Instruction) -> None:
    value = vm.stack.pop()
    runtime = vm.runtime
    for name, item in unpack_pattern(_loop_pattern(instruction.arg), value):
        runtime.define_var(name, Runtime.type_name(item), item)


def _op_call_func(vm: _VirtualMachine, instruction: Instruction) -> None:
    _EXECUTE_FUNCTION_CALL(instruction.arg, vm.runtime)


def _op_list_append(vm: _VirtualMachine, instruction: Instruction) -> None:
    name, value_source = instruction.arg
    runtime = vm.runtime
    variable = runtime.require_var(name)
    variable_type = variable["type"]
    if (
        variable_type != "list"
        and parse_type(variable_type).name != "list"
    ):
        raise TypeError(
            f"Variable '{name}' is not of type 'list'."
        )
    collection = variable["value"]
    value = resolve(value_source, runtime)
    runtime.validate_container_mutation(
        collection,
        candidate_factory=lambda collection=collection, value=value: [
            *collection,
            value,
        ],
        new_size=len(collection) + 1,
    )
    collection.append(value)


def _op_raw_lines(vm: _VirtualMachine, instruction: Instruction) -> None:
    raw_lines, raw_numbers = instruction.arg
    _EXECUTE_LINES_REFERENCE(
        raw_lines,
        vm.runtime,
        vm.source_name,
        raw_numbers,
        vm.namespace,
    )


def _op_unsupported(vm: _VirtualMachine, instruction: Instruction) -> None:
    raise SyntaxError(f"Unsupported bytecode opcode: {instruction.op!r}")


_OP_HANDLERS_BY_OP = {
    Op.NOP: _op_nop,
    Op.LINE: _op_line,
    Op.LOAD_CONST: _op_load_const,
    Op.LOAD_NAME: _op_load_name,
    Op.LOAD_RESOLVE: _op_load_resolve,
    Op.STORE_ASSIGN: _op_store_assign,
    Op.BINARY: _op_binary,
    Op.UNARY: _op_unary,
    Op.COMPARE: _op_compare,
    Op.JUMP: _op_jump,
    Op.JUMP_IF_FALSE: _op_jump_if_false,
    Op.JUMP_IF_FALSE_OR_POP: _op_jump_if_false_or_pop,
    Op.JUMP_IF_TRUE_OR_POP: _op_jump_if_true_or_pop,
    Op.CHECK_BOOL: _op_check_bool,
    Op.POP: _op_pop,
    Op.DUP: _op_dup,
    Op.BUILD_LIST: _op_build_list,
    Op.BUILD_TUPLE: _op_build_tuple,
    Op.BUILD_SET: _op_build_set,
    Op.BUILD_DICT: _op_build_dict,
    Op.BUILD_STRING: _op_build_string,
    Op.LOAD_ATTR: _op_load_attr,
    Op.LOAD_INDEX: _op_load_index,
    Op.LOAD_SLICE: _op_load_slice,
    Op.FORMAT_VALUE: _op_format_value,
    Op.LOAD_RECEIVER: _op_load_receiver,
    Op.CALL_METHOD_OR_FUNC: _op_call_method_or_func,
    Op.CALL_METHOD: _op_call_method_or_func,
    Op.CALL_NAME_EXPR: _op_call_name_expr,
    Op.CALL_RANGE: _op_call_range,
    Op.EVAL_SOURCE: _op_eval_source,
    Op.RAW_LINES: _op_raw_lines,
    Op.RETURN: _op_return,
    Op.YIELD: _op_yield,
    Op.ENTER_SCOPE: _op_enter_scope,
    Op.POP_SCOPE: _op_pop_scope,
    Op.RECORD_BRANCH: _op_record_branch,
    Op.LOOP_PUSH: _op_loop_push,
    Op.LOOP_POP: _op_loop_pop,
    Op.FOR_ITER_INIT: _op_for_iter_init,
    Op.FOR_ITER_NEXT: _op_for_iter_next,
    Op.FOR_COUNT_INIT: _op_for_count_init,
    Op.FOR_COUNT_NEXT: _op_for_count_next,
    Op.BIND_LOOP_NAME: _op_bind_loop_name,
    Op.BIND_LOOP_PATTERN: _op_bind_loop_pattern,
    Op.CALL_FUNC: _op_call_func,
    Op.LIST_APPEND: _op_list_append,
    Op.DICT_INSERT: _op_dict_insert,
}
_OP_HANDLERS = tuple(
    _OP_HANDLERS_BY_OP[Op(value)] for value in range(len(Op))
)


def execute_program(
    program: BytecodeProgram,
    runtime: Runtime,
    namespace: str | None = None,
) -> None:
    """Execute a compiled program on the shared runtime state."""
    _ensure_interpreter_api()
    if runtime.function_invoker is None:
        from .interpreter import _invoke_function

        runtime.function_invoker = (
            lambda name, arguments, keyword_arguments: _invoke_function(
                name, arguments, runtime, keyword_arguments
            )
        )

    vm = _VirtualMachine(program, runtime, namespace)
    instructions = vm.instructions
    instruction_count = len(instructions)
    handlers = _OP_HANDLERS
    source_by_line = vm.source_by_line
    break_exception = _BREAK_EXCEPTION
    continue_exception = _CONTINUE_EXCEPTION
    return_exception = _RETURN_EXCEPTION
    runtime_error_signal = _RUNTIME_ERROR_SIGNAL
    format_diagnostic = _FORMAT_DIAGNOSTIC
    error_types = _runtime_error_types()

    try:
        while True:
            try:
                while vm.pc < instruction_count:
                    instruction = instructions[vm.pc]
                    vm.pc += 1
                    line = instruction.line
                    if line != vm.current_line:
                        vm.current_line = line
                        vm.current_source = source_by_line.get(line, "")
                    handlers[instruction.op](vm, instruction)
            except break_exception:
                if not vm.loops:
                    raise
                loop = vm.loops[-1]
                cleanup_error = _close_scopes(
                    vm.scopes[loop["scope_level"]:]
                )
                del vm.scopes[loop["scope_level"]:]
                if cleanup_error is not None:
                    raise cleanup_error
                vm.pc = loop["break"]
                continue
            except continue_exception:
                if not vm.loops:
                    raise
                loop = vm.loops[-1]
                cleanup_error = _close_scopes(
                    vm.scopes[loop["scope_level"]:]
                )
                del vm.scopes[loop["scope_level"]:]
                if cleanup_error is not None:
                    raise cleanup_error
                vm.pc = loop["continue"]
                continue
            break
    except (return_exception, runtime_error_signal):
        cleanup_error = _close_scopes(vm.scopes)
        if cleanup_error is not None:
            raise cleanup_error
        raise
    except error_types as error:
        if runtime.in_test:
            cleanup_error = _close_scopes(vm.scopes)
            if cleanup_error is not None:
                raise cleanup_error
            raise
        if runtime.debugger is not None:
            on_exception = getattr(runtime.debugger, "on_exception", None)
            if on_exception is not None:
                on_exception(
                    runtime, error, vm.source_name, vm.current_line
                )
        if runtime.exception_capture_depth:
            signal = runtime_error_signal(
                error,
                vm.source_name,
                vm.current_line,
                vm.current_source,
            )
            cleanup_error = _close_scopes(vm.scopes)
            if cleanup_error is not None:
                raise cleanup_error
            raise signal from error
        print(format_diagnostic(
            error,
            vm.source_name,
            vm.current_line,
            vm.current_source,
            runtime,
        ))
        cleanup_error = _close_scopes(vm.scopes)
        if cleanup_error is not None:
            raise cleanup_error
        raise SystemExit(1) from error
    except BaseException:
        cleanup_error = _close_scopes(vm.scopes)
        if cleanup_error is not None:
            raise cleanup_error
        raise
    finally:
        if vm.scopes:
            _close_scopes(vm.scopes)


def execute_lines_bytecode(
    lines: Sequence[str],
    runtime: Runtime,
    source_name: str,
    line_numbers: Sequence[int] | None,
    namespace: str | None,
    allow_disk: bool = True,
) -> bool:
    """Execute through the VM. Return False when compilation falls back."""
    if line_numbers is None:
        line_numbers = list(range(1, len(lines) + 1))
    if not any(
        source_line.strip() and not source_line.strip().startswith("#")
        for source_line in lines
    ):
        return True
    program = _compile_cached(
        tuple(lines),
        tuple(line_numbers),
        source_name,
        bool(allow_disk and cache_enabled()),
    )
    if program is None:
        return False
    execute_program(program, runtime, namespace)
    return True
