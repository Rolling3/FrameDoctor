"""THE FINALS profile: settings at native resolution for high, steady frame rates, in three modes.

Keys come from a real ``GameUserSettings.ini`` (Unreal Engine 5, Embark
Studios). Settings are addressed as ``<section>/<key>``. The link between the
``sg.*`` numbers and the menu names follows the Unreal Engine convention
(0 = Low, 1 = Medium, 2 = High, 3 = Epic); Embark does not document it, so
``mapping_verified`` stays False until a write is confirmed in the game's menu.
No claim here is a measured gain: each change has to be measured before and
after on the player's machine.

Sources (checked November 2026): Unreal Engine scalability reference (0 = Low,
3 = Epic); prosettings.net THE FINALS guide (RTXGI Static for frame rate,
Reflex "On + Boost" can lower frame rates on some systems); Embark ban policy
(no statement about settings files; third-party tools that interact with the
game are forbidden). The render scale is never lowered below native: upscaling
belongs to DLSS or FSR, which the player chooses.

Performance keeps every scalability group at Low; Balanced uses Medium and
Quality High. Texture quality follows the GPU's video memory in Balanced and
Quality (Performance leaves textures as they are: they cost memory, not frame
time, while they fit).
"""

from __future__ import annotations

from framedoctor.domain.hardware import UNKNOWN, Hardware
from framedoctor.domain.profiles.model import GameProfile, Impact, ProfileFile, Recommendation, ValueRange
from framedoctor.domain.profiles.tuning import Mode, pick

_GUS = "gameusersettings"
_LAUNCH = "launch_options"
SCALABILITY = "ScalabilityGroups"
EMBARK = "/Script/EmbarkUserSettings.EmbarkGameUserSettings"
LEVELS = ValueRange(allowed=("0", "1", "2", "3"))
BOOL_TEXT = ValueRange(allowed=("True", "False"))
LEVEL_NAMES = {"0": "Low", "1": "Medium", "2": "High", "3": "Epic"}


def _sg(name: str) -> str:
    return f"{SCALABILITY}/sg.{name}"


def _embark(name: str) -> str:
    return f"{EMBARK}/{name}"


def _textures(mode: Mode, hw: Hardware) -> str:
    """Texture quality by video memory: Epic from about 10 GB, High from 6 GB, Medium from 4 GB.

    With the memory unknown, Balanced uses Medium and Quality High."""
    if hw.vram_mb is None:
        return "1" if mode is Mode.BALANCED else "2"
    best = "3" if hw.vram_at_least(10) else "2" if hw.vram_at_least(6) else "1" if hw.vram_at_least(4) else "0"
    return min(best, "2") if mode is Mode.BALANCED else best


def _level_row(name: str, value: str, label: str, impact: tuple[Impact, ...], reason_ar: str,
               reason_en: str) -> Recommendation:
    return Recommendation(_GUS, _sg(name), value, f"{label}: {LEVEL_NAMES[value]}", impact, reason_ar, LEVELS,
                          reason_en=reason_en)


