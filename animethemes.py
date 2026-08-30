"""
AnimeThemes / MAL / AniList compatibility layer for animethemes-dl.

Patched for the current AnimeThemes GraphQL API.
"""

import copy
import json
import time

import requests

from printer import fprint
from globals import Opts


THEMESURL = "https://graphql.animethemes.moe"
MALURL = "https://myanimelist.net/animelist/{user}/load.json"
ALURL = "https://graphql.anilist.co"


ALQUERY = """
query userList($user: String) {
    MediaListCollection(userName: $user, type: ANIME) {
        lists {
            entries {
                status
                score
                priority
                media {
                    id
                    idMal
                    title {
                        romaji
                    }
                }
            }
        }
    }
}
"""


def _post_graphql(url, query, variables=None, label="GraphQL"):
    payload = {"query": query}

    if variables is not None:
        payload["variables"] = variables

    response = requests.post(
        url,
        json=payload,
        timeout=60,
    )

    try:
        data = response.json()
    except ValueError:
        response.raise_for_status()
        raise RuntimeError(
            f"{label} returned a non-JSON response."
        )

    if data.get("errors"):
        messages = [
            error.get("message", str(error))
            for error in data["errors"]
        ]

        raise RuntimeError(
            f"{label} error:\n"
            + "\n".join(messages)
        )

    response.raise_for_status()

    return data.get("data", {})


def _chunks(items, size):
    for start in range(0, len(items), size):
        yield items[start:start + size]


def _safe_alias(prefix, value):
    return f"{prefix}{int(value)}"


def _pick_anime_title(title):
    title = title or {}

    return (
        title.get("romaji")
        or title.get("english")
        or title.get("native")
        or ""
    )


def _pick_song_title(title):
    title = title or {}

    return (
        title.get("romaji")
        or title.get("native")
        or ""
    )


def _video_quality(video):
    parts = []

    tags = video.get("tags")

    if tags:
        parts.extend(
            part.strip()
            for part in tags.split(",")
            if part.strip()
        )

    if video.get("nc"):
        parts.append("NC")

    # The old downloader checks for the literal "Trans"
    # when --no-dialogue is enabled.
    if video.get("subbed"):
        parts.append("Trans")

    if video.get("lyrics"):
        parts.append("Lyrics")

    if video.get("uncen"):
        parts.append("Uncen")

    resolution = video.get("resolution")

    if resolution:
        parts.append(str(resolution))

    source = video.get("source")

    if source:
        parts.append(str(source))

    seen = set()
    clean = []

    for part in parts:
        text = str(part).strip()

        if not text:
            continue

        key = text.lower()

        if key in seen:
            continue

        seen.add(key)
        clean.append(text)

    return ", ".join(clean)


def get_mirror_value(mirror):
    """
    Score a mirror using Opts.Download.preffered.
    """

    quality = (
        mirror.get("quality")
        or ""
    ).lower()

    value = 0
    points = len(
        Opts.Download.preffered
    )

    for preferred in Opts.Download.preffered:
        if preferred in quality:
            value += points

        points -= 1

    if quality:
        value += (
            0.1
            * (
                quality.count(",")
                + 1
            )
        )

    return value


def _animethemes_selection():
    return """
        id
        title {
            romaji
            english
            native
        }
        slug
        year
        animethemes {
            type
            sequence
            song {
                title {
                    romaji
                    native
                }
            }
            animethemeentries {
                notes
                nsfw
                spoiler
                version
                videos {
                    edges {
                        node {
                            link
                            tags
                            resolution
                            nc
                            subbed
                            lyrics
                            uncen
                            source
                            audio {
                                link
                            }
                        }
                    }
                }
            }
        }
    """


def themes_get_by_anilist_ids(
    anilist_ids
):
    """
    Fetch AnimeThemes records by AniList ID.

    GraphQL aliases let us keep track of which
    AniList ID belongs to each returned anime.
    """

    ids = sorted(
        {
            int(anilist_id)
            for anilist_id
            in anilist_ids
            if anilist_id is not None
        }
    )

    if not ids:
        return {}

    found = {}

    selection = (
        _animethemes_selection()
    )

    # Moderate batches so a large AniList does
    # not create one giant GraphQL request.
    for batch in _chunks(
        ids,
        40,
    ):
        fields = []

        for anilist_id in batch:
            alias = _safe_alias(
                "a",
                anilist_id,
            )

            fields.append(
                f"""
                {alias}: findAnimeByExternalSite(
                    site: ANILIST,
                    id: [{anilist_id}]
                ) {{
                    {selection}
                }}
                """
            )

        query = (
            "query AnimeThemesBatch {\n"
            + "\n".join(fields)
            + "\n}"
        )

        data = _post_graphql(
            THEMESURL,
            query,
            label=(
                "AnimeThemes GraphQL"
            ),
        )

        for anilist_id in batch:
            alias = _safe_alias(
                "a",
                anilist_id,
            )

            matches = (
                data.get(alias)
                or []
            )

            if matches:
                found[
                    anilist_id
                ] = matches[0]

    return found


