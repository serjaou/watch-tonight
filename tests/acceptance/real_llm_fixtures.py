"""Fictional 26-film catalogue for feat-029's live LLM acceptance tests and Q7 measurements.

Every film is invented for tests (never copied from TMDB), covering diverse moods, runtimes,
certifications (US/ES/none), content warnings, languages, eras, collections, and providers so
real `gpt-6-luna` + `FastEmbedEmbedder` searches receive realistic ~25-candidate prompts and
can satisfy strict constraints, kids audience, non-English queries, and exclusions.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Final

from watch_tonight.domain.movie import Credits, Movie, Profile

FICTIONAL_AVAILABLE_AT: Final[datetime] = datetime(2026, 12, 14, 3, 0, tzinfo=UTC)


def _profile(**fields: Any) -> Profile:
    defaults: dict[str, Any] = {
        "tone": ["light"],
        "pacing": "medium",
        "intensity": 2,
        "viewing_effort": "easy",
        "ending_feel": "warm_resolved",
        "humor_style": "warm_gentle",
        "content_warnings": [],
        "themes": ["friendship"],
        "summary": "A gentle character piece.",
    }
    return Profile.model_validate({**defaults, **fields})


def _film(
    movie_id: int,
    title: str,
    *,
    year: int,
    runtime: int,
    genres: list[str],
    overview: str,
    profile: Profile,
    original_language: str = "en",
    collection_id: int | None = None,
    certification_us: str | None = "PG-13",
    certification_es: str | None = "12",
    streamable: list[str] | None = None,
    keywords: list[str] | None = None,
) -> Movie:
    return Movie(
        id=movie_id,
        title=title,
        year=year,
        runtime=runtime,
        original_language=original_language,
        collection_id=collection_id,
        certification_us=certification_us,
        certification_es=certification_es,
        poster_path=f"/fictional-{movie_id}.jpg",
        streamable=streamable or ["ES:8", "ES:337", "US:8", "US:337", "BO:8"],
        availability_updated_at=FICTIONAL_AVAILABLE_AT,
        profile=profile,
        genres=genres,
        keywords=keywords or [],
        overview=overview,
        credits=Credits(directors=["A. Director"], cast=["Lead One", "Lead Two"]),
    )


def fictional_catalogue() -> list[Movie]:
    """26 varied fictional films across moods, runtimes, eras, warnings, and ratings."""
    return [
        # --- Cozy / light / romantic / family (G / PG / low intensity) ---
        _film(
            9601,
            "Rainy Day Bookshop",
            year=2023,
            runtime=92,
            genres=["Romance", "Comedy"],
            overview="Two rival bakers open neighbouring stalls in a coastal town and end up "
            "sharing recipes during a stormy winter festival.",
            certification_us="PG",
            certification_es="A",
            keywords=["coastal town", "baking", "banter"],
            profile=_profile(
                tone=["cozy", "romantic", "funny"],
                pacing="medium",
                intensity=1,
                viewing_effort="easy",
                ending_feel="warm_resolved",
                humor_style="warm_gentle",
                themes=["love", "food", "community"],
                summary="A warm, breezy romantic comedy full of gentle banter and cozy seaside "
                "charm that unwinds easily.",
            ),
        ),
        _film(
            9602,
            "Pip and the Moonlit Meadow",
            year=2024,
            runtime=84,
            genres=["Animation", "Family", "Adventure"],
            overview="A curious hedgehog and his woodland friends cross a glowing valley to "
            "return a fallen star before dawn.",
            certification_us="G",
            certification_es="Ai",
            keywords=["animals", "magic", "friendship"],
            profile=_profile(
                tone=["cozy", "whimsical", "heartwarming"],
                pacing="medium",
                intensity=1,
                viewing_effort="comfort_background",
                ending_feel="uplifting",
                humor_style="warm_gentle",
                themes=["friendship", "animals", "kindness"],
                summary="A gentle animated woodland adventure filled with soft wonder, playful "
                "humor, and an uplifting finale for all ages.",
            ),
        ),
        _film(
            9603,
            "The Paper Boat Club",
            year=2021,
            runtime=88,
            genres=["Family", "Comedy"],
            overview="Four ten-year-olds build a cardboard sailboat to win their lakeside town's "
            "summer regatta while learning to work together.",
            certification_us="G",
            certification_es="A",
            keywords=["summer", "kids", "boat"],
            profile=_profile(
                tone=["light", "funny", "uplifting"],
                pacing="medium",
                intensity=1,
                viewing_effort="easy",
                ending_feel="uplifting",
                humor_style="broad_slapstick",
                themes=["childhood", "teamwork", "summer"],
                summary="A sunny, cheerful family comedy about resourceful kids and lighthearted "
                "lakeside mishaps.",
            ),
        ),
        _film(
            9604,
            "Lanterns Over Maple Street",
            year=2022,
            runtime=95,
            genres=["Animation", "Family"],
            overview="A shy young apprentice helps an eccentric clockmaker repair a town's "
            "musical tower before the autumn harvest parade.",
            certification_us="PG",
            certification_es="7",
            keywords=["clockwork", "autumn", "music"],
            profile=_profile(
                tone=["whimsical", "cozy", "heartwarming"],
                pacing="medium",
                intensity=1,
                viewing_effort="easy",
                ending_feel="warm_resolved",
                humor_style="warm_gentle",
                themes=["mentorship", "music", "courage"],
                summary="A charming, whimsical animated tale with cosy autumn textures, soft "
                "melodies, and a reassuring emotional arc.",
            ),
        ),
        _film(
            9605,
            "Sunday on the Rooftop",
            year=2020,
            runtime=96,
            genres=["Comedy", "Romance"],
            overview="Three roommates turn their Madrid apartment terrace into a weekend supper "
            "club, sparking unlikely friendships and a slow-blooming romance.",
            original_language="es",
            certification_us="PG",
            certification_es="A",
            keywords=["madrid", "cooking", "roommates"],
            profile=_profile(
                tone=["light", "heartwarming", "funny"],
                pacing="medium",
                intensity=1,
                viewing_effort="easy",
                ending_feel="warm_resolved",
                humor_style="witty_dry",
                themes=["friendship", "food", "city life"],
                summary="A breezy, sunlit Spanish comedy about shared meals, witty conversation, "
                "and everyday warmth.",
            ),
        ),
        _film(
            9606,
            "The Little Cloud Painter",
            year=2019,
            runtime=79,
            genres=["Animation", "Fantasy", "Family"],
            overview="A spirited girl discovers a hidden attic where painted clouds drift out "
            "into the real sky and must guide a lost storm puff home.",
            original_language="ja",
            certification_us=None,
            certification_es=None,
            keywords=["sky", "painting", "magic"],
            profile=_profile(
                tone=["whimsical", "cozy", "uplifting"],
                pacing="slow",
                intensity=1,
                viewing_effort="comfort_background",
                ending_feel="uplifting",
                humor_style="warm_gentle",
                themes=["imagination", "wonder", "childhood"],
                summary="A soothing, hand-crafted fantasy animation with dreamy skies, gentle "
                "pacing, and quiet joy.",
            ),
        ),
        _film(
            9607,
            "Tea for Two Strangers",
            year=2024,
            runtime=98,
            genres=["Comedy", "Romance"],
            overview="Two commuter-train regulars accidentally swap suitcases and spend a "
            "rainy Saturday crisscrossing London to trade them back.",
            certification_us="PG",
            certification_es="7",
            keywords=["london", "train", "mistaken identity"],
            profile=_profile(
                tone=["romantic", "light", "funny"],
                pacing="medium",
                intensity=1,
                viewing_effort="easy",
                ending_feel="warm_resolved",
                humor_style="witty_dry",
                themes=["chance encounters", "romance", "city walk"],
                summary="A sparkling, low-stakes romantic comedy driven by crisp dialogue and "
                "charming urban detours.",
            ),
        ),
        _film(
            9608,
            "Campfire Chorus",
            year=2018,
            runtime=90,
            genres=["Music", "Comedy", "Family"],
            overview="A retired band teacher rallies a mismatched group of kids at a mountain "
            "camp to stage a surprise acoustic concert.",
            certification_us="G",
            certification_es="A",
            keywords=["music", "camp", "underdog"],
            profile=_profile(
                tone=["uplifting", "heartwarming", "funny"],
                pacing="medium",
                intensity=1,
                viewing_effort="easy",
                ending_feel="uplifting",
                humor_style="warm_gentle",
                themes=["music", "community", "perseverance"],
                summary="An upbeat, crowd-pleasing musical comedy with affectionate humor and an "
                "energizing final performance.",
            ),
        ),
        # --- Clever comedies & light adventures ---
        _film(
            9609,
            "The Museum of Small Mistakes",
            year=2022,
            runtime=104,
            genres=["Comedy", "Drama"],
            overview="A deadpan archivist inherits a quirky provincial museum of failed "
            "inventions and fights an eccentric developer to keep its doors open.",
            certification_us="PG-13",
            certification_es="7",
            keywords=["museum", "quirky", "inventions"],
            profile=_profile(
                tone=["whimsical", "funny", "satirical"],
                pacing="medium",
                intensity=2,
                viewing_effort="easy",
                ending_feel="warm_resolved",
                humor_style="absurd_satirical",
                themes=["eccentricity", "preservation", "ambition"],
                summary="A wry, offbeat satire packed with dry visual gags, charming misfits, "
                "and playful invention.",
            ),
        ),
        _film(
            9610,
            "Midnight Radio 1988",
            year=1988,
            runtime=101,
            genres=["Comedy", "Drama", "Music"],
            overview="A nocturnal college DJ plays obscure vinyl records across a sleepy town, "
            "connecting sleepless listeners through late-night phone-ins.",
            certification_us="PG-13",
            certification_es="12",
            keywords=["radio", "1980s", "vinyl"],
            profile=_profile(
                tone=["heartwarming", "thoughtful", "funny"],
                pacing="medium",
                intensity=2,
                viewing_effort="easy",
                ending_feel="bittersweet",
                humor_style="witty_dry",
                themes=["music", "youth", "connection"],
                summary="A nostalgic late-eighties hangout comedy-drama glowing with warm "
                "soundtracks and late-night conversation.",
            ),
        ),
        _film(
            9611,
            "Letters from Lisbon",
            year=2017,
            runtime=108,
            genres=["Drama", "Romance"],
            overview="An architectural restorer returns to Lisbon to catalogue her grandfather's "
            "notebooks and uncovers a forgotten love story woven through tiled courtyards.",
            original_language="pt",
            certification_us="PG",
            certification_es="A",
            keywords=["lisbon", "architecture", "memory"],
            profile=_profile(
                tone=["thoughtful", "romantic", "melancholic"],
                pacing="slow",
                intensity=2,
                viewing_effort="engaging",
                ending_feel="bittersweet",
                humor_style="none",
                themes=["memory", "family history", "place"],
                summary="A sunlit, reflective drama drifting through tiled streets with quiet "
                "longing and delicate emotional resonance.",
            ),
        ),
        _film(
            9612,
            "The Quiet Lighthouse",
            year=2021,
            runtime=112,
            genres=["Drama"],
            overview="A retiring lighthouse keeper spends one final autumn on a remote Atlantic "
            "rock, teaching a young meteorologist how to read the tides.",
            certification_us="PG",
            certification_es="7",
            keywords=["lighthouse", "island", "solitude"],
            profile=_profile(
                tone=["thoughtful", "melancholic"],
                pacing="slow",
                intensity=2,
                viewing_effort="demanding",
                ending_feel="bittersweet",
                humor_style="none",
                themes=["solitude", "aging", "nature"],
                summary="A contemplative, unhurried coastal drama steeped in ocean wind, quiet "
                "craft, and tender parting.",
            ),
        ),
        # --- Thrillers / heists / mysteries ---
        _film(
            9613,
            "Vault Seven",
            year=2023,
            runtime=116,
            genres=["Thriller", "Crime"],
            overview="A precision lock-picker assembles four specialists to crack a floating "
            "casino vault during a hurricane, only to find an undercover agent inside.",
            collection_id=7001,
            certification_us="PG-13",
            certification_es="12",
            keywords=["heist", "casino", "betrayal"],
            profile=_profile(
                tone=["tense", "exciting"],
                pacing="fast",
                intensity=3,
                viewing_effort="engaging",
                ending_feel="tense_cathartic",
                humor_style="witty_dry",
                content_warnings=["violence", "strong_language"],
                themes=["heist", "trust", "deception"],
                summary="A slick, high-velocity heist thriller balancing sharp banter with "
                "ratcheting suspense and clever twists.",
            ),
        ),
        _film(
            9614,
            "Vault Seven: Monaco",
            year=2025,
            runtime=119,
            genres=["Thriller", "Crime"],
            overview="The same crew reunites on the Riviera to steal a forged painting before "
            "an auction exposes their old alias.",
            collection_id=7001,
            certification_us="PG-13",
            certification_es="12",
            keywords=["heist", "art theft", "monaco"],
            profile=_profile(
                tone=["tense", "exciting"],
                pacing="fast",
                intensity=3,
                viewing_effort="engaging",
                ending_feel="tense_cathartic",
                humor_style="witty_dry",
                content_warnings=["violence"],
                themes=["heist", "loyalty", "art"],
                summary="A glossy, fast-moving caper sequel packed with glamorous locations, "
                "narrow escapes, and razor-sharp suspense.",
            ),
        ),
        _film(
            9615,
            "Signal at Platform Four",
            year=2020,
            runtime=106,
            genres=["Mystery", "Thriller"],
            overview="A night-shift rail dispatcher hears a distress call from a decommissioned "
            "tunnel and races to untangle a decade-old cover-up before sunrise.",
            certification_us="PG-13",
            certification_es="12",
            keywords=["train", "conspiracy", "night shift"],
            profile=_profile(
                tone=["tense", "thoughtful", "dark"],
                pacing="medium",
                intensity=3,
                viewing_effort="engaging",
                ending_feel="tense_cathartic",
                humor_style="none",
                content_warnings=["strong_language"],
                themes=["truth", "conspiracy", "vigilance"],
                summary="A taut nocturnal mystery that builds steady claustrophobic tension "
                "through clever clues and sparse dialogue.",
            ),
        ),
        _film(
            9616,
            "The Glass Alibi",
            year=2019,
            runtime=109,
            genres=["Mystery", "Crime"],
            overview="After a renowned glassblower vanishes during a snowstorm, an observant "
            "insurance investigator interviews seven guests trapped in his mountain studio.",
            certification_us="PG-13",
            certification_es="12",
            keywords=["whodunit", "snowstorm", "detective"],
            profile=_profile(
                tone=["tense", "weird", "satirical"],
                pacing="medium",
                intensity=2,
                viewing_effort="engaging",
                ending_feel="tense_cathartic",
                humor_style="witty_dry",
                themes=["deception", "greed", "deduction"],
                summary="A crisp, puzzle-box whodunit full of sly misdirection, dry wit, and "
                "snowbound intrigue.",
            ),
        ),
        _film(
            9617,
            "Cold Harbor Detective",
            year=2022,
            runtime=128,
            genres=["Crime", "Thriller", "Drama"],
            overview="A weary harbour detective follows a trail of shipping manifests across a "
            "rain-soaked port city to expose a smuggling ring.",
            certification_us="R",
            certification_es="16",
            keywords=["detective", "port", "noir"],
            profile=_profile(
                tone=["gritty", "dark", "tense"],
                pacing="medium",
                intensity=4,
                viewing_effort="engaging",
                ending_feel="bleak_or_ambiguous",
                humor_style="none",
                content_warnings=["violence", "strong_language", "drug_use"],
                themes=["corruption", "obsession", "justice"],
                summary="A rain-slicked, hard-boiled crime thriller drenched in noir shadow and "
                "unrelenting moral pressure.",
            ),
        ),
        # --- Sci-fi & epic adventures ---
        _film(
            9618,
            "Orbital Drift",
            year=2024,
            runtime=124,
            genres=["Science Fiction", "Adventure"],
            overview="When a deep-space relay goes dark, a salvage pilot and an onboard "
            "botanist chart an uncharted nebula to bring home a stranded crew.",
            certification_us="PG-13",
            certification_es="12",
            keywords=["space", "rescue", "nebula"],
            profile=_profile(
                tone=["epic", "exciting", "thoughtful"],
                pacing="medium",
                intensity=3,
                viewing_effort="engaging",
                ending_feel="uplifting",
                humor_style="witty_dry",
                themes=["exploration", "survival", "hope"],
                summary="A sweeping, awe-filled sci-fi adventure pairing grand cosmic visuals "
                "with warm camaraderie and brisk momentum.",
            ),
        ),
        _film(
            9619,
            "Echoes of Tomorrow",
            year=2016,
            runtime=118,
            genres=["Science Fiction", "Mystery"],
            overview="A linguist receives radio recordings dated forty-eight hours in the future "
            "and must decide whether changing one event will erase the people she loves.",
            certification_us="PG-13",
            certification_es="12",
            keywords=["time loop", "linguistics", "paradox"],
            profile=_profile(
                tone=["thoughtful", "weird", "tense"],
                pacing="slow",
                intensity=3,
                viewing_effort="demanding",
                ending_feel="bittersweet",
                humor_style="none",
                themes=["time", "choice", "memory"],
                summary="A cerebral, haunting sci-fi puzzle with deliberate pacing, eerie "
                "atmosphere, and an emotionally resonant twist.",
            ),
        ),
        _film(
            9620,
            "Sands of Aurelia",
            year=2023,
            runtime=148,
            genres=["Adventure", "Action", "Fantasy"],
            overview="A cartographer leads a desert caravan across shifting canyons to uncover "
            "a sunken aqueduct before rival empires ignite a border war.",
            certification_us="PG-13",
            certification_es="12",
            keywords=["desert", "expedition", "empire"],
            profile=_profile(
                tone=["epic", "exciting"],
                pacing="fast",
                intensity=3,
                viewing_effort="engaging",
                ending_feel="tense_cathartic",
                humor_style="none",
                content_warnings=["violence"],
                themes=["ambition", "discovery", "survival"],
                summary="A grand, sun-baked adventure spectacle powered by towering landscapes, "
                "propulsive chases, and high-stakes diplomacy.",
            ),
        ),
        # --- Horror / intense / war (high intensity & warnings) ---
        _film(
            9621,
            "Whispers Under the Floorboards",
            year=2023,
            runtime=97,
            genres=["Horror", "Mystery"],
            overview="A sound engineer restores an abandoned manor in rural Wales and captures "
            "voices on tape that answer back from beneath the cellar stones.",
            certification_us="R",
            certification_es="16",
            keywords=["haunted house", "tape recorder", "cellar"],
            profile=_profile(
                tone=["scary", "tense", "dark"],
                pacing="slow",
                intensity=4,
                viewing_effort="engaging",
                ending_feel="bleak_or_ambiguous",
                humor_style="none",
                content_warnings=["horror_scares"],
                themes=["haunting", "dread", "isolation"],
                summary="A creeping, atmospheric haunted-house horror film built on uncanny sound "
                "design and sustained dread.",
            ),
        ),
        _film(
            9622,
            "The Red Butcher of Hollow Creek",
            year=2021,
            runtime=93,
            genres=["Horror", "Thriller"],
            overview="A group of documentary filmmakers snowed into a defunct logging camp are "
            "stalked through the woods by an unstoppable masked hunter.",
            certification_us="R",
            certification_es="18",
            keywords=["slasher", "woods", "survival"],
            profile=_profile(
                tone=["scary", "gritty", "dark"],
                pacing="fast",
                intensity=5,
                viewing_effort="easy",
                ending_feel="bleak_or_ambiguous",
                humor_style="none",
                content_warnings=["violence", "gore", "horror_scares", "strong_language"],
                themes=["survival", "terror", "isolation"],
                summary="A brutal, relentless survival slasher soaked in visceral shocks, graphic "
                "gore, and non-stop panic.",
            ),
        ),
        _film(
            9623,
            "The Last Trench",
            year=2020,
            runtime=138,
            genres=["War", "Drama"],
            overview="Exhausted infantrymen defend a flooded river crossing through three days "
            "of relentless winter artillery.",
            certification_us="R",
            certification_es="16",
            keywords=["trench warfare", "winter", "soldiers"],
            profile=_profile(
                tone=["dark", "gritty", "melancholic"],
                pacing="slow",
                intensity=5,
                viewing_effort="demanding",
                ending_feel="bleak_or_ambiguous",
                humor_style="none",
                content_warnings=["violence", "gore", "strong_language"],
                themes=["war", "loss", "endurance"],
                summary="A harrowing, unflinching war drama steeped in mud, grief, and the heavy "
                "human toll of prolonged combat.",
            ),
        ),
        # --- Classic / foreign-language / other providers ---
        _film(
            9624,
            "The Clockmaker of Lyon",
            year=1974,
            runtime=102,
            genres=["Drama", "Crime"],
            overview="A quiet watchmaker in Lyon confronts his estrangement from his son after "
            "a sudden investigation pulls their small shop into the spotlight.",
            original_language="fr",
            certification_us="PG",
            certification_es="12",
            keywords=["lyon", "father and son", "1970s"],
            profile=_profile(
                tone=["thoughtful", "melancholic"],
                pacing="slow",
                intensity=2,
                viewing_effort="demanding",
                ending_feel="bittersweet",
                humor_style="none",
                themes=["family", "responsibility", "empathy"],
                summary="A restrained seventies French character study anchored by quiet dignity, "
                "measured pacing, and deep human sympathy.",
            ),
        ),
        _film(
            9625,
            "Neon Ramen Midnight",
            year=2023,
            runtime=105,
            genres=["Comedy", "Drama"],
            overview="Inside a six-seat alley ramen shop in Osaka, night-shift workers swap "
            "confessions over steaming bowls until dawn.",
            original_language="ja",
            certification_us="PG",
            certification_es="7",
            keywords=["ramen", "osaka", "night"],
            profile=_profile(
                tone=["cozy", "heartwarming", "funny"],
                pacing="slow",
                intensity=1,
                viewing_effort="comfort_background",
                ending_feel="warm_resolved",
                humor_style="warm_gentle",
                themes=["food", "community", "everyday life"],
                summary="A comforting, late-night Japanese slice-of-life vignette simmering with "
                "warm humor, food craft, and gentle empathy.",
            ),
        ),
        _film(
            9626,
            "Not On Netflix Exclusive",
            year=2024,
            runtime=85,
            genres=["Comedy", "Romance"],
            overview="Two florists compete for a royal garden commission in a breezy countryside "
            "comedy available only on Prime Video in the US.",
            certification_us="PG",
            certification_es="A",
            streamable=["US:9"],
            keywords=["flowers", "countryside", "rivalry"],
            profile=_profile(
                tone=["cozy", "romantic", "light"],
                pacing="medium",
                intensity=1,
                viewing_effort="easy",
                ending_feel="warm_resolved",
                humor_style="warm_gentle",
                themes=["love", "rivalry", "gardens"],
                summary="A light countryside rom-com used to verify P1 availability filtering.",
            ),
        ),
    ]
