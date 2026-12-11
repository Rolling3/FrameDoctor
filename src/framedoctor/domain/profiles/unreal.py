"""Profiles for games FrameDoctor does not know by name.

Unreal Engine games share one settings file, ``GameUserSettings.ini``, with the
engine's scalability groups (``[ScalabilityGroups] sg.*``: 0 = Low, 1 = Medium,
2 = High, 3 = Epic, 4 = Cinematic) and the V-Sync switch of the game's
``GameUserSettings`` section. Those keys mean the same in every Unreal game, so
they can be tuned without knowing the game; nothing else in the file is
touched, and only keys the file already has are changed, never added.

Modes follow the profiles written for single games: Performance sets every
group to Low, Balanced to Medium and Quality to High; textures follow the
GPU's video memory in Balanced and Quality and are left alone in Performance;
the resolution scale stays at native (100) in every mode and V-Sync stays off.

A game that is neither known by name nor an Unreal game with that file gets a
profile without settings: the system checks and frame-time capture still apply.
"""

from __future__ import annotations

import re

from framedoctor.domain.catalog import InstalledGame, Support
from framedoctor.domain.hardware import UNKNOWN, Hardware
from framedoctor.domain.profiles.generic import HAND_ANTI_CHEAT, PREFS_BASE, found_profile_files
from framedoctor.domain.profiles.model import GameProfile, Impact, ProfileFile, Recommendation, ValueRange
from framedoctor.domain.profiles.tuning import Mode, pick

FILE_ID = "gameusersettings"
SCALABILITY = "ScalabilityGroups"
LEVELS = ValueRange(allowed=("0", "1", "2", "3", "4"))
BOOL_TEXT = ValueRange(allowed=("True", "False"))
LEVEL_NAMES = {"0": "Low", "1": "Medium", "2": "High", "3": "Epic", "4": "Cinematic"}
ANTI_CHEAT = "not known: FrameDoctor has not checked this game's rules about its settings file"

# Scalability group -> (menu label, impact, Arabic reason, English reason).
GROUPS: dict[str, tuple[str, tuple[Impact, ...], str, str]] = {
    "ViewDistanceQuality": (
        "View Distance", (Impact.CPU, Impact.GPU),
        "مسافة رؤية أقل تعني أجساماً أقل يرسلها المعالج للرسم في كل إطار (draw calls).",
        "A shorter view distance means fewer objects the CPU sends to be drawn each frame (draw calls)."),
    "AntiAliasingQuality": (
        "Anti-Aliasing", (Impact.GPU,),
        "تنعيم الحواف يُحسب على كرت الشاشة لكل إطار؛ المستوى الأدنى أخف لكن الحواف تظهر أخشن.",
        "Anti-aliasing is GPU work every frame; the lowest level is lighter but edges look rougher."),
    "ShadowQuality": (
        "Shadows", (Impact.CPU, Impact.GPU),
        "الظلال تضيف مرور رسم إضافياً لكل مصدر ضوء، على المعالج وكرت الشاشة.",
        "Shadows add an extra drawing pass for every light, on the CPU and the GPU."),
    "GlobalIlluminationQuality": (
        "Global Illumination", (Impact.GPU,),
        "الإضاءة العامة من أثقل ما يرسمه كرت الشاشة في محرك Unreal؛ المستوى الأقل يخففها.",
        "Global illumination is among the heaviest GPU work in Unreal Engine; a lower level lightens it."),
    "ReflectionQuality": (
        "Reflections", (Impact.GPU,),
        "الانعكاسات عمل إضافي على كرت الشاشة في كل إطار.",
        "Reflections are extra GPU work every frame."),
    "PostProcessQuality": (
        "Post Processing", (Impact.GPU,),
        "مؤثرات ما بعد المعالجة تُحسب على كرت الشاشة لكل إطار.",
        "Post-processing effects are computed on the GPU every frame."),
    "EffectsQuality": (
        "Effects", (Impact.CPU, Impact.GPU),
        "الانفجارات والدخان والجزيئات تكثر في القتال؛ المستوى الأقل يقلل عملها.",
        "Explosions, smoke and particles pile up in fights; a lower level reduces their work."),
    "FoliageQuality": (
        "Foliage", (Impact.CPU, Impact.GPU),
        "النباتات الأقل كثافة تعني رسماً أقل في كل إطار.",
        "Less dense foliage means less drawing each frame."),
    "ShadingQuality": (
        "Shading", (Impact.GPU,),
        "جودة التظليل تحدد دقة حسابات الإضاءة على الأسطح لكل بكسل.",
        "Shading quality sets how detailed the per-pixel lighting of surfaces is."),
}

