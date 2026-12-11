"""Rainbow Six Siege profile: V-Sync off and NVIDIA Reflex on, in GameSettings.ini.

Keys come from real ``GameSettings.ini`` files (Siege X, DirectX 12). The file
documents these two keys itself in comment lines: ``VSync => 0 disabled / 1
frame / 2 frames`` and ``NVReflex. 0 : Disable, 1 : ReflexOn, 2 -
ReflexWithBoost``. The quality options ([CUSTOM_QUALITY] Shadow, Lighting,
Geometry, VFX, Texture...) are left out on purpose: their numbers were not seen
for every menu step, and Texture moves together with TextureStreaming and the
preset name, so a single edit could be reset by the game.

The file is kept per Ubisoft profile (``Documents\\My Games\\Rainbow Six -
Siege\\<profile id>``); the profile signed in last in Ubisoft Connect is used,
and when it has no folder yet nothing is written. Anti-cheat: BattlEye; Ubisoft
has published nothing about this file either way.
"""

from __future__ import annotations

from framedoctor.domain.hardware import UNKNOWN, Hardware
from framedoctor.domain.profiles.model import (
    UBISOFT_PROFILE,
    GameProfile,
    Impact,
    ProfileFile,
    Recommendation,
    ValueRange,
)
from framedoctor.domain.profiles.tuning import Mode

FILE_ID = "gamesettings"
STEAM_APP_ID = "359550"
UBISOFT_INSTALL_ID = "635"
RELATIVE = f"My Games\\Rainbow Six - Siege\\{UBISOFT_PROFILE}\\GameSettings.ini"


def recommendations(mode: Mode = Mode.PERFORMANCE, hw: Hardware = UNKNOWN) -> tuple[Recommendation, ...]:
    rows = [
        Recommendation(
            FILE_ID, "DISPLAY_SETTINGS/VSync", "0", "V-Sync: Off", (Impact.LATENCY, Impact.PACING),
            "V-Sync يربط كل إطار بموعد تحديث الشاشة؛ الإطار الذي يفوت الموعد ينتظر التحديث التالي فيتضاعف زمنه "
            "ويزيد التأخير.",
            ValueRange(allowed=("0", "1", "2")), mapping_verified=True,
            reason_en="V-Sync ties every frame to the display's refresh; a frame that misses it waits for the next "
            "one, doubling its time and adding latency.",
        ),
        Recommendation(
            FILE_ID, "DISPLAY/NVReflex", "1", "NVIDIA Reflex Low Latency: On", (Impact.LATENCY,),
            "Reflex يقصّر طابور الإطارات بين المعالج وكرت الشاشة فيقل التأخير. On + Boost يبقي تردد كرت الشاشة "
            "عاليًا دائمًا فيرفع الطاقة والحرارة دون فائدة واضحة، فالتوصية On.",
            ValueRange(allowed=("0", "1", "2")), mapping_verified=True,
            reason_en="Reflex shortens the frame queue between CPU and GPU, so latency drops. On + Boost keeps the "
            "GPU clock high all the time, raising power and heat for no clear gain, so the recommendation is On.",
        ),
    ]
    if hw.not_nvidia:
        rows = [r for r in rows if r.key != "DISPLAY/NVReflex"]  # Reflex needs an NVIDIA GPU
    return tuple(rows)


RAINBOW_SIX = GameProfile(
    game_id="rainbowsix",
    name="Rainbow Six Siege",
    process_names=("RainbowSix.exe", "RainbowSix_BE.exe", "RainbowSix_Vulkan.exe", "sen_launcher.exe"),
    launcher_process_names=("upc.exe", "UbisoftConnect.exe", "steam.exe"),
    anti_cheat="BattlEye (Ubisoft has published nothing about GameSettings.ini either way)",
    warning_ar=(
        "Rainbow Six Siege تستخدم BattlEye، ولم تنشر Ubisoft شيئًا عن تعديل GameSettings.ini لا سماحًا ولا منعًا. "
        "نغيّر فقط V-Sync و Reflex، بقيم تكتبها القائمة نفسها، في ملف الحساب المسجّل دخوله في Ubisoft Connect، "
        "واللعبة و Ubisoft Connect و Steam مغلقة. إن لم يكن للحساب ملف بعد فشغّل اللعبة مرة. الملف في مجلد "
        "المستندات الذي تحميه ميزة Controlled Folder Access افتراضيًا، فقد يرفض Windows الكتابة إلى أن تسمح أنت "
        "لـ FrameDoctor بذلك."
    ),
    warning_en=(
        "Rainbow Six Siege uses BattlEye, and Ubisoft has published nothing about editing GameSettings.ini either "
        "way. Only V-Sync and Reflex are changed, to values the menu writes, in the file of the profile signed in "
        "to Ubisoft Connect, with the game, Ubisoft Connect and Steam closed. If that profile has no file yet, start "
        "the game once. The file is in Documents, which Controlled Folder Access protects by default, so Windows "
        "may refuse the write until you allow FrameDoctor."
    ),
    files=(
        ProfileFile(FILE_ID, "Documents\\My Games\\Rainbow Six - Siege\\<profile>\\GameSettings.ini", "ini", True,
                    base="documents", relative=RELATIVE),
    ),
    capture_names=("RainbowSix.exe", "RainbowSix_Vulkan.exe"),
    recommendations=recommendations(),
)
