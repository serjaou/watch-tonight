"""The closed v1 vocabulary shared by movie profiles and query intents (ADR 0005).

Values come from spike 16 §5 Q3 (`spikes/16-recommendation/schemas_v1.py`). Anchored
definitions (feat-019) live here as a single source of truth so `PROFILE_INSTRUCTIONS` and
`UNDERSTAND_INSTRUCTIONS` share the exact same meanings. `Literal` types are like C# enums
that serialize as strings, and pyright checks every use.
"""

from collections.abc import Mapping
from typing import Any, Final, Literal, get_args

Tone = Literal[
    "light", "funny", "heartwarming", "romantic", "uplifting", "cozy", "whimsical",
    "thoughtful", "melancholic", "dark", "gritty", "tense", "scary", "exciting", "epic",
    "weird", "satirical",
]  # fmt: skip
Pacing = Literal["slow", "medium", "fast"]
ViewingEffort = Literal["comfort_background", "easy", "engaging", "demanding"]
EndingFeel = Literal[
    "uplifting", "warm_resolved", "bittersweet", "tense_cathartic", "bleak_or_ambiguous"
]
HumorStyle = Literal[
    "none", "witty_dry", "warm_gentle", "absurd_satirical", "broad_slapstick", "dark_humor"
]
ContentWarning = Literal[
    "violence", "gore", "sexual_content", "nudity", "strong_language", "drug_use",
    "self_harm", "animal_harm", "child_harm", "sexual_violence", "horror_scares",
    "flashing_lights",
]  # fmt: skip
Intensity = Literal[1, 2, 3, 4, 5]
Audience = Literal["kids", "teens"]
Specificity = Literal["broad", "medium", "specific"]
EraMode = Literal["modern_default", "classic_or_any_era"]
AcclaimPreference = Literal["crowd_pleaser", "critically_acclaimed", "hidden_gem", "any"]
# Standard TMDB movie genre names (spike feat-026 Q7, feat-031).
TmdbGenre = Literal[
    "Action", "Adventure", "Animation", "Comedy", "Crime", "Documentary", "Drama", "Family",
    "Fantasy", "History", "Horror", "Music", "Mystery", "Romance", "Science Fiction",
    "TV Movie", "Thriller", "War", "Western",
]  # fmt: skip
# Closed list of exact content flags mirrored from TMDB keywords (spike feat-026 Q7, feat-031).
ContentFlag = Literal[
    "based_on_true_story", "christmas", "time_travel", "heist", "courtroom", "sports"
]

CONTENT_WARNINGS: Final[tuple[ContentWarning, ...]] = get_args(ContentWarning)
TMDB_GENRES: Final[tuple[TmdbGenre, ...]] = get_args(TmdbGenre)
CONTENT_FLAGS: Final[tuple[ContentFlag, ...]] = get_args(ContentFlag)

# Anchored definitions shared by profile enrichment (feat-019) and step-2 understanding.
# Kept concise so both prompts render from one source of truth without bloating tokens.
# In C# terms, this acts like a static metadata table attached to the domain enums.
VIEWING_EFFORT_DEFINITIONS: Final[dict[ViewingEffort, str]] = {
    "comfort_background": "Low-stakes, soothing, or familiar — easy to half-watch or unwind to.",
    "easy": "Breezy, accessible, and straightforward with minimal mental strain.",
    "engaging": "Actively holds attention via twists, strong drama, action, or layered characters.",
    "demanding": "Slow-burn, complex, dense, formally challenging, or emotionally harrowing.",
}

INTENSITY_DEFINITIONS: Final[dict[Intensity, str]] = {
    1: "Very gentle, calm, and soothing; minimal tension and no harsh peril.",
    2: "Mild stakes or light emotional beats; low-stress and accessible.",
    3: "Moderate tension, conflict, or emotional weight; engaging without feeling relentless.",
    4: "High tension, heavy drama, sustained suspense, strong action violence, or real scares.",
    5: "Relentless dread, extreme violence or gore, harrowing trauma, or overwhelming intensity.",
}

PACING_DEFINITIONS: Final[dict[Pacing, str]] = {
    "slow": "Deliberate, meditative, or atmospheric; builds mood unhurriedly.",
    "medium": "Steady, balanced momentum alternating quiet beats and plot movement.",
    "fast": "Brisk, propulsive, and kinetic; rapid energy or relentless momentum.",
}