def recommendations(mode: Mode = Mode.PERFORMANCE, hw: Hardware = UNKNOWN) -> tuple[Recommendation, ...]:
    level = pick(mode, "0", "1", "2")
    rtxgi = pick(mode, "Static", "Static", "Dynamic")
    rows = [
        Recommendation(
            _GUS, _sg("ResolutionQuality"), "100", "Resolution Scale: 100%", (Impact.GPU, Impact.PACING),
            "نبقي الرسم على الدقة الأصلية؛ إن احتجت أداءً أعلى فالتكبير يكون عبر DLSS لا عبر خفض الدقة.",
            ValueRange(minimum=10, maximum=200),
            reason_en="Rendering stays at native resolution; for more performance use DLSS or FSR upscaling, not a "
            "lower resolution scale.",
        ),
        Recommendation(
            _GUS, _embark("bUseDynamicResolution"), "False", "Dynamic Resolution: Off", (Impact.GPU, Impact.PACING),
            "الدقة الديناميكية تخفض دقة الرسم تحت الأصلية عند الضغط؛ نبقيها مطفأة.",
            BOOL_TEXT,
            reason_en="Dynamic resolution drops below native resolution under load; it stays off.",
        ),
        Recommendation(
            _GUS, _embark("bUseVSync"), "False", "V-Sync: Off", (Impact.LATENCY, Impact.PACING),
            "V-Sync يربط كل إطار بموعد تحديث الشاشة؛ الإطار الذي يفوت الموعد ينتظر التحديث التالي فيتضاعف زمنه.",
            BOOL_TEXT,
            reason_en="V-Sync ties every frame to the display's refresh; a frame that misses it waits for the next "
            "one, doubling its time.",
        ),
        Recommendation(
            _GUS, _embark("NvReflexMode"), "Enabled", "NVIDIA Reflex: On", (Impact.LATENCY,),
            "Reflex يقلل طابور الإطارات بين المعالج وكرت الشاشة فيقل التأخير. خيار On + Boost قد يخفض الإطارات "
            "في بعض الأجهزة حسب prosettings، فنقيس قبل اعتماده.",
            ValueRange(allowed=("Disabled", "Enabled", "EnabledPlusBoost", "Boost")),
            reason_en="Reflex shortens the frame queue between CPU and GPU, so latency drops. On + Boost can lower "
            "frame rates on some systems (prosettings), so it is measured before it is used.",
        ),
        Recommendation(
            _GUS, _embark("RTXGIQuality"), rtxgi, f"NVIDIA RTX Global Illumination: {rtxgi}", (Impact.GPU, Impact.CPU),
            "الإضاءة العامة الديناميكية تُحدَّث أثناء اللعب؛ Static أخف وهو ما ينصح به prosettings لمعدل الإطارات، "
            "ووضع الجودة يستخدم Dynamic.",
            ValueRange(allowed=("Static", "Dynamic")),
            reason_en="Dynamic global illumination updates during play; Static is lighter and is what prosettings "
            "recommends for frame rate. Quality uses Dynamic.",
        ),
        _level_row("ViewDistanceQuality", level, "View Distance", (Impact.CPU, Impact.GPU),
                   "مسافة رؤية أقل تعني أجساماً أقل يرسلها المعالج للرسم في كل إطار (draw calls).",
                   "A shorter view distance means fewer objects the CPU sends to be drawn each frame (draw calls)."),
        _level_row("ShadowQuality", level, "Shadows", (Impact.CPU, Impact.GPU),
                   "الظلال تضيف مرور رسم إضافياً لكل مصدر ضوء، على المعالج وكرت الشاشة.",
                   "Shadows add an extra drawing pass for every light, on the CPU and the GPU."),
        _level_row("EffectsQuality", level, "Effects", (Impact.CPU, Impact.GPU),
                   "الانفجارات والدخان والتدمير تكثر في القتال؛ Low يقلل عملها. تغيير هذا الخيار أثناء اللعب قد يعيد "
                   "تجميع الـ shaders حسب ملاحظات التحديث 8.9.0.",
                   "Explosions, smoke and destruction pile up in fights; Low reduces their work. Changing it during "
                   "play may recompile shaders (patch notes 8.9.0)."),
        _level_row("FoliageQuality", level, "Foliage", (Impact.CPU, Impact.GPU),
                   "النباتات الأقل كثافة تعني رسماً أقل في كل إطار.",
                   "Less dense foliage means less drawing each frame."),
        _level_row("GlobalIlluminationQuality", level, "Global Illumination Resolution", (Impact.GPU,),
                   "دقة الإضاءة العامة الأقل تخفف عمل كرت الشاشة.",
                   "A lower global illumination resolution lightens the GPU."),
        _level_row("ReflectionQuality", level, "Reflections", (Impact.GPU,),
                   "الانعكاسات عمل إضافي على كرت الشاشة في كل إطار.",
                   "Reflections are extra GPU work every frame."),
        _level_row("PostProcessQuality", level, "Post Processing", (Impact.GPU,),
                   "مؤثرات ما بعد المعالجة تُحسب على كرت الشاشة لكل إطار.",
                   "Post-processing effects are computed on the GPU every frame."),
        _level_row("ShadingQuality", level, "Shading", (Impact.GPU,),
                   "جودة التظليل تحدد دقة حسابات الإضاءة على الأسطح لكل بكسل.",
                   "Shading quality sets how detailed the per-pixel lighting of surfaces is."),
    ]
    if mode is not Mode.PERFORMANCE:
        rows.append(_level_row(
            "TextureQuality", _textures(mode, hw), "Textures", (Impact.VRAM, Impact.PACING),
            "الخامات تكلّف ذاكرة كرت الشاشة لا زمن الإطار ما دامت تتسع لها؛ إن امتلأت الذاكرة ظهر التقطيع. "
            "Epic تحتاج نحو 10 GB، و High نحو 6 GB، و Medium نحو 4 GB.",
            "Textures cost video memory, not frame time, while they fit; when memory fills up, stutter follows. "
            "Epic needs about 10 GB, High about 6 GB, Medium about 4 GB."))
    if hw.not_nvidia:
        rows = [r for r in rows if r.key != _embark("NvReflexMode")]  # Reflex needs an NVIDIA GPU
    return tuple(rows)


