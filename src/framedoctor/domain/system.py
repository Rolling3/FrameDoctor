"""System checks: turn read-only facts about the PC into findings.

Every check reports what it saw. A fact that could not be read gives
"unknown", never a guess. Advice for security or system settings always leaves
the decision to the user.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
import ntpath
from pathlib import PureWindowsPath

PERFORMANCE_LOG_USERS_SID = "S-1-5-32-559"
# Run by the user in an elevated PowerShell; the SID form also works on
# Windows versions where the group name is translated.
ADD_TO_GROUP_COMMAND = (
    f'Add-LocalGroupMember -SID {PERFORMANCE_LOG_USERS_SID} -Member "$env:USERDOMAIN\\$env:USERNAME"'
)
CFA_ENABLED = 1  # 0 off, 1 block, 2 audit, 3/4 disk-sector modes only
HIGH_PERFORMANCE_GPU = 2
COMMIT_PEAK_WARN = 0.9
HAGS_REQUESTED_ON = 2


class CheckStatus(Enum):
    OK = "ok"
    INFO = "info"
    WARN = "warn"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class AdapterFact:
    name: str
    pnp_id: str
    status: str
    virtual: bool


@dataclass(frozen=True, slots=True)
class DisplayFact:
    device: str
    adapter: str
    width: int
    height: int
    refresh_hz: int
    primary: bool


@dataclass(frozen=True, slots=True)
class PageFileFact:
    path: str
    initial_mb: int | None
    maximum_mb: int | None


@dataclass(frozen=True, slots=True)
class SystemFacts:
    capture_permission: bool | None = None
    hags_effective: bool | None = None
    hags_registry_mode: int | None = None
    game_mode_enabled: bool | None = None
    power_scheme_name: str | None = None
    cfa_mode: int | None = None
    cfa_protected_paths: tuple[str, ...] = ()
    # Programs the user allowed through Controlled Folder Access (full paths); empty when not readable.
    cfa_allowed_apps: tuple[str, ...] = ()
    adapters: tuple[AdapterFact, ...] = ()
    adapters_known: bool = True  # False when the adapter list could not be read
    displays: tuple[DisplayFact, ...] = ()
    gpu_preferences: dict[str, int | None] = field(default_factory=dict)  # game exe -> GpuPreference
    page_file_automatic: bool | None = None
    page_files: tuple[PageFileFact, ...] = ()
    commit_limit_mb: float | None = None
    commit_peak_mb: float | None = None
    ram_total_mb: float | None = None
    windowed_optimizations: bool | None = None


@dataclass(frozen=True, slots=True)
class SystemCheck:
    check_id: str
    status: CheckStatus
    summary: str  # English, for the terminal
    advice_ar: str


def _normal(path: str) -> PureWindowsPath:
    text = path.strip()
    for prefix in ("\\\\?\\UNC\\", "\\\\?\\", "\\\\.\\"):
        if text.startswith(prefix):
            text = ("\\\\" if "UNC" in prefix else "") + text[len(prefix):]
            break
    return PureWindowsPath(ntpath.normpath(text).lower())


def _under(path: str, folder: str) -> bool:
    """Is ``path`` inside ``folder``? Case-insensitive, '..' collapsed, drive roots
    and extended-length prefixes handled."""
    p, f = _normal(path), _normal(folder)
    return p == f or f in p.parents


def _capture(f: SystemFacts) -> SystemCheck:
    if f.capture_permission is None:
        return SystemCheck("capture_permission", CheckStatus.UNKNOWN, "could not read the access token",
                           "تعذّر قراءة صلاحيات الحساب الحالي.")
    if f.capture_permission:
        return SystemCheck("capture_permission", CheckStatus.OK, "PresentMon may start an ETW trace",
                           "الحساب يملك صلاحية بدء الالتقاط بدون admin.")
    return SystemCheck(
        "capture_permission", CheckStatus.WARN, "not in Performance Log Users and not elevated",
        "لبدء الالتقاط بدون admin، شغّل مرة واحدة في PowerShell بصلاحية admin ثم سجّل خروجاً ودخولاً: "
        f"{ADD_TO_GROUP_COMMAND} — هذا تغيير أمني، والقرار قرارك.",
    )


def _hags(f: SystemFacts) -> SystemCheck:
    if f.hags_effective is None:
        return SystemCheck("hags", CheckStatus.UNKNOWN, "the graphics kernel did not report HAGS",
                           "تعذّر قراءة حالة HAGS من التعريف.")
    state = "on" if f.hags_effective else "off"
    if f.hags_registry_mode == HAGS_REQUESTED_ON and not f.hags_effective:
        return SystemCheck(
            "hags", CheckStatus.WARN, "registry requests HAGS but the driver reports it off",
            "الإعدادات تطلب HAGS لكن التعريف يقول إنه غير مفعّل؛ قد تكون إعادة تشغيل مطلوبة، أو أن التعريف لا يطبّقه.",
        )
    registry = "HwSchMode not read" if f.hags_registry_mode is None else f"registry HwSchMode={f.hags_registry_mode}"
    return SystemCheck(
        "hags", CheckStatus.INFO, f"HAGS is {state} (driver report; {registry})",
        f"حالة HAGS الفعلية كما يذكرها التعريف: {'مفعّل' if f.hags_effective else 'غير مفعّل'}. "
        "مع HAGS غير مفعّل تكون قراءة PresentMon لزمن انشغال كرت الشاشة أدق. تغييره قرارك ويحتاج إعادة تشغيل.",
    )


def _game_mode(f: SystemFacts) -> SystemCheck:
    if f.game_mode_enabled is None:
        return SystemCheck("game_mode", CheckStatus.UNKNOWN, "Game Mode value not found", "تعذّر قراءة حالة Game Mode.")
    if f.game_mode_enabled:
        return SystemCheck("game_mode", CheckStatus.OK, "Game Mode is on", "Game Mode مفعّل.")
    return SystemCheck("game_mode", CheckStatus.WARN, "Game Mode is off",
                       "Game Mode غير مفعّل، بخلاف ما هو متوقع لهذا الجهاز.")


def _power(f: SystemFacts) -> SystemCheck:
    name = (f.power_scheme_name or "").strip()
    if not name:
        return SystemCheck("power_plan", CheckStatus.UNKNOWN, "active power plan not read",
                           "تعذّر قراءة خطة الطاقة الحالية.")
    return SystemCheck("power_plan", CheckStatus.INFO, f"active power plan: {name}", f"خطة الطاقة الحالية: {name}.")


def _cfa(f: SystemFacts, game_files: Mapping[str, str]) -> SystemCheck:
    if f.cfa_mode is None:
        return SystemCheck("cfa", CheckStatus.UNKNOWN, "Controlled Folder Access state not read",
                           "تعذّر قراءة حالة Controlled Folder Access.")
    if f.cfa_mode != CFA_ENABLED:
        return SystemCheck("cfa", CheckStatus.INFO, f"Controlled Folder Access does not block (mode {f.cfa_mode})",
                           "Controlled Folder Access لا يمنع الكتابة حالياً (مطفأ أو في وضع المراقبة فقط).")
    blocked = [fid for fid, path in game_files.items() if any(_under(path, d) for d in f.cfa_protected_paths)]
    if blocked:
        return SystemCheck(
            "cfa", CheckStatus.WARN, f"Controlled Folder Access is on and protects: {', '.join(blocked)}",
            "Controlled Folder Access مفعّل وملفات إعدادات هذه اللعبة داخل مجلد محمي، فأي كتابة عليها ستُمنع. "
            "لن تعطّله الأداة ولن تضيف استثناءات؛ إن أردت السماح فهذا قرار أمني تتخذه أنت.",
        )
    return SystemCheck(
        "cfa", CheckStatus.INFO, "Controlled Folder Access is on; this game's settings files are not blocked",
        "Controlled Folder Access مفعّل، لكن ملفات إعدادات هذه اللعبة خارج المجلدات المحمية، فلن تُمنع الكتابة عليها.",
    )


def _virtual_adapters(f: SystemFacts) -> SystemCheck:
    if not f.adapters_known:
        return SystemCheck("virtual_adapters", CheckStatus.UNKNOWN, "display adapters could not be listed",
                           "تعذّر قراءة قائمة بطاقات العرض.")
    virtual = [a for a in f.adapters if a.virtual]
    if not virtual:
        return SystemCheck("virtual_adapters", CheckStatus.OK, "no virtual display adapters",
                           "لا توجد بطاقات عرض افتراضية.")
    names = ", ".join(a.name for a in virtual)
    if not f.displays:  # a PC running a game has a display: none at all means they were not read
        return SystemCheck(
            "virtual_adapters", CheckStatus.UNKNOWN, f"virtual adapter present, displays not read: {names}",
            f"توجد بطاقة عرض افتراضية ({names})، لكن تعذّرت قراءة الشاشات فلا يُعرف إن كانت تشغّل واحدة منها.",
        )
    # The display names its adapter as Windows lists it, so the names are compared whole: a short virtual
    # adapter name inside a real adapter's name ("Display" in "AMD Radeon Display Engine") is not a match.
    driving = [d for d in f.displays
               if any(a.name.strip() and a.name.strip().lower() == d.adapter.strip().lower() for a in virtual)]
    if driving:
        return SystemCheck(
            "virtual_adapters", CheckStatus.WARN, f"virtual adapter drives a display: {names}",
            f"البطاقة الافتراضية ({names}) تشغّل شاشة الآن، وقد ترسم اللعبة عليها بدل كرت الشاشة الحقيقي.",
        )
    return SystemCheck(
        "virtual_adapters", CheckStatus.INFO, f"virtual adapter present but drives no display: {names}",
        f"البطاقة الافتراضية ({names}) موجودة لكنها لا تشغّل أي شاشة حالياً.",
    )


def _gpu_preference(f: SystemFacts) -> SystemCheck:
    if not f.gpu_preferences:
        return SystemCheck("gpu_preference", CheckStatus.UNKNOWN, "game executable not found",
                           "لم يُعثر على ملف تشغيل اللعبة لمعرفة تفضيل كرت الشاشة.")
    missing = [exe for exe, pref in f.gpu_preferences.items() if pref != HIGH_PERFORMANCE_GPU]
    if not missing:
        return SystemCheck("gpu_preference", CheckStatus.OK, "game set to the high-performance GPU",
                           "اللعبة مضبوطة على كرت الشاشة عالي الأداء في إعدادات Windows Graphics.")
    # Only a virtual adapter that was seen makes this a warning; an adapter list that was not read shows none.
    has_virtual = any(a.virtual for a in f.adapters)
    names = ", ".join(PureWindowsPath(m).name for m in missing)
    why = ("مع وجود بطاقة عرض افتراضية، ضبطه يضمن أن ترسم اللعبة على كرت الشاشة الحقيقي." if has_virtual
           else "ضبطه يضمن أن ترسم اللعبة على كرت الشاشة الأقوى إن كان في الجهاز أكثر من كرت.")
    return SystemCheck(
        "gpu_preference", CheckStatus.WARN if has_virtual else CheckStatus.INFO,
        f"no high-performance GPU preference for: {names}",
        f"لا يوجد تفضيل 'High performance' لـ {names} في Settings > System > Display > Graphics. {why}",
    )


def _megabytes(value: float | None) -> float | None:
    """A size in MB that can be real: finite and above zero (a damaged read gives 0, a negative or NaN)."""
    return value if value is not None and math.isfinite(value) and value > 0 else None


def _page_file_size(p: PageFileFact) -> str:
    def known(size: object) -> int | None:
        return size if isinstance(size, int) and not isinstance(size, bool) and size > 0 else None

    initial, maximum = known(p.initial_mb), known(p.maximum_mb)
    if initial and maximum:
        return f"{initial}-{maximum} MB"
    if maximum:
        return f"up to {maximum} MB"
    if initial:
        return f"from {initial} MB"
    return "system-sized"


def _page_file(f: SystemFacts) -> SystemCheck:
    limit, peak_mb = _megabytes(f.commit_limit_mb), f.commit_peak_mb
    if f.page_file_automatic is None or limit is None or peak_mb is None or not math.isfinite(peak_mb) or peak_mb < 0:
        return SystemCheck("page_file", CheckStatus.UNKNOWN, "page file settings not read",
                           "تعذّر قراءة إعدادات ملف الترحيل.")
    sizes = ", ".join(_page_file_size(p) for p in f.page_files) or "none"
    managed = "system managed" if f.page_file_automatic else f"fixed: {sizes}"
    # A page file whose initial size is its maximum cannot grow; unknown sizes might.
    can_grow = bool(f.page_file_automatic) or not f.page_files or any(
        not (isinstance(p.initial_mb, int) and isinstance(p.maximum_mb, int) and p.initial_mb >= p.maximum_mb)
        for p in f.page_files)
    if peak_mb > limit:
        # Nothing commits more than its limit: the limit was larger at the peak. Either the page file grew then
        # and has shrunk since, or (when it cannot grow) its size was changed after the peak.
        peak = 1.0
        if can_grow:
            summary = (f"page file {managed}; commit peak since boot reached 100% of the limit, and the page file "
                       "had to grow")
            reached = "وصل 100% من الحد، فاضطر ملف الترحيل للتوسع أثناء التشغيل"
        else:
            summary = f"page file {managed}; commit peak since boot reached 100% of the limit, which has changed since"
            reached = "وصل 100% من الحد، والحد تغيّر بعد ذلك"
    else:
        peak = peak_mb / limit
        summary = f"page file {managed}; commit peak since boot {peak:.0%} of the limit"
        reached = f"وصل {peak:.0%} من الحد الحالي"
    if peak >= COMMIT_PEAK_WARN and not f.page_file_automatic:
        why = ("ملف ترحيل بحجم ابتدائي صغير يتوسع أثناء اللعب وقد يسبب ذلك تقطعاً، وبعض الألعاب تظهر عندها رسالة "
               "DirectX عن حجم ملف الترحيل. جعله يُدار من النظام أو رفع حجمه الابتدائي (16 GB مثلاً) إعداد نظام تغيّره أنت."
               if can_grow else
               "ملف الترحيل ثابت الحجم فلا يتوسع؛ عند بلوغ الحد قد تظهر أخطاء نفاد الذاكرة أو رسالة DirectX عن حجم ملف "
               "الترحيل. رفع حجمه أو جعله يُدار من النظام إعداد نظام تغيّره أنت.")
        return SystemCheck("page_file", CheckStatus.WARN, summary,
                           f"أعلى استخدام للذاكرة (commit) منذ التشغيل {reached}. {why}")
    if peak >= COMMIT_PEAK_WARN:
        return SystemCheck(
            "page_file", CheckStatus.INFO, summary,
            f"أعلى استخدام للذاكرة (commit) منذ التشغيل {reached}؛ ملف الترحيل يُدار من النظام ويتوسع عند الحاجة.",
        )
    return SystemCheck("page_file", CheckStatus.OK, summary, "ملف الترحيل يترك هامشاً كافياً للذاكرة.")


def _displays(f: SystemFacts) -> SystemCheck:
    if not f.displays:
        return SystemCheck("displays", CheckStatus.UNKNOWN, "no active displays read", "تعذّر قراءة الشاشات.")
    def mode(d: DisplayFact) -> str:
        # Windows gives 0 or 1 Hz for "the hardware's default" and 0x0 when it did not report the size.
        size = f"{d.width}x{d.height}" if d.width > 0 and d.height > 0 else "size not reported"
        return size + (f"@{d.refresh_hz}Hz" if d.refresh_hz > 1 else "")

    parts = [f"{mode(d)} on {d.adapter}{' (primary)' if d.primary else ''}" for d in f.displays]
    return SystemCheck("displays", CheckStatus.INFO, "; ".join(parts),
                       "الشاشات النشطة وكرت الشاشة الذي يشغّل كل واحدة منها: " + "؛ ".join(parts))


def _windowed(f: SystemFacts) -> SystemCheck:
    if f.windowed_optimizations is None:
        return SystemCheck("windowed_optimizations", CheckStatus.UNKNOWN, "setting not found",
                           "تعذّر قراءة إعداد Optimizations for windowed games.")
    state = "on" if f.windowed_optimizations else "off"
    return SystemCheck("windowed_optimizations", CheckStatus.INFO, f"optimizations for windowed games: {state}",
                       f"Optimizations for windowed games: {'مفعّل' if f.windowed_optimizations else 'غير مفعّل'}.")


def evaluate_system(facts: SystemFacts, game_files: Mapping[str, str]) -> list[SystemCheck]:
    """``game_files`` maps a settings file id to its full path."""
    return [
        _capture(facts),
        _hags(facts),
        _game_mode(facts),
        _power(facts),
        _cfa(facts, game_files),
        _virtual_adapters(facts),
        _gpu_preference(facts),
        _page_file(facts),
        _displays(facts),
        _windowed(facts),
    ]


# Public name for other layers.
is_under = _under