WARNING_AR = (
    "لعبة مبنية على Unreal Engine: نضبط فقط مستويات الجودة القياسية للمحرك و V-Sync الموجودة في ملف إعداداتها. "
    "لم نتحقق من قواعد الحماية من الغش فيها، وقد تعيد كتابة الملف عند التشغيل، فتحقق بعد أول تشغيل."
)
WARNING_EN = (
    "An Unreal Engine game: only the engine's standard quality levels and V-Sync already in its settings file "
    "are changed. Its anti-cheat rules were not checked, and it may rewrite the file at start, so "
    "use Verify after the first start."
)
FILES_AR = (
    "إعدادات هذه اللعبة من ملفاتها في مجلدات المستخدم: يمكنك تغيير أي إعداد قيمته صح/خطأ أو رقم، ونقترح إطفاء بعض "
    "المؤثرات من أسمائها. لم نتحقق من معنى القيم عند اللعبة ولا من قواعد الحماية من الغش فيها، فتحقق بعد أول تشغيل."
)
FILES_EN = (
    "This game's settings come from its own files in the user folders: any true/false or number setting can be "
    "changed, and a few effects are suggested off by their names. What the game makes of the values and its "
    "anti-cheat rules were not checked, so use Verify after the first start."
)
PREFS_AR = (
    "إعدادات هذه اللعبة محفوظة في سجل Windows، ونغيّر مفتاحها الخاص فقط: يمكنك تغيير أي إعداد قيمته صح/خطأ أو رقم، "
    "ونقترح إطفاء بعض المؤثرات من أسمائها. لم نتحقق من معنى القيم عند اللعبة ولا من قواعد الحماية من الغش فيها، "
    "فتحقق بعد أول تشغيل."
)
PREFS_EN = (
    "This Unity game keeps its settings in the Windows registry, and only its own key is changed: any true/false or "
    "number setting can be changed, and a few effects are suggested off by their names. What the game makes of the "
    "values and its anti-cheat rules were not checked, so use Verify after the first start."
)
# Unity's editor keeps a project's PlayerPrefs in the same key as the built game: it must be closed too.
UNITY_EDITOR = "Unity.exe"
FILES_SHOWN_AR = "وجدنا ملفات إعدادات لهذه اللعبة لكن FrameDoctor لا يكتب فيها؛ تُعرض للقراءة فقط، وفحوص النظام تنطبق عليها."
FILES_SHOWN_EN = ("Settings files of this game were found, but FrameDoctor does not write them; they are shown only, "
                  "and the system checks still apply.")
CHECKS_AR = {
    "unity": "إن كانت هذه اللعبة تحفظ إعداداتها في سجل Windows فستظهر هنا بعد أن تشغّلها مرة وتغلقها وتحدّث القائمة. ",
    "unreal": "لم نجد لهذه اللعبة ملف GameUserSettings.ini فيه مستويات الجودة القياسية للمحرك في Local AppData. ",
}
CHECKS_EN = {
    "unity": "If this Unity game keeps its settings in the Windows registry, they show here after you start it once, "
    "close it and refresh the list. ",
    "unreal": "No GameUserSettings.ini with the engine's standard quality levels was found for this game in "
    "Local AppData. ",
}
CHECKS_TAIL_AR = "لا إعدادات تلقائية لهذه اللعبة بعد؛ فحوص النظام تنطبق عليها، ويمكن قياس إطاراتها بالأمر capture."
CHECKS_TAIL_EN = (
    "No automatic settings for this game yet; the system checks still apply, and the capture command measures its "
    "frame times."
)