def resolve_anilist_ids_from_mal(
    mal_ids
):
    """
    Convert MAL IDs to AniList IDs.

    This keeps MAL mode and the old --id
    option working.
    """

    ids = sorted(
        {
            int(mal_id)
            for mal_id
            in mal_ids
            if mal_id is not None
        }
    )

    if not ids:
        return {}

    mapping = {}

    for batch in _chunks(
        ids,
        40,
    ):
        fields = []

        for mal_id in batch:
            alias = _safe_alias(
                "m",
                mal_id,
            )

            fields.append(
                f"""
                {alias}: Media(
                    idMal: {mal_id},
                    type: ANIME
                ) {{
                    id
                    idMal
                }}
                """
            )

        query = (
            "query AniListMalLookup {\n"
            + "\n".join(fields)
            + "\n}"
        )

        data = _post_graphql(
            ALURL,
            query,
            label="AniList GraphQL",
        )

        for mal_id in batch:
            alias = _safe_alias(
                "m",
                mal_id,
            )

            media = data.get(alias)

            if (
                media
                and media.get("id")
                is not None
            ):
                mapping[
                    mal_id
                ] = int(
                    media["id"]
                )

    return mapping


def format_animethemes_anime(
    raw_anime,
    mal_id,
):
    """
    Convert the new AnimeThemes response into
    the old structure downloader.py expects.
    """

    anime_title = (
        _pick_anime_title(
            raw_anime.get(
                "title"
            )
        )
    )

    short_title = (
        raw_anime.get("slug")
        or anime_title
    )

    output = {
        "mal_id": int(mal_id),
        "title": anime_title,
        "short_title": short_title,
        "year": (
            raw_anime.get("year")
            or 0
        ),
        "cover": None,
        "themes": [],
    }

    for theme in (
        raw_anime.get(
            "animethemes"
        )
        or []
    ):
        theme_type = str(
            theme.get("type")
            or ""
        )

        sequence = (
            theme.get("sequence")
        )

        if sequence is None:
            display_type = (
                theme_type
            )
        else:
            display_type = (
                f"{theme_type}"
                f"{sequence}"
            )

        song = (
            theme.get("song")
            or {}
        )

        song_title = (
            _pick_song_title(
                song.get("title")
            )
        )

        if not song_title:
            song_title = (
                display_type
                or "Unknown Theme"
            )

        mirrors = []
        note_parts = []

        for entry in (
            theme.get(
                "animethemeentries"
            )
            or []
        ):
            notes = (
                entry.get("notes")
            )

            if notes:
                note_parts.append(
                    str(notes)
                )

            # downloader.py already checks
            # these words for its filters.
            if entry.get("nsfw"):
                note_parts.append(
                    "NSFW"
                )

            if entry.get("spoiler"):
                note_parts.append(
                    "Spoiler"
                )

            video_connection = (
                entry.get("videos")
                or {}
            )

            edges = (
                video_connection.get(
                    "edges"
                )
                or []
            )

            for edge in edges:
                video = (
                    (edge or {}).get(
                        "node"
                    )
                    or {}
                )

                video_link = (
                    video.get("link")
                )

                audio = (
                    video.get("audio")
                    or {}
                )

                audio_link = (
                    audio.get("link")
                )

                if (
                    not video_link
                    or not audio_link
                ):
                    continue

                mirrors.append(
                    {
                        "mirror": (
                            video_link
                        ),
                        "audio": (
                            audio_link
                        ),
                        "quality": (
                            _video_quality(
                                video
                            )
                        ),
                    }
                )

        # Remove exact duplicate mirrors.
        unique_mirrors = []
        seen = set()

        for mirror in mirrors:
            key = (
                mirror.get(
                    "mirror"
                ),
                mirror.get(
                    "audio"
                ),
            )

            if key in seen:
                continue

            seen.add(key)
            unique_mirrors.append(
                mirror
            )

        if not unique_mirrors:
            continue

        unique_mirrors.sort(
            key=get_mirror_value,
            reverse=True,
        )

        # Remove duplicate notes while
        # keeping their original order.
        clean_notes = []
        seen_notes = set()

        for note in note_parts:
            if note in seen_notes:
                continue

            seen_notes.add(note)
            clean_notes.append(
                note
            )

        output["themes"].append(
            {
                "type": (
                    display_type
                ),
                "title": (
                    song_title
                ),
                "notes": (
                    " | ".join(
                        clean_notes
                    )
                ),
                "mirrors": (
                    unique_mirrors
                ),
            }
        )

    return output