THE_FINALS = GameProfile(
    game_id="thefinals",
    name="THE FINALS",
    # Discovery.exe in the install folder starts the game; the two large builds under
    # Discovery\Binaries\Win64 are game executables too. Anti-cheat services seen on the PC:
    # EasyAntiCheat, EasyAntiCheat_EOS, Denuvo Anti-Cheat and Elytra (its service image is named
    # "service.exe", too generic to match by name).
    process_names=(
        "Discovery.exe", "Discovery-d.exe", "Discovery-e.exe",
        "EasyAntiCheat.exe", "EasyAntiCheat_EOS.exe", "denuvo-anti-cheat.exe",
    ),
    launcher_process_names=("steam.exe",),
    anti_cheat="Embark anti-cheat (Elytra, with Easy Anti-Cheat and Denuvo Anti-Cheat installed)",
    warning_ar=(
        "THE FINALS تستخدم حماية Embark (Elytra) وكانت تستخدم Easy Anti-Cheat و Denuvo Anti-Cheat. سياسة الحظر "
        "عند Embark تمنع البرامج الخارجية التي تتفاعل مع اللعبة، ولا تذكر ملفات الإعدادات بشيء، لا سماحاً ولا منعاً. "
        "لذلك لا نغيّر إلا قيماً تستطيع قائمة اللعبة نفسها إنتاجها، في GameUserSettings.ini فقط، واللعبة و Steam "
        "مغلقان. اللعبة تحفظ إعدادات أخرى في EmbarkOptionSaveGame.sav وقد تعيد كتابة الملف عند التشغيل، لذلك "
        "نتحقق بعد أول تشغيل بالأمر verify."
    ),
    warning_en=(
        "THE FINALS uses Embark's anti-cheat (Elytra) and has used Easy Anti-Cheat and Denuvo Anti-Cheat. Embark's "
        "ban policy forbids third-party programs that interact with the game and says nothing about settings "
        "files either way. So only values the game's own menu can produce are changed, in GameUserSettings.ini "
        "only, with the game and Steam closed. The game keeps other options in EmbarkOptionSaveGame.sav and may "
        "rewrite the file at start, so check the result after the first start with Verify."
    ),
    files=(
        ProfileFile(_GUS, "%LOCALAPPDATA%\\Discovery\\Saved\\Config\\WindowsClient\\GameUserSettings.ini", "ini", True,
                    base="local_app_data", relative="Discovery\\Saved\\Config\\WindowsClient\\GameUserSettings.ini"),
        ProfileFile(_LAUNCH, "Steam launch options (localconfig.vdf, app 2073850)", "launch_options", False),
    ),
    capture_names=("Discovery-e.exe", "Discovery-d.exe", "Discovery.exe"),
    recommendations=recommendations(),
)
