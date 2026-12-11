"""Rocket League profile: the Advanced Video effects and V-Sync, in TASystemSettings.ini.

Keys come from a real ``TASystemSettings.ini`` (Unreal Engine 3). The menu's
on/off effects write ``[SystemSettings]`` keys of the same names that the
game's own Low and High detail presets in the same file set
(``[SystemSettingsProfileDetailLow]`` / ``[SystemSettingsProfileDetailHigh]``).
Render quality, render detail, texture and world detail, dynamic shadows, high
quality shaders and the frame cap are left out: which key each writes was not
confirmed. The render scale (``ScreenPercentage``) is your choice and stays.

Performance turns every effect off; Balanced adds Bloom; Quality turns on the
effects the High preset has, except Motion Blur, which stays off. The file is
in Documents, which Controlled Folder Access protects by default. Anti-cheat:
Easy Anti-Cheat; Psyonix and Epic have published nothing about this file
either way.
"""

from __future__ import annotations

from framedoctor.domain.hardware import UNKNOWN, Hardware
from framedoctor.domain.profiles.model import GameProfile, Impact, ProfileFile, Recommendation, ValueRange
from framedoctor.domain.profiles.tuning import Mode, pick

FILE_ID = "tasystemsettings"
STEAM_APP_ID = "252950"
EPIC_APP_NAME = "Sugar"
RELATIVE = "My Games\\Rocket League\\TAGame\\Config\\TASystemSettings.ini"
BOOL_TEXT = ValueRange(allowed=("True", "False"))
ON_OFF = {"True": "On", "False": "Off"}


def _effect(key: str, label: str, value: str, impact: tuple[Impact, ...], reason_ar: str,
            reason_en: str) -> Recommendation:
    return Recommendation(FILE_ID, f"SystemSettings/{key}", value, f"{label}: {ON_OFF[value]}", impact, reason_ar,
                          BOOL_TEXT, reason_en=reason_en)


def recommendations(mode: Mode = Mode.PERFORMANCE, hw: Hardware = UNKNOWN) -> tuple[Recommendation, ...]:
    high = pick(mode, "False", "False", "True")
    return (
        _effect("AmbientOcclusion", "Ambient Occlusion", high, (Impact.GPU,),
                "الإظلال المحيطي يحسب ظلالًا خفيفة في الزوايا على كرت الشاشة لكل إطار؛ وضع الجودة وحده يشغّله.",
                "Ambient occlusion computes soft corner shadows on the GPU every frame; only Quality turns it on."),
        _effect("DepthOfField", "Depth of Field", high, (Impact.GPU,),
                "عمق المجال يطمس الخلفية في الإعادات والقوائم؛ عمل إضافي على كرت الشاشة.",
                "Depth of field blurs the background in replays and menus; extra GPU work."),
        _effect("Bloom", "Bloom", pick(mode, "False", "True", "True"), (Impact.GPU,),
                "التوهّج حول الأضواء خفيف الكلفة؛ يُطفأ في وضع الأداء فقط.",
                "Glow around lights costs little; only Performance turns it off."),
        _effect("bAllowLightShafts", "Light Shafts", high, (Impact.GPU,),
                "أشعة الضوء مرور رسم إضافي على كرت الشاشة؛ وضع الجودة وحده يشغّلها.",
                "Light shafts are an extra GPU pass; only Quality turns them on."),
        _effect("LensFlares", "Lens Flares", high, (Impact.GPU,),
                "وهج العدسة مؤثر يُرسم فوق الصورة؛ وضع الجودة وحده يشغّله.",
                "Lens flares are drawn over the picture; only Quality turns them on."),
        _effect("MotionBlur", "Motion Blur", "False", (Impact.GPU, Impact.PACING),
                "ضبابية الحركة تطمس الكرة والسيارات أثناء السرعة؛ تبقى مطفأة في كل الأوضاع.",
                "Motion blur smears the ball and cars at speed; it stays off in every mode."),
        _effect("UseVsync", "Vertical Sync", "False", (Impact.LATENCY, Impact.PACING),
                "V-Sync يربط كل إطار بموعد تحديث الشاشة؛ الإطار الذي يفوت الموعد ينتظر التحديث التالي فيتضاعف زمنه.",
                "V-Sync ties every frame to the display's refresh; a frame that misses it waits for the next one, "
                "doubling its time."),
    )


ROCKET_LEAGUE = GameProfile(
    game_id="rocketleague",
    name="Rocket League",
    process_names=("RocketLeague.exe",),
    launcher_process_names=("EpicGamesLauncher.exe", "steam.exe"),
    anti_cheat="Easy Anti-Cheat (Psyonix and Epic have published nothing about TASystemSettings.ini either way)",
    warning_ar=(
        "Rocket League تستخدم Easy Anti-Cheat، ولم تنشر Psyonix أو Epic شيئًا عن تعديل TASystemSettings.ini لا "
        "سماحًا ولا منعًا. نغيّر فقط مؤثرات الصورة و V-Sync، بقيم تكتبها القائمة نفسها، واللعبة ومشغّلها مغلقان. "
        "الملف في مجلد المستندات الذي تحميه ميزة Controlled Folder Access افتراضيًا، فقد يرفض Windows الكتابة إلى أن "
        "تسمح أنت لـ FrameDoctor بذلك."
    ),
    warning_en=(
        "Rocket League uses Easy Anti-Cheat, and Psyonix and Epic have published nothing about editing "
        "TASystemSettings.ini either way. Only the picture effects and V-Sync are changed, to values the menu "
        "writes, with the game and its launcher closed. The file is in Documents, which Controlled Folder Access "
        "protects by default, so Windows may refuse the write until you allow FrameDoctor."
    ),
    files=(
        ProfileFile(FILE_ID, "Documents\\" + RELATIVE, "ini", True, base="documents", relative=RELATIVE),
    ),
    capture_names=("RocketLeague.exe",),
    recommendations=recommendations(),
)