def parse_anime(anime):
    """
    Compatibility helper for the old project.

    OP1, OP2, ED1, etc. are kept separate.
    """

    for theme in (
        anime.get("themes", [])
    ):
        theme.get(
            "mirrors",
            [],
        ).sort(
            key=get_mirror_value,
            reverse=True,
        )

    return anime


def mal_get_short(
    username,
    **kwargs,
):
    """
    Get one page of a MAL list.
    """

    url = (
        MALURL.format(
            user=username
        )
        + "?"
    )

    url += "&".join(
        key
        + "="
        + str(value)
        for key, value
        in kwargs.items()
    )

    response = requests.get(
        url,
        timeout=60,
    )

    if (
        response.status_code
        == 200
    ):
        return response.json()

    if (
        response.status_code
        == 500
    ):
        fprint(
            "error",
            (
                "too many requests "
                "made, try again later"
            ),
        )

    response.raise_for_status()


def mal_get_unsorted(
    username,
    **kwargs,
):
    """
    Get a complete MAL list,
    including lists over 300 entries.
    """

    output = []
    offset = 0

    while True:
        kwargs["offset"] = (
            offset
        )

        data = mal_get_short(
            username,
            **kwargs,
        )

        if not data:
            return output

        output.extend(data)

        if len(data) < 300:
            return output

        offset += 300


def mal_get(
    username,
    **kwargs,
):
    """
    Get MAL list sorted into the
    old status buckets.
    """

    if username == "":
        return []

    output = [
        []
        for _ in range(7)
    ]

    data = mal_get_unsorted(
        username,
        **kwargs,
    )

    for anime in data:
        output[
            anime["status"]
        ].append(anime)

    return output


def sort_al(data):
    """
    Convert AniList data into the MAL-like
    format the original downloader expects.
    """

    output = [
        []
        for _ in range(7)
    ]

    lists = (
        data.get(
            "data",
            {},
        )
        .get(
            "MediaListCollection",
            {},
        )
        .get(
            "lists",
            [],
        )
    )

    status_map = {
        "CURRENT": 1,
        "COMPLETED": 2,
        "PAUSED": 3,
        "DROPPED": 4,
        "PLANNING": 6,
        "REPEATING": 2,
    }

    for anime_list in lists:
        for entry in (
            anime_list.get(
                "entries"
            )
            or []
        ):
            status_name = (
                entry.get(
                    "status"
                )
            )

            if (
                status_name
                not in status_map
            ):
                continue

            media = (
                entry.get("media")
                or {}
            )

            mal_id = (
                media.get("idMal")
            )

            anilist_id = (
                media.get("id")
            )

            # The old downloader is built
            # around MAL IDs, so skip shows
            # AniList cannot map to MAL.
            if (
                mal_id is None
                or anilist_id
                is None
            ):
                continue

            status = (
                status_map[
                    status_name
                ]
            )

            output[
                status
            ].append(
                {
                    "status": (
                        status
                    ),
                    "score": (
                        entry.get(
                            "score",
                            0,
                        )
                    ),
                    "priority_string": (
                        entry.get(
                            "priority",
                            0,
                        )
                    ),
                    "anime_id": int(
                        mal_id
                    ),
                    "anilist_id": int(
                        anilist_id
                    ),
                    "anime_title": (
                        media
                        .get(
                            "title",
                            {},
                        )
                        .get(
                            "romaji"
                        )
                        or ""
                    ),
                }
            )

    return output


def al_get(
    username,
    variables=None,
):
    """
    Get the user's list from AniList.
    """

    if username == "":
        return []

    if variables is None:
        variables = {}

    variables = dict(
        variables
    )

    variables["user"] = (
        username
    )

    data = _post_graphql(
        ALURL,
        ALQUERY,
        variables=variables,
        label="AniList GraphQL",
    )

    return sort_al(
        {
            "data": data
        }
    )


