#!/usr/bin/env python3
"""Tell which Python files the oldest supported Python (3.11) cannot read.

    python scripts/py311.py                      # this repository
    python scripts/py311.py ../SomeHoard file.py # folders (their tracked files) or files

The apps ask for Python 3.11 and are written with a newer one, where an f-string may hold a backslash, a comment, a line
break or its own quote inside ``{}``. Python 3.11 refuses the whole file, so the app does not even start. Run with
Python 3.11 this compiles; with a newer one it reads the tokens. Exit code 1 when something was found."""

from __future__ import annotations

import io
import subprocess
import sys
import tokenize
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
QUOTES = ('"""', "'''", '"', "'")


def _quote(text: str) -> str:
    rest = text.lstrip("rRbBfFuUtT")
    return next((q for q in QUOTES if rest.startswith(q)), "")


def problems(source: str, name: str = "<string>") -> list[tuple[int, str]]:
    """``[(line, reason)]`` for what Python 3.11 cannot read in ``source``."""
    if sys.version_info < (3, 12):
        try:
            compile(source, name, "exec", dont_inherit=True)
        except SyntaxError as exc:
            return [(exc.lineno or 0, str(exc.msg))]
        return []
    found: list[tuple[int, str]] = []
    open_strings: list[list] = []            # [quote, depth of {} inside it]
    start, end = tokenize.FSTRING_START, tokenize.FSTRING_END
    middle = tokenize.FSTRING_MIDDLE
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            line = token.start[0]
            inside = bool(open_strings) and open_strings[-1][1] > 0
            if token.type == end:
                open_strings.pop()
                continue
            if inside and token.type != middle:
                if token.type in (tokenize.STRING, start):
                    quote = _quote(token.string)
                    outer = [q for q, depth in open_strings if depth]
                    if quote in outer or (len(quote) == 3 and any(len(q) == 1 and q in quote for q in outer)):
                        found.append((line, "the f-string's own quote inside {}"))
                    elif "\n" in token.string and any(len(q) == 1 for q in outer):
                        found.append((line, "a line break inside {}"))
                if "\\" in token.string:
                    found.append((line, "a backslash inside {}"))
                elif token.type == tokenize.COMMENT:
                    found.append((line, "a comment inside {}"))
                elif token.type == tokenize.NL and any(len(q) == 1 for q, depth in open_strings if depth):
                    found.append((line, "a line break inside {}"))
            elif token.type == middle and len(open_strings) > 1 and "\\" in token.string:
                found.append((line, "a backslash inside {}"))      # a string inside another one's {}
            if token.type == start:
                open_strings.append([_quote(token.string), 0])
            elif open_strings and token.type == tokenize.OP:
                if token.string == "{":
                    open_strings[-1][1] += 1
                elif token.string == "}":
                    open_strings[-1][1] -= 1
    except (tokenize.TokenError, SyntaxError, IndentationError) as exc:
        found.append((0, f"cannot be read: {exc}"))
    return sorted(set(found))


def files(target: Path) -> list[Path]:
    if target.is_file():
        return [target]
    listed = subprocess.run(["git", "-C", str(target), "ls-files", "-z", "*.py", "*.pyw"], capture_output=True)
    names = [n for n in listed.stdout.decode("utf-8", "replace").split("\0") if n] if listed.returncode == 0 else []
    return [target / n for n in names if (target / n).is_file()] if names else sorted(p for p in target.rglob("*.py") if "__pycache__" not in p.parts)


def check(targets: list[Path]) -> list[str]:
    out = []
    for path in (f for target in targets for f in files(target)):
        try:
            with tokenize.open(path) as stream:
                source = stream.read()
        except (OSError, SyntaxError, UnicodeDecodeError) as exc:
            out.append(f"{path}: {exc}")
            continue
        out += [f"{path}:{line}: {reason}" for line, reason in problems(source, str(path))]
    return out


def main(argv: list[str]) -> int:
    found = check([Path(a) for a in argv] or [REPO])
    for line in found:
        print(line)
    print(f"{len(found)} place(s) Python 3.11 cannot read" if found else "Python 3.11 can read everything")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
