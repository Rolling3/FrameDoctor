"""VALORANT profile: shadows, distortion, vignette and V-Sync, in the signed-in account's files.

The Video > Graphics Quality menu writes ``RiotUserSettings.ini`` in the
account's folder (``%LOCALAPPDATA%\\VALORANT\\Saved\\Config\\<account>-<region>\\
Windows``), with typed keys such as ``EAresBoolSettingName::ShadowsEnabled``;
V-Sync is ``bUseVSync`` in the account's ``WindowsClient\\GameUserSettings.ini``.
The account is the one named by ``LastKnownUser`` in ``RiotLocalMachine.ini``.

Only the on/off options are used: their file values were seen on a real
install and their names say what they do (``DisableDistortion`` is inverted).
Material, texture, detail and UI quality, anisotropic filtering, bloom and
Reflex are left out because only one of their numbers was seen. The
``[ScalabilityGroups]`` values are not what the menu writes and are never
touched. Riot keeps settings per account on its servers too, so a value may come
back at the next sign-in; Verify shows it. Anti-cheat: Riot Vanguard; Riot has
published nothing about these files either way.
"""

from __future__ import annotations

from framedoctor.domain.hardware import UNKNOWN, Hardware
from framedoctor.domain.profiles.model import (
    RIOT_ACCOUNT,
    GameProfile,
    Impact,
    ProfileFile,
    Recommendation,
    ValueRange,
)
from framedoctor.domain.profiles.tuning import Mode, pick

USER_FILE = "riotusersettings"
GUS_FILE = "gameusersettings"
RIOT_PRODUCT = "valorant.live"
CONFIG = "VALORANT\\Saved\\Config"
BOOL_TEXT = ValueRange(allowed=("True", "False"))


def _setting(name: str) -> str:
    return f"Settings/EAresBoolSettingName::{name}"


def recommendations(mode: Mode = Mode.PERFORMANCE, hw: Hardware = UNKNOWN) -> tuple[Recommendation, ...]:
    return (
        Recommendation(
            USER_FILE, _setting("ShadowsEnabled"), pick(mode, "False", "False", "True"),
            f"Cast Shadows: {pick(mode, 'Off', 'Off', 'On')}", (Impact.CPU, Impact.GPU),
            "الظلال تضيف مرور رسم لكل مصدر ضوء على المعالج وكرت الشاشة؛ وضع الجودة وحده يشغّلها.",
            BOOL_TEXT,
            reason_en="Shadows add a drawing pass for every light, on the CPU and the GPU; only Quality turns them on.",
        ),
        Recommendation(
            USER_FILE, _setting("DisableDistortion"), pick(mode, "True", "True", "False"),
            f"Distortion: {pick(mode, 'Off', 'Off', 'On')}", (Impact.GPU,),
            "التشويه (تموّج الهواء حول القدرات والانفجارات) عمل إضافي على كرت الشاشة ويحجب الرؤية قليلًا. "
            "المفتاح معكوس: True يعني مطفأ.",
            BOOL_TEXT,
            reason_en="Distortion (the heat haze around abilities and blasts) is extra GPU work and blurs the view a "
            "little. The key is inverted: True means off.",
        ),
        Recommendation(
            USER_FILE, _setting("VignetteEnabled"), "False", "Vignette: Off", (Impact.GPU,),
            "التعتيم عند أطراف الصورة لا يضيف شيئًا للعب؛ يبقى مطفأ في كل الأوضاع.",
            BOOL_TEXT,
            reason_en="Darkened screen edges add nothing to play; it stays off in every mode.",
        ),
        Recommendation(
            GUS_FILE, "/Script/ShooterGame.ShooterGameUserSettings/bUseVSync", "False", "Vertical Sync: Off",
            (Impact.LATENCY, Impact.PACING),
            "V-Sync يربط كل إطار بموعد تحديث الشاشة؛ الإطار الذي يفوت الموعد ينتظر التحديث التالي فيتضاعف زمنه.",
            BOOL_TEXT,
            reason_en="V-Sync ties every frame to the display's refresh; a frame that misses it waits for the next "
            "one, doubling its time.",
        ),
    )


VALORANT = GameProfile(
    game_id="valorant",
    name="VALORANT",
    process_names=("VALORANT-Win64-Shipping.exe", "VALORANT.exe"),
    launcher_process_names=("RiotClientServices.exe", "RiotClientUx.exe", "Riot Client.exe"),
    anti_cheat="Riot Vanguard (Riot has published nothing about these settings files either way)",
    warning_ar=(
        "VALORANT تستخدم Riot Vanguard، ولم تنشر Riot شيئًا عن تعديل ملفات الإعدادات لا سماحًا ولا منعًا. نغيّر "
        "فقط الظلال والتشويه والتعتيم و V-Sync، بقيم تكتبها القائمة نفسها، في ملفات الحساب المسجّل دخوله، واللعبة "
        "و Riot Client مغلقان. Riot تحفظ الإعدادات على خوادمها أيضًا، فقد ترجع القيمة عند الدخول التالي؛ تحقق بعد "
        "أول تشغيل."
    ),
    warning_en=(
        "VALORANT uses Riot Vanguard, and Riot has published nothing about editing its settings files either way. "
        "Only shadows, distortion, vignette and V-Sync are changed, to values the menu writes, in the files of the "
        "signed-in account, with the game and the Riot Client closed. Riot also keeps settings on its servers, so a "
        "value may come back at the next sign-in; use Verify after the first start."
    ),
    files=(
        ProfileFile(USER_FILE, "%LOCALAPPDATA%\\VALORANT\\Saved\\Config\\<account>\\Windows\\RiotUserSettings.ini",
                    "ini", True, base="local_app_data",
                    relative=f"{CONFIG}\\{RIOT_ACCOUNT}\\Windows\\RiotUserSettings.ini"),
        ProfileFile(GUS_FILE,
                    "%LOCALAPPDATA%\\VALORANT\\Saved\\Config\\<account>\\WindowsClient\\GameUserSettings.ini",
                    "ini", True, base="local_app_data",
                    relative=f"{CONFIG}\\{RIOT_ACCOUNT}\\WindowsClient\\GameUserSettings.ini"),
    ),
    capture_names=("VALORANT-Win64-Shipping.exe",),
    recommendations=recommendations(),
)
