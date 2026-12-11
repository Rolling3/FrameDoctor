"""ROB RUN profile: rendering options at native resolution, in three modes.

ROB RUN (Kefir, Unity 6, Direct3D 11) keeps its options in one compact JSON
object per Steam account: ``%USERPROFILE%\\AppData\\LocalLow\\Kefir\\ROB RUN\\
settings\\settings_steam_4262460_<SteamID64>.dat``. Steam Cloud syncs that
folder. Key names, the values the menu writes and the menu labels come from
the game's own data (the setting names, the quality presets Minimum, Low,
Middle, High and Ultra, and the English localization table, November 2026).
Numbers are written as the game writes them: a float with nine significant
digits, so 0.8 is ``0.800000012``.

The game leaves out every option that is off or zero: after an apply that
turned LOD crossfade off, the game's next save no longer held the key, and no
option in a real file is ``false`` or ``0``. A missing key therefore means
off or zero (``Recommendation.absent``). A capture with PresentMon of a file
without ``vsync_setting`` and ``frame_rate_setting`` showed SyncInterval 0 on
every frame and frame times below 3 ms: V-Sync off (Unity's vSyncCount 0) and
no frame limit (index 0 of the frame-rate list, "Unlimited"). The frame-rate
list is Unlimited, 30, 60, 120, 144, 240; the presets write index 2 (60).

Performance mode keeps the lightest values the menu offers; Balanced follows
the game's Middle preset (SMAA instead of MSAA); Quality follows High. All
modes keep native resolution, V-Sync off and fullscreen. No claim here is a
measured gain: each change has to be measured before and after.
"""

from __future__ import annotations

from framedoctor.domain.hardware import UNKNOWN, Hardware
from framedoctor.domain.profiles.model import STEAM_ID64, GameProfile, Impact, ProfileFile, Recommendation, ValueRange
from framedoctor.domain.profiles.tuning import Mode, pick

_SETTINGS = "settings"
BOOL = ValueRange(allowed=("true", "false"))
QUALITY = ValueRange(allowed=("disabled", "low", "medium", "high", "maximum"))
FRAME_RATES = ((30, "1"), (60, "2"), (120, "3"), (144, "4"), (240, "5"))  # menu fps -> index in the file
SHADOW_LABEL = {"disabled": "Disabled", "medium": "Medium Quality", "high": "High Quality"}
GRASS_LABEL = {"low": "Minimum Quality", "high": "High Quality", "maximum": "Maximum Quality"}
WATER_LABEL = {"minimum": "Minimum Quality", "high": "High Quality", "maximum": "Maximum Quality"}
TEXTURE_LABEL = {"0": "High", "1": "Medium", "2": "Low"}
AA_LABEL = {"disabled": "Disabled", "smaa": "SMAA", "smaax4": "SMAA + x4"}
# float32 values as the game writes them (nine significant digits).
LOD_BIAS = {"0.8": "0.800000012", "0.9": "0.899999976", "1.0": "1"}


def _texture_limit(mode: Mode, hw: Hardware) -> str:
    """Mipmap limit (0 full, 1 half, 2 quarter resolution) by mode and video memory."""
    if mode is Mode.PERFORMANCE:
        return "2"
    if mode is Mode.BALANCED:
        return "2" if hw.vram_at_least(4) is False else "1"
    if hw.vram_at_least(8) is not False:
        return "0"
    return "1" if hw.vram_at_least(4) else "2"


def _frame_rate(mode: Mode, hw: Hardware) -> tuple[str, str]:
    """(file value, menu label). Quality caps at the first menu rate at or above the display."""
    if mode is Mode.QUALITY and hw.refresh_hz:
        for fps, index in FRAME_RATES:
            if fps >= hw.refresh_hz:
                return index, f"Frame Rate: {fps}"
    return "0", "Frame Rate: Unlimited"