def _find(keys: frozenset[str], name: str) -> str | None:
    """The file's own spelling of ``name`` (letter case ignored), when the file has it once."""
    found = [k for k in keys if k.lower() == name.lower()]
    return found[0] if len(found) == 1 else None


def _vsync_key(keys: frozenset[str]) -> str | None:
    """bUseVSync of the game's user settings class (``[/Script/<Module>.<Name>UserSettings]``), when
    exactly one such section has it; with two, which one the game reads is not known."""
    found = []
    for key in keys:
        section, _, name = key.rpartition("/")
        lowered = section.lower()
        if name.lower() == "busevsync" and lowered.startswith("/script/") and lowered.endswith("usersettings"):
            found.append(key)
    return found[0] if len(found) == 1 else None


def _textures(mode: Mode, hw: Hardware) -> str:
    """By video memory: Epic from about 10 GB, High from 6 GB, Medium from 4 GB; Balanced stops at High."""
    if hw.vram_mb is None:
        return "1" if mode is Mode.BALANCED else "2"
    best = "3" if hw.vram_at_least(10) else "2" if hw.vram_at_least(6) else "1" if hw.vram_at_least(4) else "0"
    return min(best, "2") if mode is Mode.BALANCED else best


def recommendations(keys: frozenset[str], mode: Mode = Mode.PERFORMANCE,
                    hw: Hardware = UNKNOWN) -> tuple[Recommendation, ...]:
    """Rows for the shared keys this file has; a key the file lacks gets no row."""
    level = pick(mode, "0", "1", "2")
    rows: list[Recommendation] = []
    resolution = _find(keys, f"{SCALABILITY}/sg.ResolutionQuality")
    if resolution is not None:
        # Above 100 the game renders more pixels than the screen has. Below 100 is the player's
        # upscaling choice (render scale, DLSS, FSR): Performance and Balanced leave it, Quality
        # renders at native.
        rows.append(Recommendation(
            FILE_ID, resolution, "100", "Resolution Scale: 100%", (Impact.GPU, Impact.PACING),
            "دقة الرسم فوق 100% ترسم بكسلات أكثر مما في الشاشة فتكلّف كرت الشاشة بلا فائدة تُذكر. ما تحت 100% "
            "اختيارك للتكبير (render scale أو DLSS أو FSR) فيبقى كما هو، إلا في وضع الجودة حيث نرسم بالدقة الأصلية.",
            ValueRange(minimum=10, maximum=200),
            lighter=None if mode is Mode.QUALITY else ValueRange(minimum=10, maximum=100),
            reason_en="A resolution scale above 100% draws more pixels than the screen has, costing GPU time for "
            "little gain. Below 100% is your upscaling choice (render scale, DLSS or FSR) and stays as it is, "
            "except in Quality, which renders at native resolution."))
    vsync = _vsync_key(keys)
    if vsync is not None:
        rows.append(Recommendation(
            FILE_ID, vsync, "False", "V-Sync: Off", (Impact.LATENCY, Impact.PACING),
            "V-Sync يربط كل إطار بموعد تحديث الشاشة؛ الإطار الذي يفوت الموعد ينتظر التحديث التالي فيتضاعف زمنه.",
            BOOL_TEXT,
            reason_en="V-Sync ties every frame to the display's refresh; a frame that misses it waits for the next "
            "one, doubling its time."))
    for group, (label, impact, reason_ar, reason_en) in GROUPS.items():
        key = _find(keys, f"{SCALABILITY}/sg.{group}")
        if key is not None:
            rows.append(Recommendation(FILE_ID, key, level, f"{label}: {LEVEL_NAMES[level]}", impact, reason_ar,
                                       LEVELS, reason_en=reason_en))
    textures = _find(keys, f"{SCALABILITY}/sg.TextureQuality")
    if textures is not None and mode is not Mode.PERFORMANCE:
        value = _textures(mode, hw)
        rows.append(Recommendation(
            FILE_ID, textures, value, f"Textures: {LEVEL_NAMES[value]}", (Impact.VRAM, Impact.PACING),
            "الخامات تكلّف ذاكرة كرت الشاشة لا زمن الإطار ما دامت تتسع لها؛ إن امتلأت الذاكرة ظهر التقطيع. "
            "Epic تحتاج نحو 10 GB، و High نحو 6 GB، و Medium نحو 4 GB.",
            LEVELS,
            reason_en="Textures cost video memory, not frame time, while they fit; when memory fills up, stutter "
            "follows. Epic needs about 10 GB, High about 6 GB, Medium about 4 GB."))
    return tuple(rows)


