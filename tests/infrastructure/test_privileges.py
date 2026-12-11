from __future__ import annotations

from framedoctor.infrastructure.windows.privileges import (
    ADD_TO_GROUP_COMMAND,
    PERFORMANCE_LOG_USERS_SID,
    CapturePrivileges,
    token_group_sids,
)

WHOAMI = '''"Everyone","Well-known group","S-1-1-0","Mandatory group, Enabled by default, Enabled group"
"BUILTIN\\Performance Log Users","Alias","S-1-5-32-559","Mandatory group, Enabled by default, Enabled group"
"Mandatory Label\\Medium Mandatory Level","Label","S-1-16-8192",""
'''


def test_group_sids_are_read_from_whoami_csv() -> None:
    sids = token_group_sids(WHOAMI)
    assert sids == {"S-1-1-0", PERFORMANCE_LOG_USERS_SID, "S-1-16-8192"}


def test_localized_group_names_do_not_matter() -> None:
    localized = '"VORDEFINIERT\\Leistungsprotokollbenutzer","Alias","S-1-5-32-559",""\n'
    assert PERFORMANCE_LOG_USERS_SID in token_group_sids(localized)


def test_trace_permission_needs_group_or_elevation() -> None:
    assert not CapturePrivileges(False, False).can_start_trace
    assert CapturePrivileges(True, False).can_start_trace
    assert CapturePrivileges(False, True).can_start_trace


def test_add_command_targets_the_well_known_sid() -> None:
    assert ADD_TO_GROUP_COMMAND.startswith("Add-LocalGroupMember -SID S-1-5-32-559 ")
