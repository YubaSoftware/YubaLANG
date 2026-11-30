"""Parse ``###`` documentation comments and discover documented declarations.

Doc comments attach to the declaration on the immediately following line. A
blank line or an ordinary comment between the documentation block and the
declaration breaks the attachment, which keeps the rule stable for the
formatter, the language server, and the documentation generator.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from .interpreter import _split


DOC_PREFIX = "###"
_SECTION_ALIASES = {
    "parameter": "parameters",
    "parameters": "parameters",
    "params": "parameters",
    "arguments": "parameters",
    "return": "returns",
    "returns": "returns",
    "error": "errors",
    "errors": "errors",
    "raises": "errors",
    "exceptions": "errors",
}
_TAG_ALIASES = {
    "param": "parameters",
    "parameter": "parameters",
    "return": "returns",
    "returns": "returns",
    "error": "errors",
    "errors": "errors",
    "raise": "errors",
    "raises": "errors",
}


@dataclass
class DocComment:
    """Structured contents of one ``###`` documentation block."""

    summary: str = ""
    parameters: dict[str, str] = field(default_factory=dict)
    returns: str = ""
    errors: dict[str, str] = field(default_factory=dict)
    raw: list[str] = field(default_factory=list)

    def is_empty(self) -> bool:
        return not (
            self.summary or self.parameters or self.returns or self.errors
        )


@dataclass
class DocumentedDeclaration:
    """A top-level declaration and the documentation attached to it."""

    kind: str
    name: str
    signature: str
    line: int
    doc: DocComment | None = None
    details: list[str] = field(default_factory=list)


def _content(line: str) -> str | None:
    stripped = line.lstrip()
    if not stripped.startswith(DOC_PREFIX):
        return None
    content = stripped[len(DOC_PREFIX):]
    if content.startswith(" "):
        content = content[1:]
    return content.rstrip()


def _entry(text: str) -> tuple[str, str] | None:
    for separator in (":", " - "):
        if separator in text:
            name, _, description = text.partition(separator)
            name = name.strip()
            if name:
                return name, description.strip()
    return None


def parse_doc_block(lines: Iterable[str]) -> DocComment:
    """Parse the text of one contiguous ``###`` block."""
    doc = DocComment()
    section: str | None = None
    last_name: str | None = None
    summary_parts: list[str] = []
    for raw in lines:
        content = _content(raw)
        if content is None:
            continue
        doc.raw.append(content)
        stripped = content.strip()
        if not stripped:
            continue

        tag_match = None
        if stripped.startswith("@"):
            tag, _, remainder = stripped[1:].partition(" ")
            tag_match = _TAG_ALIASES.get(tag.casefold())
            if tag_match is not None:
                if tag_match == "parameters":
                    parsed = _entry(remainder)
                    if parsed is not None:
                        doc.parameters[parsed[0]] = parsed[1]
                        last_name = parsed[0]
                    else:
                        last_name = None
                elif tag_match == "returns":
                    doc.returns = remainder.strip()
                    last_name = None
                else:
                    parsed = _entry(remainder)
                    if parsed is not None:
                        doc.errors[parsed[0]] = parsed[1]
                        last_name = None
                section = tag_match
                continue

        header = stripped.rstrip(":").strip().casefold()
        if header in _SECTION_ALIASES:
            section = _SECTION_ALIASES[header]
            last_name = None
            continue

        if section is None:
            summary_parts.append(stripped)
            continue

        parsed = _entry(stripped)
        if parsed is not None:
            name, description = parsed
            if section == "parameters":
                doc.parameters[name] = description
                last_name = name
            elif section == "errors":
                doc.errors[name] = description
            else:
                doc.returns = (
                    f"{doc.returns} {description}".strip()
                    if doc.returns else description
                )
                last_name = None
            continue

        if section == "returns":
            doc.returns = f"{doc.returns} {stripped}".strip()
        elif section == "parameters" and last_name is not None:
            doc.parameters[last_name] = (
                f"{doc.parameters[last_name]} {stripped}".strip()
            )
        elif section == "errors" and last_name is not None:
            doc.errors[last_name] = (
                f"{doc.errors[last_name]} {stripped}".strip()
            )

    doc.summary = " ".join(part for part in summary_parts if part).strip()
    return doc