_RECORDED = re.compile(r"(?!\.\.?\\)[^\\/:*?\"<>|{}\x00-\x1f]+\\Saved\\Config\\[A-Za-z]+\\GameUserSettings\.ini",
                       re.IGNORECASE)


def recorded_file(file_id: str, base: str, relative: str) -> ProfileFile | None:
    """The settings file a change record of a found game names, when it is an Unreal user settings file under
    Local AppData; None for anything else. Lets verify reach the file a change was made to
    after the game stopped listing it (file gone, unreadable, or another platform's file is newer)."""
    if file_id != FILE_ID or base != "local_app_data" or not _RECORDED.fullmatch(relative):
        return None
    return ProfileFile(FILE_ID, f"%LOCALAPPDATA%\\{relative}", "ini", True, base="local_app_data", relative=relative)


def catalog_profile(game: InstalledGame, mode: Mode = Mode.PERFORMANCE, hw: Hardware = UNKNOWN) -> GameProfile:
    """The profile of a game found on this PC that has no profile of its own."""
    capture = tuple(dict.fromkeys(exe.name for exe in game.executables))
    if game.support is Support.UNREAL and game.unreal is not None:
        relative = game.unreal.relative
        others = found_profile_files(game, skip=("local_app_data", relative))
        return GameProfile(
            game_id=game.game_id,
            name=game.name,
            process_names=game.process_names,
            launcher_process_names=game.launcher_process_names,
            anti_cheat=ANTI_CHEAT,
            warning_ar=WARNING_AR,
            warning_en=WARNING_EN,
            files=(ProfileFile(FILE_ID, f"%LOCALAPPDATA%\\{relative}", "ini", True, base="local_app_data",
                               relative=relative), *others),
            recommendations=recommendations(game.unreal.keys, mode, hw),
            capture_names=capture,
            catalog_mode=mode.value,
            # The engine's menu values are still written; nothing typed by hand or guessed by name is.
            hand_edits_refused=HAND_ANTI_CHEAT if game.anti_cheat else None,
        )
    found = found_profile_files(game, writable=game.support is Support.FILES)
    if found:
        writable = [f for f in found if f.writable]
        keys = [f for f in writable if f.base == PREFS_BASE]
        launchers = game.launcher_process_names
        if keys and UNITY_EDITOR.lower() not in {name.lower() for name in launchers}:
            launchers = (*launchers, UNITY_EDITOR)
        if game.support is not Support.FILES:
            warning_ar, warning_en = FILES_SHOWN_AR, FILES_SHOWN_EN
        elif keys and len(keys) == len(writable):
            warning_ar, warning_en = PREFS_AR, PREFS_EN
        else:
            warning_ar, warning_en = FILES_AR, FILES_EN
        return GameProfile(
            game_id=game.game_id,
            name=game.name,
            process_names=game.process_names,
            launcher_process_names=launchers,
            anti_cheat=ANTI_CHEAT,
            warning_ar=warning_ar,
            warning_en=warning_en,
            files=found,
            recommendations=(),
            capture_names=capture,
            catalog_mode=mode.value,
        )
    return GameProfile(
        game_id=game.game_id,
        name=game.name,
        process_names=game.process_names,
        launcher_process_names=game.launcher_process_names,
        anti_cheat=ANTI_CHEAT,
        warning_ar=CHECKS_AR.get(game.engine, "") + CHECKS_TAIL_AR,
        warning_en=CHECKS_EN.get(game.engine, "") + CHECKS_TAIL_EN,
        files=(),
        recommendations=(),
        capture_names=capture,
    )
