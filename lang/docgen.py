"""Markdown and HTML API documentation generation for YubaLANG sources."""

from __future__ import annotations

import html
import re
from pathlib import Path

from .doc_comments import DocComment, DocumentedDeclaration, declarations


_KIND_TITLES = {
    "function": "Functions",
    "record": "Records",
    "enum": "Enums",
    "type": "Type aliases",
    "constant": "Constants",
    "variable": "Variables",
}
_EXCLUDED_DIRECTORIES = frozenset(
    {".git", ".yuba", "__pycache__", "node_modules", ".venv", "venv", "env"}
)
_MAX_SOURCE_BYTES = 1_048_576


def discover_sources(path: Path) -> list[Path]:
    """Return deterministic ``.yl`` files for a file, directory, or project."""
    path = path.resolve()
    if path.is_file():
        return [path] if path.suffix == ".yl" else []
    if not path.is_dir():
        return []
    files = []
    for candidate in sorted(path.rglob("*.yl")):
        try:
            relative = candidate.relative_to(path)
        except ValueError:
            continue
        if any(
            part.startswith(".") or part in _EXCLUDED_DIRECTORIES
            for part in relative.parts[:-1]
        ):
            continue
        try:
            if candidate.stat().st_size > _MAX_SOURCE_BYTES:
                continue
        except OSError:
            continue
        files.append(candidate)
    return files


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def _inline_code(text: str) -> str:
    parts = re.split(r"`([^`]+)`", text)
    for index in range(0, len(parts), 2):
        parts[index] = html.escape(parts[index])
    for index in range(1, len(parts), 2):
        parts[index] = f"<code>{html.escape(parts[index])}</code>"
    return "".join(parts)


def _doc_markdown(doc: DocComment | None, heading: str = "###") -> list[str]:
    if doc is None or doc.is_empty():
        return []
    lines: list[str] = []
    if doc.summary:
        lines.extend([doc.summary, ""])
    if doc.parameters:
        lines.extend([f"{heading} Parameters", "", "| Name | Description |", "| --- | --- |"])
        for name, description in doc.parameters.items():
            lines.append(f"| `{name}` | {_cell(description)} |")
        lines.append("")
    if doc.returns:
        lines.extend([f"{heading} Returns", "", doc.returns, ""])
    if doc.errors:
        lines.extend([f"{heading} Errors", "", "| Kind | Description |", "| --- | --- |"])
        for kind, description in doc.errors.items():
            lines.append(f"| `{kind}` | {_cell(description)} |")
        lines.append("")
    return lines


def render_markdown(
    files: dict[str, str], title: str = "YubaLANG API"
) -> str:
    """Render declarations from source files as Markdown."""
    lines = [f"# {title}", ""]
    any_declaration = False
    for source_name, source in files.items():
        file_declarations = declarations(source)
        if not file_declarations:
            continue
        any_declaration = True
        lines.extend([f"## `{source_name}`", ""])
        for kind, heading in _KIND_TITLES.items():
            group = [item for item in file_declarations if item.kind == kind]
            if not group:
                continue
            lines.extend([f"### {heading}", ""])
            for declaration in group:
                lines.extend([f"#### `{declaration.name}`", ""])
                lines.extend(["```hl", declaration.signature, "```", ""])
                lines.extend(_doc_markdown(declaration.doc, "#####"))
                if declaration.kind == "record" and declaration.details:
                    lines.extend(["Fields:", ""])
                    for detail in declaration.details:
                        lines.append(f"- `{detail}`")
                    lines.append("")
                if declaration.kind == "enum" and declaration.details:
                    lines.extend(["Variants:", ""])
                    for detail in declaration.details:
                        lines.append(f"- `{detail}`")
                    lines.append("")
    if not any_declaration:
        lines.append("_No declarations found._")
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def render_html(files: dict[str, str], title: str = "YubaLANG API") -> str:
    """Render declarations from source files as a standalone HTML page."""
    sections: list[str] = []
    for source_name, source in files.items():
        file_declarations = declarations(source)
        if not file_declarations:
            continue
        body = [f"<h2><code>{html.escape(source_name)}</code></h2>"]
        for kind, heading in _KIND_TITLES.items():
            group = [item for item in file_declarations if item.kind == kind]
            if not group:
                continue
            body.append(f"<h3>{html.escape(heading)}</h3>")
            for declaration in group:
                body.append(
                    f"<h4 id=\"{html.escape(declaration.name)}\">"
                    f"<code>{html.escape(declaration.name)}</code></h4>"
                )
                body.append(
                    f"<pre><code class=\"language-hl\">"
                    f"{html.escape(declaration.signature)}</code></pre>"
                )
                doc = declaration.doc
                if doc is not None and not doc.is_empty():
                    if doc.summary:
                        body.append(f"<p>{_inline_code(doc.summary)}</p>")
                    if doc.parameters:
                        body.append("<h5>Parameters</h5><dl>")
                        for name, description in doc.parameters.items():
                            body.append(
                                f"<dt><code>{html.escape(name)}</code></dt>"
                                f"<dd>{_inline_code(description)}</dd>"
                            )
                        body.append("</dl>")
                    if doc.returns:
                        body.append(
                            f"<h5>Returns</h5><p>{_inline_code(doc.returns)}</p>"
                        )
                    if doc.errors:
                        body.append("<h5>Errors</h5><dl>")
                        for error_kind, description in doc.errors.items():
                            body.append(
                                f"<dt><code>{html.escape(error_kind)}</code></dt>"
                                f"<dd>{_inline_code(description)}</dd>"
                            )
                        body.append("</dl>")
                if declaration.details:
                    body.append("<ul>")
                    for detail in declaration.details:
                        body.append(f"<li><code>{html.escape(detail)}</code></li>")
                    body.append("</ul>")
        sections.append("\n".join(body))
    content = "\n".join(sections) if sections else "<p><em>No declarations found.</em></p>"
    return (
        "<!doctype html>\n"
        "<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
        f"<title>{html.escape(title)}</title>\n"
        "<style>"
        "body{font-family:system-ui,sans-serif;max-width:60rem;margin:2rem auto;"
        "padding:0 1rem;line-height:1.5}"
        "code,pre{font-family:ui-monospace,monospace}"
        "pre{background:#f4f4f4;padding:.75rem;overflow:auto}"
        "table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:.25rem .5rem}"
        "</style>\n</head>\n<body>\n"
        f"<h1>{html.escape(title)}</h1>\n{content}\n</body>\n</html>\n"
    )


def render(
    files: dict[str, str], output_format: str = "markdown", title: str = "YubaLANG API"
) -> str:
    if output_format == "html":
        return render_html(files, title)
    return render_markdown(files, title)


def declaration_markdown(declaration: DocumentedDeclaration) -> str:
    """Render one declaration for hover and signature-help documentation."""
    lines = [f"```hl\n{declaration.signature}\n```"]
    if declaration.doc is not None and not declaration.doc.is_empty():
        lines.extend([""])
        lines.extend(_doc_markdown(declaration.doc, "####"))
    return "\n".join(lines).rstrip()