def collect_doc_comments(source: str) -> dict[int, DocComment]:
    """Return documentation blocks keyed by the zero-based declaration line."""
    lines = source.splitlines()
    result: dict[int, DocComment] = {}
    index = 0
    while index < len(lines):
        if _content(lines[index]) is None:
            index += 1
            continue
        start = index
        block: list[str] = []
        while index < len(lines) and _content(lines[index]) is not None:
            block.append(lines[index])
            index += 1
        declaration = index
        while declaration < len(lines) and not lines[declaration].strip():
            declaration += 1
        if declaration < len(lines) and declaration == index:
            doc = parse_doc_block(block)
            if not doc.is_empty():
                result[declaration] = doc
        if index == start:
            index += 1
    return result


def _function_parts(parts: list[str]) -> tuple[str, list[str], str | None] | None:
    if len(parts) >= 3 and parts[:2] == ["func", "define"]:
        name, declarations = parts[2], parts[3:]
    elif len(parts) >= 4 and parts[:3] == ["func", "private", "define"]:
        name, declarations = parts[3], parts[4:]
    else:
        return None
    return_type = None
    if "->" in declarations:
        index = declarations.index("->")
        return_type = " ".join(declarations[index + 1:])
        declarations = declarations[:index]
    return name, declarations, return_type


def _function_signature(
    name: str, declarations: list[str], return_type: str | None
) -> str:
    parameters = ", ".join(declarations)
    signature = f"func define {name}"
    if parameters:
        signature += f" {parameters}"
    if return_type:
        signature += f" -> {return_type}"
    return signature


def declarations(source: str) -> list[DocumentedDeclaration]:
    """Return documented and undocumented declarations in source order."""
    docs = collect_doc_comments(source)
    result: list[DocumentedDeclaration] = []
    for line_number, line in enumerate(source.splitlines()):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        try:
            parts = _split(stripped)
        except SyntaxError:
            continue
        if not parts:
            continue
        function = _function_parts(parts)
        if function is not None:
            name, parameter_declarations, return_type = function
            result.append(
                DocumentedDeclaration(
                    "function",
                    name,
                    _function_signature(name, parameter_declarations, return_type),
                    line_number,
                    docs.get(line_number),
                )
            )
            continue
        if len(parts) >= 3 and parts[:2] == ["record", "define"]:
            fields = parts[3:]
            result.append(
                DocumentedDeclaration(
                    "record",
                    parts[2],
                    "record define " + " ".join(parts[2:]),
                    line_number,
                    docs.get(line_number),
                    fields,
                )
            )
            continue
        if len(parts) >= 3 and parts[:2] == ["enum", "define"]:
            result.append(
                DocumentedDeclaration(
                    "enum",
                    parts[2],
                    "enum define " + " ".join(parts[2:]),
                    line_number,
                    docs.get(line_number),
                    parts[3:],
                )
            )
            continue
        if len(parts) >= 4 and parts[0] == "type" and parts[1] in ("define", "alias"):
            result.append(
                DocumentedDeclaration(
                    "type",
                    parts[2],
                    "type " + " ".join(parts[1:]),
                    line_number,
                    docs.get(line_number),
                )
            )
            continue
        if len(parts) >= 5 and parts[:2] in (["define", "var"], ["define", "const"]):
            name = parts[2].removesuffix(":")
            result.append(
                DocumentedDeclaration(
                    "constant" if parts[1] == "const" else "variable",
                    name,
                    " ".join(parts[:parts.index("=")]) if "=" in parts else stripped,
                    line_number,
                    docs.get(line_number),
                )
            )
    return result


def declaration_for_line(
    source: str, line_number: int
) -> DocumentedDeclaration | None:
    for declaration in declarations(source):
        if declaration.line == line_number:
            return declaration
    return None


def declaration_named(
    source: str, name: str
) -> DocumentedDeclaration | None:
    for declaration in declarations(source):
        if declaration.name == name:
            return declaration
    return None
