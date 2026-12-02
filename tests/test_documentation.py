import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from lang.diagnostic_codes import list_diagnostics
from lang.syntax import parse_line


REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
ENTRY_POINT = REPOSITORY_ROOT / "YubaLANG.py"
DOCUMENTED_EXAMPLES = (
    "getting-started.yl",
    "functions.yl",
    "collections.yl",
    "strings_and_iteration.yl",
    "file_io.yl",
    "error_handling.yl",
    "standard_library.yl",
    "standard_library_data.yl",
    "extended_standard_library.yl",
    Path("modules") / "main.yl",
    Path("testing") / "smoke.yl",
    "generics.yl",
    "record_methods.yl",
    "generators.yl",
    "defer.yl",
    "language_ergonomics.yl",
)


def run_cli(*arguments, cwd=REPOSITORY_ROOT):
    return subprocess.run(
        [sys.executable, str(ENTRY_POINT), *map(str, arguments)],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


class DocumentationTests(unittest.TestCase):
    def test_documented_language_snippets_parse(self):
        language_fence = re.compile(
            r"^```hl[ \t]*\r?\n(.*?)^```[ \t]*$",
            re.MULTILINE | re.DOTALL,
        )
        for documentation in sorted((REPOSITORY_ROOT / "docs").rglob("*.md")):
            text = documentation.read_text(encoding="utf-8")
            for example_number, match in enumerate(language_fence.finditer(text), 1):
                first_line = text.count("\n", 0, match.start(1)) + 1
                for offset, line in enumerate(match.group(1).splitlines()):
                    if not line.strip() or line.lstrip().startswith("#"):
                        continue
                    with self.subTest(
                        documentation=documentation.name,
                        example=example_number,
                        line=first_line + offset,
                    ):
                        parse_line(line, str(documentation), first_line + offset)

    def test_documentation_links_resolve(self):
        markdown_files = [REPOSITORY_ROOT / "README.md"]
        markdown_files.extend(sorted((REPOSITORY_ROOT / "docs").rglob("*.md")))
        link_pattern = re.compile(r"\]\(([^)]+)\)")
        for markdown_file in markdown_files:
            text = markdown_file.read_text(encoding="utf-8")
            for target in link_pattern.findall(text):
                if target.startswith(("https://", "http://", "mailto:", "#")):
                    continue
                relative_path = target.split("#", 1)[0].replace("\\", "/")
                if not relative_path:
                    continue
                linked_file = (markdown_file.parent / relative_path).resolve()
                with self.subTest(document=markdown_file, target=target):
                    self.assertTrue(linked_file.exists(), f"Missing link target: {linked_file}")

    def test_diagnostic_reference_lists_every_registered_code(self):
        reference = (
            REPOSITORY_ROOT / "docs" / "features" / "diagnostics.md"
        ).read_text(encoding="utf-8")
        documented = set(
            re.findall(r"\|\s*`([a-z]+(?:-[a-z]+)+)`\s*\|", reference)
        )
        registered = {diagnostic.code for diagnostic in list_diagnostics()}
        self.assertEqual(documented, registered)

    def test_runnable_documented_examples_pass_the_output_runner(self):
        for relative_path in DOCUMENTED_EXAMPLES:
            example = REPOSITORY_ROOT / "examples" / relative_path
            with self.subTest(example=relative_path):
                result = run_cli("test", example)
                self.assertEqual(
                    result.returncode, 0, result.stdout + result.stderr
                )
                self.assertIn("1 passed, 0 failed, 0 errored", result.stdout)

    def test_project_tutorial_path_dependency_and_test_flow(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            library = root / "hello_library"
            app = root / "hello_app"
            library.mkdir()
            app.mkdir()

            for folder, name, source in (
                (
                    library,
                    "hello_library",
                    'func define greet name\n    text output "Hello"\n'
                    "    text output name\nendfunc\n",
                ),
                (
                    app,
                    "hello_app",
                    "import hello_library\n"
                    'func call hello_library.greet "Ada"\n',
                ),
            ):
                (folder / "yuba.json").write_text(
                    json.dumps({
                        "name": name,
                        "version": "0.1.0",
                        "entry": "main.yl",
                        "yubalang": "1.3",
                        "dependencies": {},
                    }),
                    encoding="utf-8",
                )
                (folder / "main.yl").write_text(source, encoding="utf-8")

            test_directory = app / "tests" / "cases"
            test_directory.mkdir(parents=True)
            (test_directory / "greeting.yl").write_text(
                'import hello_library\nfunc call hello_library.greet "Ada"\n',
                encoding="utf-8",
            )
            (test_directory / "greeting.expected.txt").write_text(
                "Hello\nAda\n", encoding="utf-8"
            )

            added = run_cli(
                "package", "add", "hello_library", "--path", "../hello_library",
                cwd=app,
            )
            self.assertEqual(added.returncode, 0, added.stdout + added.stderr)

            executed = run_cli("run", ".", cwd=app)
            self.assertEqual(executed.returncode, 0, executed.stdout + executed.stderr)
            self.assertEqual(executed.stdout, "Hello\nAda\n")

            tested = run_cli("test", "tests/cases", cwd=app)
            self.assertEqual(tested.returncode, 0, tested.stdout + tested.stderr)
            self.assertIn("1 passed, 0 failed, 0 errored", tested.stdout)


if __name__ == "__main__":
    unittest.main()