TONE_DEFINITIONS: Final[dict[Tone, str]] = {
    "light": "Breezy, airy, and low-weight; avoids heavy gloom.",
    "funny": "Actively comedic and laugh-oriented.",
    "heartwarming": "Tender and affectionate; celebrates kindness, love, or connection.",
    "romantic": "Centered on love, longing, chemistry, or courtship.",
    "uplifting": "Inspiring, hopeful, or triumphant.",
    "cozy": "Warm, low-stakes, comforting atmosphere that feels safe and inviting.",
    "whimsical": "Playful, fanciful, storybook, or imaginatively offbeat.",
    "thoughtful": "Reflective, idea-driven, or philosophically resonant.",
    "melancholic": "Wistful, bittersweet, or quietly sad.",
    "dark": "Bleak, sinister, morbid, or steeped in moral gloom.",
    "gritty": "Raw, unvarnished, harsh, or street-level realism.",
    "tense": "Suspenseful, anxious, or tightly wound.",
    "scary": "Designed to frighten, unsettle, or evoke horror dread.",
    "exciting": "Thrilling, adventurous, or adrenaline-fueled.",
    "epic": "Grand in scale, sweep, world-building, or mythic stakes.",
    "weird": "Surreal, uncanny, eccentric, or deliberately strange.",
    "satirical": "Sharp social, political, or cultural critique via irony or mockery.",
}

ENDING_FEEL_DEFINITIONS: Final[dict[EndingFeel, str]] = {
    "uplifting": "Triumphant, joyous, or strongly hopeful final note.",
    "warm_resolved": "Comforting, tidy, or affectionately settled closure.",
    "bittersweet": "Mixed joy and ache — poignant acceptance or hard-won peace.",
    "tense_cathartic": "High-stakes climax releasing into relief, justice, or survival.",
    "bleak_or_ambiguous": "Downbeat, haunting, tragic, unsettling, or open-ended closure.",
}

HUMOR_STYLE_DEFINITIONS: Final[dict[HumorStyle, str]] = {
    "none": "Humor is absent or incidental.",
    "witty_dry": "Clever dialogue, deadpan delivery, irony, or understated banter.",
    "warm_gentle": "Affectionate, good-natured charm and character warmth.",
    "absurd_satirical": "Surreal, deadpan-absurd, or pointed social/ironic comedy.",
    "broad_slapstick": "Physical comedy, big gags, farce, or loud crowd-pleasing jokes.",
    "dark_humor": "Gallows, cynical, or macabre comedy around grim situations.",
}

CONTENT_WARNING_DEFINITIONS: Final[dict[ContentWarning, str]] = {
    "violence": (
        "Physical combat, gunplay, assault, war, or dangerous threats (not cartoon slapstick)."
    ),
    "gore": "Graphic blood, mutilation, dismemberment, or gruesome injuries.",
    "sexual_content": "Explicit or central sexual situations or erotic themes.",
    "nudity": "Explicit or prominent nudity.",
    "strong_language": "Frequent or harsh profanity (not mild PG banter).",
    "drug_use": "Prominent substance abuse, addiction, or heavy drug depictions.",
    "self_harm": "Suicide, suicidal ideation, or deliberate self-injury.",
    "animal_harm": "Death, injury, or cruelty to animals.",
    "child_harm": "Death, abuse, severe endangerment, or deep trauma to children.",
    "sexual_violence": "Sexual assault, rape, or non-consensual sexual abuse.",
    "horror_scares": "Jump scares, supernatural terror, monsters, or sustained horror dread.",
    "flashing_lights": "Prolonged strobing or intense flashing visuals (only when known).",
}


def format_anchored_definitions(definitions: Mapping[Any, str]) -> str:
    """Format an anchored definition map as bullet lines for LLM system instructions."""
    return "\n".join(f"  * {key}: {desc}" for key, desc in definitions.items())


def format_inline_definitions(definitions: Mapping[Any, str]) -> str:
    """Format an anchored definition map compactly on one line for tight prompt sections."""
    return "; ".join(f"{key} ({desc.rstrip('.')})" for key, desc in definitions.items())
