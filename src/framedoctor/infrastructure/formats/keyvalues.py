"""Valve KeyValues text format (Apex ``videoconfig.txt``, Steam ``.vdf`` files).

    "Key" "value"
    "Block" { "Nested" "value" }

Quoted or bare tokens, ``//`` comments, ``[$WIN32]``-style conditionals after a
value (ignored). Every value keeps the character span of its token, so a later
edit can replace exactly that token and leave every other byte untouched.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from framedoctor.infrastructure.formats.ini_lines import last_spelling_wins

_CONDITIONAL = re.compile(r"\[!?\$[A-Za-z0-9_|&!$ ]+\]")
ESCAPES = {"n": "\n", "t": "\t", "\\": "\\", '"': '"'}


class KeyValuesError(ValueError):
    pass


@dataclass(slots=True)
class KvNode:
    key: str
    value: str | None = None  # leaf value; None for a block
    children: list[KvNode] = field(default_factory=list)
    span: tuple[int, int] | None = None  # source span of the value token

    def child(self, key: str) -> KvNode | None:
        """Last child with this key (case-insensitive), as Valve tools resolve duplicates."""
        wanted = key.lower()
        found = None
        for node in self.children:
            if node.key.lower() == wanted:
                found = node
        return found

    def count(self, key: str) -> int:
        """How many children have this key (case-insensitive)."""
        wanted = key.lower()
        return sum(1 for node in self.children if node.key.lower() == wanted)

    def path(self, *keys: str) -> KvNode | None:
        node: KvNode | None = self
        for key in keys:
            node = node.child(key) if node is not None else None
        return node

    def values(self) -> dict[str, str]:
        """Leaf children as a dict; a later duplicate wins, also when spelled in other letter case."""
        return last_spelling_wins((c.key, c.value) for c in self.children if c.value is not None)


@dataclass(frozen=True, slots=True)
class _Token:
    kind: str  # "str", "{", "}"
    text: str
    start: int
    end: int


def _tokens(text: str) -> Iterator[_Token]:
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r\n\ufeff\x00":  # Source engine files may end with a NUL byte
            i += 1
        elif text.startswith("//", i):
            while i < n and text[i] not in "\r\n":
                i += 1
        elif ch in "{}":
            yield _Token(ch, ch, i, i + 1)
            i += 1
        elif ch == "[" and (match := _CONDITIONAL.match(text, i)):
            i = match.end()  # platform conditional such as [$WIN32] or [!$X360]: ignored
        elif ch == '"':
            start, i, out = i, i + 1, []
            while True:
                if i >= n:
                    raise KeyValuesError(f"unterminated string starting at offset {start}")
                c = text[i]
                if c == "\\" and i + 1 < n and text[i + 1] in ESCAPES:
                    out.append(ESCAPES[text[i + 1]])
                    i += 2
                elif c == '"':
                    i += 1
                    break
                else:
                    out.append(c)
                    i += 1
            yield _Token("str", "".join(out), start, i)
        else:
            start = i
            while i < n and text[i] not in ' \t\r\n{}"':
                i += 1
            yield _Token("str", text[start:i], start, i)


def parse_keyvalues(text: str) -> KvNode:
    root = KvNode(key="")
    stack = [root]
    pending: _Token | None = None
    for token in _tokens(text):
        if token.kind == "}":
            if pending is not None:
                raise KeyValuesError(f"key {pending.text!r} has no value")
            if len(stack) == 1:
                raise KeyValuesError(f"unexpected '}}' at offset {token.start}")
            stack.pop()
        elif token.kind == "{":
            if pending is None:
                raise KeyValuesError(f"block without a key at offset {token.start}")
            node = KvNode(key=pending.text)
            stack[-1].children.append(node)
            stack.append(node)
            pending = None
        elif pending is None:
            pending = token
        else:
            stack[-1].children.append(KvNode(key=pending.text, value=token.text, span=(token.start, token.end)))
            pending = None
    if pending is not None:
        raise KeyValuesError(f"key {pending.text!r} has no value")
    if len(stack) != 1:
        raise KeyValuesError(f"block {stack[-1].key!r} is not closed")
    return root
