"""Property tests: the value spans the parsers record must point exactly at the
value tokens, whatever the layout, so a later edit can replace only them."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from framedoctor.infrastructure.formats.cfg_lines import parse_cfg
from framedoctor.infrastructure.formats.keyvalues import parse_keyvalues

KEY = st.from_regex(r"[A-Za-z_][A-Za-z0-9_.]{0,20}", fullmatch=True)
VALUE = st.text(alphabet=st.characters(blacklist_categories=("Cs", "Cc"), blacklist_characters='"\\'), max_size=20)
SPACE = st.sampled_from([" ", "\t", "\t\t", "  "])
NEWLINE = st.sampled_from(["\n", "\r\n"])


@st.composite
def videoconfig(draw: st.DrawFn) -> tuple[str, dict[str, str]]:
    # Keys that differ only in letter case are one setting for the game, so the cases use distinct keys.
    keys = draw(st.lists(KEY, max_size=12, unique_by=str.lower))
    entries = {k: draw(VALUE) for k in keys}
    nl = draw(NEWLINE)
    bom = draw(st.sampled_from(["", "\ufeff"]))
    nul = draw(st.sampled_from(["", "\x00"]))
    lines = [f'{bom}"VideoConfig"', "{"]
    for key, value in entries.items():
        lines.append(f'\t"{key}"{draw(SPACE)}"{value}"')
    lines.append("}")
    return nl.join(lines) + nl + nul, entries


@given(videoconfig())
@settings(max_examples=300)
def test_keyvalues_spans_cover_exactly_the_quoted_values(case: tuple[str, dict[str, str]]) -> None:
    text, entries = case
    block = parse_keyvalues(text).child("VideoConfig")
    assert block is not None
    assert block.values() == entries
    for node in block.children:
        assert node.span is not None
        start, end = node.span
        assert text[start:end] == f'"{entries[node.key]}"'


@st.composite
def cfg_file(draw: st.DrawFn) -> tuple[str, dict[str, str]]:
    keys = draw(st.lists(KEY, max_size=12, unique_by=str.lower))
    entries = {k: draw(VALUE.filter(lambda v: v.strip() == v and "//" not in v)) for k in keys}
    nl = draw(NEWLINE)
    lines = []
    for key, value in entries.items():
        if draw(st.booleans()):
            lines.append(f"bind_US_standard \"k\" \"+forward\" 0")
        quoted = draw(st.booleans()) or not value or " " in value or "\t" in value
        lines.append(f'{key}{draw(SPACE)}"{value}"' if quoted else f"{key}{draw(SPACE)}{value}")
    return nl.join(lines) + (nl if lines else ""), entries


@given(cfg_file())
@settings(max_examples=300)
def test_cfg_spans_cover_exactly_the_values(case: tuple[str, dict[str, str]]) -> None:
    text, entries = case
    parsed = parse_cfg(text)
    assert parsed.values() == entries
    for entry in parsed.entries:
        start, end = entry.span
        token = text[start:end]
        assert token in (f'"{entry.value}"', entry.value)