def get_proper(
    username,
    anilist=False,
    extra_ids=None,
    **mal_kwargs,
):
    """
    Get MAL/AniList list data, fetch themes
    from the current AnimeThemes API, then
    return the old structure downloader.py
    expects.
    """

    if extra_ids is None:
        extra_ids = []

    Opts.Download.preffered = [
        item.lower()
        for item
        in Opts.Download.preffered
    ]

    # -------------------------------------
    # Get the user's anime list
    # -------------------------------------

    started = time.time()

    fprint(
        "get",
        (
            "getting data from "
            + (
                "anilist.co"
                if anilist
                else "myanimelist.net"
            )
        ),
        end="",
    )

    if anilist:
        list_data = al_get(
            username
        )
    else:
        list_data = mal_get(
            username,
            **mal_kwargs,
        )

    fprint(
        " | "
        + str(
            int(
                (
                    time.time()
                    - started
                )
                * 1000
            )
        )
        + "ms"
    )

    # -------------------------------------
    # Build MAL ID -> AniList ID map
    # -------------------------------------

    mal_to_anilist = {}

    if anilist:
        for status_list in (
            list_data
        ):
            for anime in (
                status_list
            ):
                mal_id = (
                    anime.get(
                        "anime_id"
                    )
                )

                anilist_id = (
                    anime.get(
                        "anilist_id"
                    )
                )

                if (
                    mal_id
                    is None
                    or anilist_id
                    is None
                ):
                    continue

                mal_to_anilist[
                    int(mal_id)
                ] = int(
                    anilist_id
                )

    else:
        mal_ids = []

        for status_list in (
            list_data
        ):
            for anime in (
                status_list
            ):
                mal_id = (
                    anime.get(
                        "anime_id"
                    )
                )

                if (
                    mal_id
                    is not None
                ):
                    mal_ids.append(
                        int(mal_id)
                    )

        mal_to_anilist.update(
            resolve_anilist_ids_from_mal(
                mal_ids
            )
        )

    # The original --id option means
    # MyAnimeList ID. Keep that behavior.
    extra_mal_ids = [
        int(mal_id)
        for mal_id
        in extra_ids
        if mal_id is not None
    ]

    unresolved_extra = [
        mal_id
        for mal_id
        in extra_mal_ids
        if mal_id
        not in mal_to_anilist
    ]

    if unresolved_extra:
        mal_to_anilist.update(
            resolve_anilist_ids_from_mal(
                unresolved_extra
            )
        )

    # -------------------------------------
    # Fetch AnimeThemes data
    # -------------------------------------

    started = time.time()

    fprint(
        "get",
        (
            "getting data from "
            "AnimeThemes GraphQL"
        ),
        end="",
    )

    raw_by_anilist = (
        themes_get_by_anilist_ids(
            mal_to_anilist.values()
        )
    )

    themes_by_mal = {}

    for (
        mal_id,
        anilist_id,
    ) in mal_to_anilist.items():

        raw_anime = (
            raw_by_anilist.get(
                anilist_id
            )
        )

        if not raw_anime:
            continue

        parsed = (
            format_animethemes_anime(
                raw_anime,
                mal_id,
            )
        )

        if parsed.get("themes"):
            themes_by_mal[
                mal_id
            ] = parsed

    fprint(
        " | "
        + str(
            int(
                (
                    time.time()
                    - started
                )
                * 1000
            )
        )
        + "ms"
    )

    # -------------------------------------
    # Put theme data back into old
    # downloader status buckets
    # -------------------------------------

    mal_list = {
        status: []
        for status
        in range(7)
    }

    list_mal_ids = set()

    for (
        status,
        animes,
    ) in enumerate(
        list_data
    ):
        for list_anime in (
            animes
        ):
            mal_id = (
                list_anime.get(
                    "anime_id"
                )
            )

            if mal_id is None:
                continue

            mal_id = int(
                mal_id
            )

            list_mal_ids.add(
                mal_id
            )

            theme_anime = (
                themes_by_mal.get(
                    mal_id
                )
            )

            if not theme_anime:
                continue

            anime = copy.deepcopy(
                theme_anime
            )

            anime[
                "mal_data"
            ] = list_anime

            mal_list[
                status
            ].append(
                anime
            )

    # -------------------------------------
    # Explicit --id shows
    # -------------------------------------

    extras = []

    for mal_id in (
        extra_mal_ids
    ):
        # Don't duplicate a show already
        # present on the user's list.
        if (
            mal_id
            in list_mal_ids
        ):
            continue

        theme_anime = (
            themes_by_mal.get(
                mal_id
            )
        )

        if not theme_anime:
            continue

        anime = copy.deepcopy(
            theme_anime
        )

        anime["mal_data"] = {
            "status": 5,
            "score": 10,
            "priority_string": (
                "High"
            ),
            "anime_id": mal_id,
            "anime_title": (
                anime.get(
                    "title",
                    "",
                )
            ),
        }

        extras.append(anime)

    mal_list[0] = extras

    return mal_list


if __name__ == "__main__":
    Opts.Print.quiet = False
    Opts.Download.preffered = []

    x = get_proper(
        "sadru",
        False,
    )

    y = get_proper(
        "sadru",
        True,
    )

    with open(
        "animethemes.malsave.json",
        "w",
        encoding="utf-8",
    ) as file:
        json.dump(
            x,
            file,
            indent=4,
            ensure_ascii=False,
        )

    with open(
        "animethemes.alsave.json",
        "w",
        encoding="utf-8",
    ) as file:
        json.dump(
            y,
            file,
            indent=4,
            ensure_ascii=False,
        )
