"""Formula normalization and LaTeX-to-SVG rendering primitives."""

from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from pathlib import Path


class SvgtexError(RuntimeError):
    """Raised when an external renderer cannot produce an SVG."""

    def __init__(
        self,
        message: str,
        *,
        program: str | None = None,
        stdout: str = "",
        stderr: str = "",
    ) -> None:
        super().__init__(message)
        self.program = program
        self.stdout = stdout
        self.stderr = stderr
        self.log = "\n".join(part for part in (stdout, stderr) if part)
        self.full_log = self.log


COMMAND_TIMEOUT_SECONDS = 60
ERROR_SUMMARY_CHARS = 500


def normalize_formula(text: str) -> str:
    """Trim a formula and remove one matching outer math delimiter."""
    formula = text.strip()
    if not formula:
        raise ValueError("formula is empty")

    delimiters = (("$", "$"), (r"\(", r"\)"), (r"\[", r"\]"))
    for opening, closing in delimiters:
        if formula.startswith(opening) and formula.endswith(closing):
            formula = formula[len(opening): len(formula) - len(closing)].strip()
            if not formula:
                raise ValueError("formula is empty")
            return formula
    return formula


def build_document(formula: str) -> str:
    """Build a complete LaTeX document for one display-math formula."""
    formula = normalize_formula(formula)
    return (
        r"\documentclass[border=0pt]{standalone}" "\n"
        r"\usepackage{amsmath,amssymb,amsfonts,mathrsfs,bm,mathtools}" "\n"
        r"\pagestyle{empty}" "\n"
        r"\begin{document}" "\n"
        r"\huge" "\n"
        r"\(\displaystyle" "\n"
        f"{formula}\n"
        r"\)" "\n"
        r"\end{document}" "\n"
    )


def _output_text(output: str | bytes | None) -> str:
    if output is None:
        return ""
    if isinstance(output, bytes):
        return output.decode("utf-8", errors="replace")
    return output


def _truncated_summary(output: str) -> str:
    summary = output.strip()
    if len(summary) <= ERROR_SUMMARY_CHARS:
        return summary
    return f"{summary[:ERROR_SUMMARY_CHARS - 3]}..."


def _latex_error_context(output: str) -> str:
    lines = output.splitlines()
    for index, line in enumerate(lines):
        if line.startswith("!"):
            return "\n".join(lines[index: index + 3])
    return ""


def _run(command: list[str], runner, build_dir: Path, program: str) -> None:
    try:
        completed = runner(
            command,
            cwd=build_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            timeout=COMMAND_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        stdout = _output_text(error.stdout)
        stderr = _output_text(error.stderr)
        raise SvgtexError(
            f"{program} timed out after {error.timeout} seconds",
            program=program,
            stdout=stdout,
            stderr=stderr,
        ) from error
    except FileNotFoundError as error:
        raise SvgtexError(
            f"{program} executable was not found",
            program=program,
        ) from error
    except OSError as error:
        raise SvgtexError(
            f"could not run {program}: {error}",
            program=program,
        ) from error

    stdout = _output_text(completed.stdout)
    stderr = _output_text(completed.stderr)
    if completed.returncode == 0:
        return
    if program == "latex":
        output = "\n".join(part for part in (stdout, stderr) if part)
        detail = _latex_error_context(output)
        message = "latex failed"
        if detail:
            message = f"{message}: {detail}"
        raise SvgtexError(
            message,
            program=program,
            stdout=stdout,
            stderr=stderr,
        )
    detail = _truncated_summary(stderr or stdout)
    message = "dvisvgm failed"
    if detail:
        message = f"{message}: {detail}"
    raise SvgtexError(
        message,
        program=program,
        stdout=stdout,
        stderr=stderr,
    )


def render_formula(
    formula: str,
    cache_dir: Path | None = None,
    runner=subprocess.run,
) -> tuple[Path, str]:
    """Render *formula* and return its cached path and UTF-8 SVG source."""
    document = build_document(formula)
    cache = (cache_dir or Path.cwd()).resolve()
    cache.mkdir(parents=True, exist_ok=True)

    build_dir = cache / f".svgtex-build-{uuid.uuid4().hex}"
    build_dir.mkdir()
    try:
        (build_dir / "formula.tex").write_text(document, encoding="utf-8")
        _run(
            ["latex", "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", "formula.tex"],
            runner,
            build_dir,
            "latex",
        )
        _run(
            [
                "dvisvgm",
                "--no-fonts",
                "--exact-bbox",
                "--bbox=min",
                "--output=formula.svg",
                "formula.dvi",
            ],
            runner,
            build_dir,
            "dvisvgm",
        )
        source = build_dir / "formula.svg"
        if not source.is_file():
            raise SvgtexError(
                "dvisvgm did not produce formula.svg",
                program="dvisvgm",
            )
        destination = cache / ".svgtex-tmp" / f"{uuid.uuid4().hex}.svg"
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    finally:
        shutil.rmtree(build_dir, ignore_errors=True)

    resolved_destination = destination.resolve()
    return resolved_destination, resolved_destination.read_text(encoding="utf-8")
