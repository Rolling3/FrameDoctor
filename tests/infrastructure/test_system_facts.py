"""Reading the PC's facts: one that cannot be read stays unknown, and none stops the others."""

from __future__ import annotations

import contextlib
import json
from types import SimpleNamespace
from typing import Any

import pytest

from framedoctor.domain.system import CheckStatus, evaluate_system
from framedoctor.infrastructure.windows import graphics, perf_info
from framedoctor.infrastructure.windows import system_facts as sf

CIM = {
    "Adapters": [{"Name": "NVIDIA GeForce RTX 4060 Ti", "Pnp": "PCI\\VEN_10DE&DEV_2803", "Status": "OK"}],
    "PageFiles": [], "AutoPageFile": True, "RamBytes": 17179869184, "CfaMode": 0, "CfaFolders": [], "CfaAllowed": [],
}
POWER = "Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Balanced)\r\n"


def collect(monkeypatch: pytest.MonkeyPatch, cim: str | None = None, power: str = POWER, hags: Any = None,
            displays: Any = None) -> sf.SystemFacts:
    def run(args: list[str], **kwargs: Any) -> SimpleNamespace:
        if "powercfg" in str(args[0]).lower():
            return SimpleNamespace(stdout=power, returncode=0)
        return SimpleNamespace(stdout=json.dumps(CIM) if cim is None else cim, returncode=0)

    monkeypatch.setattr(sf.subprocess, "run", run)
    monkeypatch.setattr(sf, "_reg_value", lambda *a, **k: None)
    monkeypatch.setattr(sf, "_stored_gpu_preferences", lambda: {})
    monkeypatch.setattr(sf, "known_folder", lambda folder: None)
    monkeypatch.setattr(sf, "read_capture_privileges", lambda: SimpleNamespace(can_start_trace=True))
    monkeypatch.setattr(sf, "read_commit_charge", lambda: perf_info.CommitCharge(8000.0, 20000.0, 9000.0))
    monkeypatch.setattr(sf, "read_hags_state", hags or (lambda: graphics.HagsState(True, "x", 2, ())))
    monkeypatch.setattr(sf, "list_displays", displays or (lambda: []))
    return sf.collect_system_facts()


def statuses(facts: sf.SystemFacts) -> dict[str, CheckStatus]:
    return {c.check_id: c.status for c in evaluate_system(facts, {})}


def fails() -> Any:
    raise OSError("the call failed")


@pytest.mark.parametrize("value", [b"\x02\x00\x00\x00", "default", None, [2], True])
def test_a_hwschmode_stored_as_another_type_is_unknown_not_an_error(monkeypatch: pytest.MonkeyPatch,
                                                                   value: object) -> None:
    registry = SimpleNamespace(HKEY_LOCAL_MACHINE=1, OpenKey=lambda *a, **k: contextlib.nullcontext(object()),
                               QueryValueEx=lambda key, name: (value, 3))
    monkeypatch.setattr(graphics, "winreg", registry)
    assert graphics._registry_hw_sch_mode() is None


def test_a_hags_or_display_reader_that_fails_leaves_those_facts_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    facts = collect(monkeypatch, hags=fails, displays=fails)
    assert facts.hags_effective is None and facts.displays == ()
    found = statuses(facts)
    assert found["hags"] is CheckStatus.UNKNOWN and found["displays"] is CheckStatus.UNKNOWN
    assert found["page_file"] is CheckStatus.OK  # the other facts were still read


def test_a_byte_order_mark_before_the_powershell_output_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    facts = collect(monkeypatch, cim=chr(0xFEFF) + json.dumps(CIM))
    assert facts.adapters_known and facts.page_file_automatic is True and facts.ram_total_mb == 16384


def test_an_empty_adapter_list_means_the_adapters_were_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    facts = collect(monkeypatch, cim=json.dumps(dict(CIM, Adapters=[])))
    assert not facts.adapters_known and statuses(facts)["virtual_adapters"] is CheckStatus.UNKNOWN
    assert statuses(facts)["page_file"] is CheckStatus.OK


@pytest.mark.parametrize("output", ["Power Scheme GUID: 381b4222  (  )", "Power Scheme GUID: 381b4222  ()"])
def test_a_power_plan_without_a_name_is_not_read(monkeypatch: pytest.MonkeyPatch, output: str) -> None:
    assert collect(monkeypatch, power=output).power_scheme_name is None