def recommendations(mode: Mode = Mode.PERFORMANCE, hw: Hardware = UNKNOWN) -> tuple[Recommendation, ...]:
    shadow = pick(mode, "disabled", "medium", "high")
    lod = pick(mode, "0.8", "0.9", "1.0")
    aa = pick(mode, "disabled", "smaa", "smaax4")
    on = mode is not Mode.PERFORMANCE
    grass = pick(mode, "low", "high", "maximum")
    water = pick(mode, "minimum", "high", "maximum")
    texture = _texture_limit(mode, hw)
    budget = "512" if hw.vram_at_least(3) is False else "1280"
    frame_value, frame_label = _frame_rate(mode, hw)
    hbao = "true" if mode is Mode.QUALITY else "false"
    reflections = "true" if on else "false"
    return (
        Recommendation(
            _SETTINGS, "render_scale_setting", "1", "Render Resolution: 1.0", (Impact.GPU, Impact.PACING),
            "نبقي الرسم على الدقة الأصلية؛ أي قيمة أقل من 1.0 تعني رسماً تحت دقة الشاشة.",
            ValueRange(minimum=0.4, maximum=2.0),
            reason_en="Rendering stays at native resolution; any value below 1.0 draws below the display's resolution.",
        ),
        Recommendation(
            _SETTINGS, "cast_shadow_setting", shadow, f"Shadows: {SHADOW_LABEL[shadow]}", (Impact.CPU, Impact.GPU),
            "الظلال مرور رسم إضافي لكل جسم يلقي ظلاً، على المعالج (draw calls) وكرت الشاشة، وفي مدينة مزدحمة "
            "هي من أثقل الخيارات. وضع الأداء يطفئها كإعداد Minimum، والمتوازن Medium، والجودة High.",
            QUALITY,
            reason_en="Shadows are an extra drawing pass for every object that casts one, on the CPU (draw calls) "
            "and the GPU; in a crowded city they are among the heaviest options. Performance turns them off as the "
            "Minimum preset does, Balanced uses Medium, Quality uses High.",
        ),
        Recommendation(
            _SETTINGS, "lod_cross_fade_setting", "true" if on else "false",
            f"LOD Crossfade: {'On' if on else 'Off'}", (Impact.GPU, Impact.CPU),
            "أثناء الانتقال بين مستويات التفاصيل يُرسم الجسم بمستويين معاً؛ إطفاؤه يوفر هذا الرسم المضاعف، "
            "والثمن أن يظهر تبدّل التفاصيل فجأة. اللعبة لا تكتب المفتاح حين يكون مطفأً.",
            BOOL, absent="false",
            reason_en="While switching detail levels an object is drawn at both levels at once; turning it off saves "
            "that double drawing, at the cost of visible pop-in. The game leaves the key out while it is off.",
        ),
        Recommendation(
            _SETTINGS, "lod_bias_setting", LOD_BIAS[lod], f"Level of Detail: {lod}", (Impact.GPU, Impact.CPU),
            "قيمة أقل تجعل الأجسام البعيدة تنتقل أبكر إلى نماذج أبسط، فيقل عدد المضلعات في كل إطار. 0.8 قيمة "
            "إعداد Low و 0.9 قيمة Middle و 1.0 قيمة High؛ في وضع الأداء تبقى القيمة الأقل من 0.8 كما هي.",
            ValueRange(minimum=0.4, maximum=2.0),
            lighter=ValueRange(minimum=0.4, maximum=0.800000012) if mode is Mode.PERFORMANCE else None,
            reason_en="A lower value switches distant objects to simpler models sooner, so fewer polygons are drawn "
            "each frame. 0.8 is the Low preset, 0.9 Middle and 1.0 High; in Performance a value below 0.8 is kept.",
        ),
        Recommendation(
            _SETTINGS, "anti_aliasing_mode_id_setting", aa, f"Anti-aliasing: {AA_LABEL[aa]}", (Impact.GPU,),
            "تنعيم الحواف عمل إضافي على كرت الشاشة في كل إطار. SMAA أخف أنواعه، و x4 (تعدد العينات) أثقلها؛ "
            "وضع الأداء يطفئه، والمتوازن SMAA، والجودة SMAA مع x4 كإعداد High.",
            ValueRange(allowed=("disabled", "smaa", "x4", "smaax4")),
            reason_en="Anti-aliasing is extra GPU work every frame. SMAA is the lightest kind and x4 (multisampling) "
            "the heaviest; Performance turns it off, Balanced uses SMAA, Quality uses SMAA with x4 as the High preset.",
        ),
        Recommendation(
            _SETTINGS, "renderers_culling_preset_id_setting", pick(mode, "low", "high", "maximum"),
            f"Object Visibility Distance: {pick(mode, 'Low', 'High', 'Maximum')}", (Impact.CPU, Impact.GPU),
            "مسافة رؤية أقصر تعني أجساماً أقل يرسلها المعالج للرسم في كل إطار.",
            ValueRange(allowed=("low", "medium", "high", "maximum", "render_all")),
            reason_en="A shorter visibility distance means fewer objects the CPU sends to be drawn each frame.",
        ),
        Recommendation(
            _SETTINGS, "settings_grass", grass, f"Grass: {GRASS_LABEL[grass]}", (Impact.GPU, Impact.CPU),
            "العشب الأكثف رسم أكثر في كل إطار. في وضع الأداء أقل جودة تبقيه ظاهراً بأقل كلفة، وإن كان مطفأً "
            "يبقى مطفأً.",
            QUALITY,
            lighter=ValueRange(allowed=("disabled",)) if mode is Mode.PERFORMANCE else None,
            reason_en="Denser grass means more drawing each frame. In Performance the minimum quality keeps it "
            "visible at the lowest cost, and grass that is off stays off.",
        ),
        Recommendation(
            _SETTINGS, "grass_vibile_distance_factor_setting", pick(mode, "low", "medium", "high"),
            f"Grass Draw Distance: {pick(mode, 'Low', 'Medium', 'High')}", (Impact.GPU,),
            "عشب أقل على المسافات البعيدة يعني رسماً أقل.",
            ValueRange(allowed=("low", "medium", "high")),
            reason_en="Less grass in the distance means less drawing.",
        ),
        Recommendation(
            _SETTINGS, "settings_water", water, f"Water: {WATER_LABEL[water]}", (Impact.GPU,),
            "انعكاسات الماء وموجه عمل إضافي على كرت الشاشة.",
            ValueRange(allowed=("minimum", "low", "medium", "high", "maximum")),
            reason_en="Water reflections and waves are extra GPU work.",
        ),
        Recommendation(
            _SETTINGS, "global_texture_mipmap_limit", texture, f"Texture Quality: {TEXTURE_LABEL[texture]}",
            (Impact.VRAM, Impact.PACING),
            "خامات أخف تبقي ذاكرة كرت الشاشة بعيدة عن الامتلاء، فيقل التقطيع عند تحميل الخامات أثناء الحركة. "
            "الدقة العالية تحتاج نحو 8 GB من ذاكرة كرت الشاشة، والمتوسطة نحو 4 GB.",
            ValueRange(allowed=("0", "1", "2")),
            reason_en="Lighter textures keep video memory from filling up, so there is less stutter while textures "
            "load on the move. High needs about 8 GB of video memory, Medium about 4 GB.",
        ),
        Recommendation(
            _SETTINGS, "streaming_mipmaps_memory_budget", budget, f"Texture streaming budget: {budget} MB",
            (Impact.VRAM, Impact.PACING),
            "ميزانية أصغر تجعل اللعبة تحذف الخامات وتعيد تحميلها باستمرار؛ 1280 هي قيمة كل الإعدادات من Low "
            "إلى Ultra، و 512 قيمة Minimum لكروت ذاكرتها أقل من 3 GB.",
            ValueRange(allowed=("128", "256", "512", "1280")),
            reason_en="A smaller budget makes the game drop and reload textures all the time; 1280 is the value of "
            "every preset from Low to Ultra, and 512 (the Minimum preset) is for cards with less than 3 GB.",
        ),
        Recommendation(
            _SETTINGS, "anisotropic_filtering", "2", "Anisotropic filtering: 2", (Impact.GPU,),
            "كلفته على كروت اليوم ضئيلة، والقيمة 0 تجعل الأرض ضبابية؛ 2 هي قيمة إعدادات Low إلى Ultra.",
            ValueRange(allowed=("0", "1", "2")),
            reason_en="It costs little on today's cards, and 0 makes the ground blurry; 2 is the value of the Low "
            "to Ultra presets.",
        ),
        Recommendation(
            _SETTINGS, "fullscreen_setting", "true", "Fullscreen: On", (Impact.LATENCY, Impact.PACING),
            "ملء الشاشة يتيح عرض الإطار مباشرة دون المرور بمركّب سطح المكتب، فيقل التأخير وعدم الانتظام.",
            BOOL,
            reason_en="Fullscreen lets a frame go to the display without passing through the desktop compositor, "
            "so latency and uneven pacing drop.",
        ),
        Recommendation(
            _SETTINGS, "vsync_setting", "0", "VSync: Off", (Impact.LATENCY, Impact.PACING),
            "V-Sync يربط كل إطار بموعد تحديث الشاشة، والإطار الذي يفوت الموعد ينتظر التحديث التالي فيتضاعف زمنه. "
            "إعدادات اللعبة الجاهزة كلها تشغّله (Every Frame). اللعبة لا تكتب المفتاح حين يكون مطفأً.",
            ValueRange(allowed=("0", "1", "2")), absent="0",
            reason_en="V-Sync ties every frame to the display's refresh, and a frame that misses it waits for the "
            "next one, doubling its time. Every preset of the game turns it on (Every Frame). The game leaves the "
            "key out while it is off.",
        ),
        Recommendation(
            _SETTINGS, "frame_rate_setting", frame_value, frame_label, (Impact.LATENCY, Impact.PACING),
            "الإعدادات الجاهزة تحدد سقفاً عند 60 إطاراً. وضعا الأداء والمتوازن يرفعان السقف (Unlimited)، ووضع "
            "الجودة يضعه عند أول خيار يساوي تردد شاشتك أو يزيد عليه، فيقل الحِمل والحرارة دون أن ينزل تحت الشاشة.",
            ValueRange(allowed=("0", "1", "2", "3", "4", "5")), absent="0",
            reason_en="The presets cap the frame rate at 60. Performance and Balanced remove the cap (Unlimited); "
            "Quality sets it to the first menu rate at or above your display's refresh rate, which lowers load and "
            "heat without going below the display.",
        ),
        Recommendation(
            _SETTINGS, "hbao_setting", hbao, f"HBAO: {'On' if hbao == 'true' else 'Off'}", (Impact.GPU,),
            "الظل المحيطي HBAO يحسب لكل بكسل في كل إطار؛ إعدادا Low و Middle يطفئانه و High يشغّله.",
            BOOL, absent="false",
            reason_en="HBAO ambient occlusion is computed for every pixel each frame; the Low and Middle presets turn "
            "it off and High turns it on.",
        ),
        Recommendation(
            _SETTINGS, "screen_space_reflections_setting", reflections,
            f"Environment Reflections: {'On' if reflections == 'true' else 'Off'}", (Impact.GPU,),
            "الانعكاسات تُحسب من صورة الشاشة في كل إطار؛ إطفاؤها يخفف كرت الشاشة، وإعدادات Low وما فوقها تشغّلها.",
            BOOL, absent="false",
            reason_en="Reflections are computed from the screen image every frame; turning them off lightens the GPU, "
            "and the Low preset and above turn them on.",
        ),
    )


ROB_RUN = GameProfile(
    game_id="robrun",
    name="ROB RUN",
    # "ROB RUN.exe" draws the frames; start_protected_game.exe is the Easy Anti-Cheat starter Steam
    # runs first. The crash handlers have names every Unity game shares, so they are not listed.
    process_names=("ROB RUN.exe", "start_protected_game.exe", "EasyAntiCheat_EOS.exe", "EasyAntiCheat.exe"),
    launcher_process_names=("steam.exe",),
    anti_cheat="Easy Anti-Cheat (Epic Online Services)",
    warning_ar=(
        "ROB RUN تستخدم Easy Anti-Cheat. لا يوجد من Kefir نص يسمح بتعديل ملف الإعدادات أو يمنعه، لذلك لا نغيّر "
        "إلا قيماً تكتبها قائمة اللعبة نفسها، في ملف الإعدادات فقط، واللعبة و Steam مغلقان. الملف تزامنه Steam "
        "Cloud: عند تشغيل اللعبة بعد التطبيق يرفع Steam النسخة المحلية، وإن ظهرت نافذة تعارض فاختر الملفات "
        "المحلية (Local). نتحقق بعد أول تشغيل بزر «تحقق»."
    ),
    warning_en=(
        "ROB RUN uses Easy Anti-Cheat. Kefir has published nothing that allows or forbids editing the settings "
        "file, so only values the game's own menu writes are changed, in the settings file only, with the game "
        "and Steam closed. Steam Cloud syncs the file: the next game start uploads the local copy, and if Steam "
        "reports a conflict, keep the local files. Check the result after the first start with Verify."
    ),
    files=(
        ProfileFile(
            _SETTINGS,
            "%USERPROFILE%\\AppData\\LocalLow\\Kefir\\ROB RUN\\settings\\settings_steam_4262460_<steamid>.dat",
            "json", True,
            base="local_app_data_low",
            relative=f"Kefir\\ROB RUN\\settings\\settings_steam_4262460_{STEAM_ID64}.dat",
        ),
    ),
    capture_names=("ROB RUN.exe",),
    recommendations=recommendations(),
)
