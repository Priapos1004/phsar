import re
from datetime import UTC, date, datetime
from typing import Any, NamedTuple

from sqlalchemy import (
    Boolean,
    ColumnElement,
    Date,
    Float,
    Text,
    and_,
    asc,
    case,
    cast,
    desc,
    distinct,
    exists,
    false,
    func,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import ARRAY, aggregate_order_by, array
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.anime import Anime
from app.models.genre import Genre
from app.models.media import (
    AGE_RATING_TIERS,
    AIRING_STATUS_CURRENTLY_AIRING,
    AIRING_STATUS_FINISHED_AIRING,
    AIRING_STATUS_NOT_YET_AIRED,
    MAIN_STORY_RELATIONS,
    RELATION_SCORE_WEIGHTS,
    SEASON_ORDER,
    SEASONS_IN_ORDER,
    YEAR_ONLY_RANK,
    Media,
    MediaType,
    RelationType,
    SeasonType,
)
from app.models.media_genre import MediaGenre
from app.models.media_relation_edges import MediaRelationEdges
from app.models.media_search import MediaSearch
from app.models.media_studio import MediaStudio
from app.models.studio import Studio
from app.models.user_settings import NameLanguage
from app.schemas.media_filter_schema import (
    ASCENDING_SORTS,
    UNDIRECTED_SORTS,
    AiringScope,
    CatalogueSearchFilters,
    GenreFilter,
    GenreGroup,
    MatchMode,
    SortDir,
    SortKey,
    SortValueFields,
)


def weighted_score_expr(score, scored_by):
    """Confidence-weighted MAL score `score * log10(scored_by + 1)` — log10 (not
    ln) dampens the vote-count weight so a very popular but mediocre title can't
    outrank a higher-scored niche one. Single source of truth for the SQL form (the
    Python twin is `scrape_dispatcher._weighted_score`). `score` / `scored_by` may be
    plain columns (per-media, media DAOs) or the per-anime weighted means
    (`weighted_mean_score_expr` / `weighted_mean_votes_expr`).

    Float8 `log10`, the C function the twin's `math.log10` calls —
    `test_weighted_score_matches_python_twin` guards the equivalence. Not numeric
    `log(10, x)`: it costs ~60x more per row, enough to dominate every ordering by
    score and both badges (measured in
    compound-docs/2026-10-07-v0.16.0-search-rework.md).

    Computed per query over the whole catalogue. Past ~50k media, store it: a
    generated `media.weighted_score` column with an index, and a per-anime aggregate
    kept current by every write that changes an anime's media or their scores."""
    return score * func.log10(cast(scored_by + 1, Float))


def _score_weight_case():
    """CASE mapping `Media.relation_type` → its `RELATION_SCORE_WEIGHTS` weight
    (unknown/unmapped → 0). SQL twin of the Python weight lookup in
    `anime_search_service._compute_anime_aggregates`."""
    whens = [
        (Media.relation_type == rt, float(w))
        for rt, w in RELATION_SCORE_WEIGHTS.items()
    ]
    return case(*whens, else_=0.0)


def _relation_weighted_mean(value_col):
    """`Σ(w·value) / Σ(w)` over an anime's media that have a non-null score,
    weighted by relation type (`RELATION_SCORE_WEIGHTS`). Aggregate expression —
    use under a per-anime GROUP BY. NULL when the anime has no scored,
    positively-weighted media (only side stories/recaps scored → the anime reads
    as unscored, matching the display twin)."""
    w = _score_weight_case()
    scored = Media.score.is_not(None)
    num = func.sum(w * value_col).filter(scored)
    den = func.sum(w).filter(scored)
    return num / func.nullif(den, 0.0)


def weighted_mean_score_expr():
    """Per-anime relation-weighted mean MAL score (`S_w`) — the displayed
    `avg_score` and the score half of the ranking/pill metric."""
    return _relation_weighted_mean(Media.score)


def weighted_mean_votes_expr():
    """Per-anime relation-weighted mean vote count (`V_w`) — the displayed
    `avg_scored_by` and the confidence half of the ranking/pill metric."""
    return _relation_weighted_mean(Media.scored_by)


def anime_mal_figures(anime_id_scope):
    """Per anime in `anime_id_scope`, `(anime_id, score, votes)`: the MAL score and vote count
    its card shows."""
    return (
        select(Media.anime_id, weighted_mean_score_expr().label("score"), weighted_mean_votes_expr().label("votes"))
        .where(Media.anime_id.in_(anime_id_scope))
        .group_by(Media.anime_id)
    )


def top_percent_of(metric, *, ascending: bool = False):
    """`metric`'s "Top N%" over the rows its query yields, best first — the highest, or the
    lowest when `ascending`, as a ranking's own rank 1 is: the rank as a percentage of the
    rows, rounded up — ties share their best rank, and the worst row reads 100. One rule for
    every "Top N%" the app shows.

    `rank()` rather than a count of the better rows, which would spare one badge its
    sort: the filter needs every row's rank."""
    rank = func.rank().over(order_by=metric.asc() if ascending else metric.desc())
    total = func.count().over()
    return (rank * 100 + total - 1) // total


def percent_rank(population):
    """`(id, metric, top_percent)` over `population`'s `(id, metric)` rows."""
    return select(
        population.c.id, population.c.metric, top_percent_of(population.c.metric).label("top_percent"),
    ).subquery()


def top_percent_ranking(*, per_anime: bool):
    """`(id, metric, top_percent)` for every scored anime or media: the "Top N%" badge,
    ranked by `weighted_score_expr` over the whole catalogue (per anime, its
    relation-weighted means), and unfiltered, so N% is the same figure whatever else a
    search selects."""
    if per_anime:
        mean_score = weighted_mean_score_expr()
        scored = (
            select(
                Media.anime_id.label("id"),
                weighted_score_expr(mean_score, weighted_mean_votes_expr()).label("metric"),
            )
            .group_by(Media.anime_id)
            .having(mean_score.is_not(None))
        )
    else:
        scored = select(
            Media.id.label("id"), weighted_score_expr(Media.score, Media.scored_by).label("metric"),
        ).where(Media.score.is_not(None))
    return percent_rank(scored.subquery())


async def top_percents(db: AsyncSession, ids: list[int], *, per_anime: bool) -> dict[int, int]:
    """Each of `ids`' "Top N%" badge; an unscored row has none."""
    ranking = top_percent_ranking(per_anime=per_anime)
    stmt = select(ranking.c.id, ranking.c.top_percent).where(ranking.c.id.in_(ids))
    return dict((await db.execute(stmt)).tuples().all())


def _top_percent_ids(top_percent: int, *, per_anime: bool):
    ranking = top_percent_ranking(per_anime=per_anime)
    return select(ranking.c.id).where(ranking.c.top_percent <= top_percent)


def _needed(names: list[str], mode: MatchMode) -> int:
    """How many of the selected `names` a row must carry under `mode`."""
    return len(set(names)) if mode == MatchMode.ALL else 1


def _carrying_studios(credits, key, studio_names: list[str], mode: MatchMode):
    """`credits` — a select over `MediaStudio` rows — grouped by `key`, keeping the
    groups credited to one (`any`) or every (`all`) of `studio_names`. Used as a
    membership test rather than a join, so a row matching several of the selected
    studios doesn't fan out into duplicates."""
    return (
        credits.join(Studio, Studio.id == MediaStudio.studio_id)
        .where(Studio.name.in_(studio_names))
        .group_by(key)
        .having(func.count(distinct(Studio.id)) >= _needed(studio_names, mode))
    )


def _season_condition(anime_season: list[str]):
    """A media in any of the chosen seasons (`FilterSeason`). A bare year matches only the media
    MAL names no season for, not that whole year."""
    return or_(*(
        (Media.anime_season_year == int(year)) & (Media.anime_season_name == (SeasonType(name) if name else None))
        for name, _, year in (value.rpartition(" ") for value in anime_season)
    ))


def season_filter(season: SeasonType | None, year: int) -> str:
    """The value `_season_condition` reads: "Fall 2026", or "2026" without a season."""
    return f"{season.value} {year}" if season else str(year)


def _build_categorical_conditions(
    filters: CatalogueSearchFilters, *, for_anime: bool = False,
) -> list:
    """Build WHERE conditions for categorical media filters.

    `for_anime=True` excludes `age_rating` and `airing_status` — those move
    to HAVING-clause aggregations in `apply_anime_having_filters` so the
    filter matches the card's derived display value (max age across media,
    the airing status and its upcoming flag) instead of the any-media WHERE
    semantics that media-view search uses.
    """
    conditions = []
    if filters.media_type:
        conditions.append(Media.media_type.in_(filters.media_type))
    if filters.relation_type:
        conditions.append(Media.relation_type.in_(filters.relation_type))
    if not for_anime and filters.age_rating:
        conditions.append(Media.age_rating.in_(filters.age_rating))
    if not for_anime and filters.airing_status:
        conditions.append(Media.airing_status.in_(filters.airing_status))
    if filters.original_source:
        conditions.append(Media.original_source.in_(filters.original_source))
    if filters.anime_season:
        conditions.append(_season_condition(filters.anime_season))
    return conditions


def apply_media_filters(stmt, filters: CatalogueSearchFilters):
    """Apply media metadata filters (genre, studio, scores, etc.) to a query.
    The statement must already have Media accessible (via select or join)."""

    # Genre filter: the media's own genres, where the anime grain counts a majority
    if filters.genres:
        carried = (
            select(MediaGenre.media_id, Genre.name)
            .join(Genre, Genre.id == MediaGenre.genre_id)
            .where(Genre.name.in_(_named_genres(filters.genres)))
        ).subquery()
        stmt = stmt.where(_genre_match(Media.id, carried, filters.genres))

    if filters.studio_name:
        stmt = stmt.where(Media.id.in_(_carrying_studios(
            select(MediaStudio.media_id), MediaStudio.media_id, filters.studio_name, filters.studio_mode,
        )))

    if filters.top_percent is not None:
        stmt = stmt.where(Media.id.in_(_top_percent_ids(filters.top_percent, per_anime=False)))

    conditions = _build_categorical_conditions(filters)

    if filters.score_min is not None:
        conditions.append(Media.score.isnot(None) & (Media.score >= filters.score_min))
    if filters.score_max is not None:
        conditions.append(Media.score.isnot(None) & (Media.score <= filters.score_max))
    if filters.scored_by_min is not None:
        conditions.append(Media.scored_by >= filters.scored_by_min)
    if filters.scored_by_max is not None:
        conditions.append(Media.scored_by <= filters.scored_by_max)
    if filters.episodes_min is not None:
        conditions.append(Media.episodes.isnot(None) & (Media.episodes >= filters.episodes_min))
    if filters.episodes_max is not None:
        conditions.append(Media.episodes.isnot(None) & (Media.episodes <= filters.episodes_max))
    if filters.duration_per_episode_min is not None:
        conditions.append(
            Media.duration_seconds.isnot(None) & (Media.duration_seconds >= filters.duration_per_episode_min)
        )
    if filters.duration_per_episode_max is not None:
        conditions.append(
            Media.duration_seconds.isnot(None) & (Media.duration_seconds <= filters.duration_per_episode_max)
        )
    if filters.total_watch_time_min is not None:
        conditions.append(
            Media.total_watch_time.isnot(None) & (Media.total_watch_time >= filters.total_watch_time_min)
        )
    if filters.total_watch_time_max is not None:
        conditions.append(
            Media.total_watch_time.isnot(None) & (Media.total_watch_time <= filters.total_watch_time_max)
        )

    if conditions:
        stmt = stmt.where(and_(*conditions))

    return stmt


def anime_genre_majority_relation(genre_names: set[str] | None = None):
    """The `(anime_id, genre_name)` pairs where that genre is carried by a
    MAJORITY of the anime's media (`genre_count * 2 > total`) — a subquery.

    **Single source of the majority rule**, because two features depend on it
    agreeing with itself: the anime-view genre dropdown offers exactly the genres
    that can pass (`filter_service._get_anime_majority_genres` projects
    `DISTINCT genre_name` from here), and the search filter tests membership
    (`_genre_match` below). Written twice, a threshold change
    would silently offer genres in the dropdown that the filter then rejects —
    an empty result page with no explanation.

    `genre_names` narrows the scan when the caller knows which genres it cares
    about; the dropdown passes None and takes them all.

    The denominator is the anime's FULL media count, deliberately unfiltered: the
    majority a user means when picking a genre is "most of this anime", not "most
    of whatever survived my other filters". Pinned by
    `test_genre_majority_denominator_survives_a_pre_filter`.
    """
    genre_counts = select(
        Media.anime_id.label("anime_id"),
        Genre.name.label("genre_name"),
        func.count(Media.id).label("genre_count"),
    ).join(MediaGenre, MediaGenre.media_id == Media.id).join(
        Genre, Genre.id == MediaGenre.genre_id
    )
    if genre_names:
        genre_counts = genre_counts.where(Genre.name.in_(genre_names))
    genre_counts_sq = genre_counts.group_by(Media.anime_id, Genre.name).subquery()

    media_totals = (
        select(
            Media.anime_id.label("anime_id"),
            func.count(Media.id).label("total"),
        )
        .group_by(Media.anime_id)
    ).subquery()

    return (
        select(genre_counts_sq.c.anime_id, genre_counts_sq.c.genre_name)
        .join(media_totals, media_totals.c.anime_id == genre_counts_sq.c.anime_id)
        .where(genre_counts_sq.c.genre_count * 2 > media_totals.c.total)
    ).subquery()


_GENRE_NAMES = ARRAY(Text)


def _named_genres(genres: GenreFilter) -> set[str]:
    return {name for group in genres.groups for name in (*group.include, *group.exclude)}


def _genre_match(key, carried, genres: GenreFilter):
    """`key` among the rows whose genres satisfy `genres`, over `carried`: a subquery of
    the `(key, genre name)` pairs a row carries among the genres the expression names.

    One non-correlated pass: the pairs fold into one array per row, which every group
    tests with array operators. The alternative shape — one correlated subquery per
    genre — grows superlinearly, since each added genre both adds a SubPlan and widens
    the set every existing SubPlan is re-evaluated over, and this fires on every edit
    of the genre field. A row absent from `carried` carries none of the named genres:
    it is outer-joined in as an empty array, which an exclusion keeps.
    """
    carried_key, carried_name = carried.c
    held = (
        select(carried_key.label("key"), cast(func.array_agg(carried_name), _GENRE_NAMES).label("names"))
        .group_by(carried_key)
    ).subquery()
    names = func.coalesce(held.c.names, cast(array([]), _GENRE_NAMES), type_=_GENRE_NAMES)

    def carries(listed: list[str], mode: MatchMode) -> ColumnElement[bool]:
        return names.contains(listed) if mode == MatchMode.ALL else names.overlap(listed)

    def satisfies(group: GenreGroup) -> ColumnElement[bool]:
        parts = []
        if group.include:
            parts.append(carries(group.include, group.mode))
        if group.exclude:
            parts.append(~carries(group.exclude, group.exclude_mode))
        return and_(*parts)

    joined = (and_ if genres.mode == MatchMode.ALL else or_)(*(satisfies(group) for group in genres.groups))
    return key.in_(select(key).outerjoin(held, held.c.key == key).where(joined))


MAIN_STORY = Media.relation_type.in_(MAIN_STORY_RELATIONS)

# A main-story media not aired yet: what `_announced_keys` counts as an announcement.
ANNOUNCED_MAIN_STORY = MAIN_STORY & (Media.airing_status == AIRING_STATUS_NOT_YET_AIRED)


def _unstarted_retelling() -> ColumnElement[bool]:
    """The unstarted retellings of docs/features/readiness.md, "The verdict", their links read off
    both ends (docs/features/relations.md, "Pass 1 — capture").

    An uncorrelated `IN` finds the few there are once per query. As an `EXISTS` on each row, the
    planner prices it over every media, enough to JIT-compile a catalogue-wide query for longer
    than it runs."""
    retelling, prequel = aliased(Media), aliased(Media)

    def link(mal_id, relation: str):
        return func.jsonb_build_array(func.jsonb_build_array(mal_id, relation))

    premiered = exists().where(
        prequel.anime_id == retelling.anime_id,
        prequel.airing_status != AIRING_STATUS_NOT_YET_AIRED,
        MediaRelationEdges.media_id.in_((retelling.id, prequel.id)),
        MediaRelationEdges.edges.contains(link(prequel.mal_id, "prequel"))
        | MediaRelationEdges.edges.contains(link(retelling.mal_id, "sequel")),
    )
    return Media.id.in_(select(retelling.id).where(
        retelling.relation_type == RelationType.AlternativeVersion,
        retelling.airing_status == AIRING_STATUS_NOT_YET_AIRED,
        ~premiered,
    ))


# F of docs/features/readiness.md, "The verdict", less any unstarted retelling the user listed, which
# each reader adds back. Derived rather than stored, since the rows it reads each change on their own.
AWAITED_STORY = MAIN_STORY & ~_unstarted_retelling()


def with_sequels(key, value: bool) -> ColumnElement[bool]:
    """`key` (an anime id, or a media's `anime_id`) belongs to an anime with more than one
    main-story entry, or, with `value` false, to one with at most one
    (docs/features/search.md#anime-view-filters). One non-correlated pass, so both grains
    share it."""
    several = select(Media.anime_id).where(MAIN_STORY).group_by(Media.anime_id).having(func.count() > 1)
    return key.in_(several) if value else key.not_in(several)


def apply_anime_pre_filters(stmt, filters: CatalogueSearchFilters):
    """Select WHICH ANIME qualify. Independent conditions, all selecting anime rather
    than narrowing the grouped media rows:

    - Categorical + studio, with 'any media matches' semantics — an anime is of
      type TV when at least one of its media is. These share ONE subquery, so the
      categorical conditions and the studios hold for the same media: studio X +
      type TV means one media is a TV by X. Coupling both modes keeps them equal for
      a single studio.
    - Genre majority, which gets its own subquery precisely because it is NOT a
      same-media-row question — it's an aggregate over the anime's whole media
      set (see `_genre_match`).

    Range, age_rating and airing_status filters are excluded here; they use
    HAVING aggregations that mirror the anime card's derived display values.

    Selecting anime rather than filtering the grouped media rows keeps the aggregates
    (`avg_score`/`avg_scored_by`/`total_episodes`/`media_count` and every HAVING
    filter) over the anime's full media set, so the shown score and the ordering
    derived from it are filter-independent — see
    compound-docs/2026-07-19-anime-score-main-only.md.
    """
    conditions = _build_categorical_conditions(filters, for_anime=True)
    matching = select(Media.anime_id).where(*conditions)
    if filters.studio_name:
        matching = _carrying_studios(
            matching.join(MediaStudio, MediaStudio.media_id == Media.id),
            Media.anime_id, filters.studio_name, filters.studio_mode,
        )
    if filters.studio_name or conditions:
        stmt = stmt.where(Anime.id.in_(matching))

    if filters.genres:
        majority = anime_genre_majority_relation(_named_genres(filters.genres))
        stmt = stmt.where(_genre_match(Anime.id, majority, filters.genres))

    if filters.top_percent is not None:
        stmt = stmt.where(Anime.id.in_(_top_percent_ids(filters.top_percent, per_anime=True)))

    if filters.with_sequels is not None:
        stmt = stmt.where(with_sequels(Anime.id, filters.with_sequels))

    return stmt


def apply_anime_having_filters(stmt, filters: CatalogueSearchFilters, agg_columns: dict):
    """Apply HAVING-clause filters on aggregated values for anime-level search.
    agg_columns maps field names to SQLAlchemy aggregate column expressions.

    Genre is NOT here — it's a majority test over the anime's media set, which
    `apply_anime_pre_filters` answers in one non-correlated pass."""
    conditions = []

    if filters.score_min is not None:
        conditions.append(agg_columns["avg_score"].isnot(None) & (agg_columns["avg_score"] >= filters.score_min))
    if filters.score_max is not None:
        conditions.append(agg_columns["avg_score"].isnot(None) & (agg_columns["avg_score"] <= filters.score_max))
    if filters.scored_by_min is not None:
        conditions.append(agg_columns["avg_scored_by"] >= filters.scored_by_min)
    if filters.scored_by_max is not None:
        conditions.append(agg_columns["avg_scored_by"] <= filters.scored_by_max)
    if filters.episodes_min is not None:
        conditions.append(agg_columns["total_episodes"].isnot(None) & (agg_columns["total_episodes"] >= filters.episodes_min))
    if filters.episodes_max is not None:
        conditions.append(agg_columns["total_episodes"].isnot(None) & (agg_columns["total_episodes"] <= filters.episodes_max))
    if filters.total_watch_time_min is not None:
        conditions.append(agg_columns["total_watch_time"].isnot(None) & (agg_columns["total_watch_time"] >= filters.total_watch_time_min))
    if filters.total_watch_time_max is not None:
        conditions.append(agg_columns["total_watch_time"].isnot(None) & (agg_columns["total_watch_time"] <= filters.total_watch_time_max))

    # Age-rating filter: compare against MAX(media.age_rating_numeric), the
    # same aggregation `_compute_anime_aggregates` uses for the card's
    # displayed age. A mixed-rating anime (e.g. G main + R side-story)
    # surfaces under R, not G, because the card surfaces under R.
    if filters.age_rating:
        tiers = [AGE_RATING_TIERS[rating] for rating in filters.age_rating]
        conditions.append(func.max(Media.age_rating_numeric).in_(tiers))

    # Airing-status filter: the card's status and its upcoming flag in SQL
    # (`_compute_airing_status`, docs/features/search.md#anime-view-filters). An unknown
    # status matches nothing.
    if filters.airing_status:
        main = filters.airing_scope == AiringScope.MAIN

        def has(status: str):
            held = Media.airing_status == status
            return func.bool_or(held & MAIN_STORY if main else held)

        airing = has(AIRING_STATUS_CURRENTLY_AIRING)
        reads = {
            AIRING_STATUS_CURRENTLY_AIRING: airing,
            AIRING_STATUS_FINISHED_AIRING: ~airing & has(AIRING_STATUS_FINISHED_AIRING),
            AIRING_STATUS_NOT_YET_AIRED: has(AIRING_STATUS_NOT_YET_AIRED),
        }
        conditions.append(or_(*(reads.get(s, false()) for s in filters.airing_status)))

    if conditions:
        stmt = stmt.having(and_(*conditions))

    return stmt


# The fuzzy tier's thresholds, strictest first — `title_match_passes` makes each a
# pass of its own, which `fetch_search_results` tries in turn.
#
# word_similarity compares the query's trigrams with the best contiguous stretch
# of the title's, as shared / (query ∪ stretch). A typo at the end of a word costs
# only the trigrams it breaks ("frieran" → Frieren, 5/8); a letter dropped mid-word
# also pays for the title's trigrams between the two halves ("friren" → 5/10).
# Partial-word noise lands at exactly 3/5 ("jojo" → Evangelion), so 0.61 keeps it
# out and admits end-of-word typos. It cannot be written `> 0.6`: word_similarity
# returns float4, and 0.6f promotes to 0.6000000238. Mid-word typos land among the
# noise, hence the 0.5 fallback. The strict one also gates the literal-first
# searches' typo retry (`literal_matches`). The calibration study is in
# compound-docs/2026-10-07-v0.16.0-search-rework.md — re-measure every search before
# moving either.
TITLE_MATCH_THRESHOLDS = (0.61, 0.5)


def _escape_like(text: str) -> str:
    """Escape SQL LIKE wildcards so user-supplied query characters match
    literally. We use `\\` as the escape character (matching the
    `escape="\\"` passed to `ilike`)."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _title_variants(model: type[Anime] | type[Media]) -> tuple:
    """Every title a row goes by: romaji, English, Japanese, and the synonyms
    (`other_names`, a JSONB list) as one JSON string, so a single ilike,
    word_similarity or regex covers every synonym without unnesting the list. The
    embeddings' twins are `media_search_service.media_title_texts` and
    `anime_search_service.anime_title_texts`."""
    return (model.title, model.name_eng, model.name_jap, cast(model.other_names, Text))


def title_match_score(query: str, model: type[Anime] | type[Media]):
    """How well `query` matches the best of `model`'s `_title_variants`.

    A substring hit scores `1 + similarity`, a fuzzy one its `word_similarity`
    (< 1 unless every query trigram is present), so a substring hit outranks any
    fuzzy hit, and among substring hits an exact title outranks a longer one that
    merely contains it. NULL variants drop out of GREATEST.

    There is no trigram index, so every variant is scored on every row and the cost
    grows linearly with the catalogue — the measured figure is in
    compound-docs/2026-10-07-v0.16.0-search-rework.md. A GIN `gin_trgm_ops` index
    plus a `%>` candidate pre-filter is the upgrade when that starts to matter."""
    pattern = f"%{_escape_like(query)}%"
    return func.greatest(*(
        case(
            (col.ilike(pattern, escape="\\"), 1 + func.similarity(query, col)),
            # Argument order matters: the short query first, the long title second.
            else_=func.word_similarity(query, col),
        )
        for col in _title_variants(model)
    ))


def title_match_passes(stmt, title_match, *, having: bool = False) -> list:
    """`stmt` restricted to each of `TITLE_MATCH_THRESHOLDS`, strictest first, for
    `fetch_search_results`. `having` for a grouped statement whose match is an
    aggregate."""
    restrict = stmt.having if having else stmt.where
    return [restrict(title_match >= threshold) for threshold in TITLE_MATCH_THRESHOLDS]


# How far below the searched population's mean distance to the query a semantic hit
# must sit (`description_cutoff`, `note_cutoff`); why relative is in
# docs/features/search.md. Specific to the embedding model — re-measure on a model change
# (`.claude/skills/remeasure-embeddings`); the current model's run is in
# compound-docs/2026-10-30-v0.16.5-galaxy.md.
SEMANTIC_MARGIN = 0.06


def _description_distance(query_embedding):
    """Cosine distance from the query to the description embedding; NULL for a media
    without a description, which is never a semantic hit (docs/features/search.md)."""
    return case((Media.description != "", MediaSearch.description_embedding.cosine_distance(query_embedding)))


def description_cutoff(query_embedding):
    """The largest distance a semantic hit may have: the mean distance to the query
    over the whole, unfiltered catalogue, less `SEMANTIC_MARGIN`. Its explicit FROM
    keeps SQLAlchemy from correlating it with the outer row, which would make the mean
    that row's own distance."""
    mean = (
        select(func.avg(_description_distance(query_embedding)))
        .select_from(MediaSearch)
        .join(Media, Media.id == MediaSearch.media_id)
        .scalar_subquery()
    )
    return mean - SEMANTIC_MARGIN


def literal_matches(query: str, text) -> list:
    """The literal tier's tests over `text`, strict then fuzzy: every word of the
    query starts a word of it (a prefix, never an infix), or reaches the strict title
    threshold in `word_similarity`. Words are `\\w+` runs, so `\\m` + word needs no
    regex escaping; a query without any has no literal tier. Its stand-in is cast,
    because the tests also order: Postgres refuses a bare `false` in ORDER BY as a
    non-integer constant."""
    words = re.findall(r"\w+", query)
    if not words:
        return [cast(false(), Boolean)]
    return [
        and_(*(text.regexp_match(rf"\m{word}", flags="i") for word in words)),
        and_(*(func.word_similarity(word, text) >= TITLE_MATCH_THRESHOLDS[0] for word in words)),
    ]


def match_passes(stmt, literals: list, distance, cutoff, *, having: bool, aggregate) -> list:
    """Literal-first search, one pass per literal test for `fetch_search_results`:
    literal hits first, then semantic hits down to `cutoff`, each nearest first.

    `having` for the anime grain's grouped statement: `bool_or` over the literal
    tests, `aggregate` over the distance."""
    pk, restrict = Media.id, stmt.where
    if having:
        distance, pk, restrict = aggregate(distance), Anime.id, stmt.having
        literals = [func.bool_or(literal) for literal in literals]
    return [
        restrict(or_(literal, distance <= cutoff)).order_by(literal.desc(), distance, pk)
        for literal in literals
    ]


def description_text():
    """The text a media's description embedding encodes: its titles and description."""
    return func.concat_ws(" ", *_title_variants(Media), Media.description)


def description_passes(stmt, query: str, query_embedding, *, having: bool = False) -> list:
    """Description search through `match_passes`, over `description_text()`. Outer
    join, so a media without an embedding can still be a literal hit. The anime grain
    averages its media's distances; why is in docs/features/search.md."""
    return match_passes(
        stmt.outerjoin(MediaSearch, MediaSearch.media_id == Media.id),
        literal_matches(query, description_text()),
        _description_distance(query_embedding),
        description_cutoff(query_embedding),
        having=having, aggregate=func.avg,
    )


# Sortable season key: `year * 10 + rank`, so (2026, Fall) > (2026, Summer) and
# (2027, Winter) > both with one integer comparison. NULL without a season, a bare year
# included: docs/features/readiness.md, "A year alone holds nothing back".
#
# Explicit WHEN comparisons, not the `case(mapping, value=...)` shorthand —
# rules/database.md.
SEASON_KEY = Media.anime_season_year * 10 + case(
    *((Media.anime_season_name == season, rank) for season, rank in SEASON_ORDER.items())
)

# `SEASON_KEY` with a bare year kept, after that year's seasons: what every SQL ordering by
# season reads. The SQL twin of `filter_service.chronological_media_key`'s first two components.
TIMELINE_KEY = func.coalesce(SEASON_KEY, Media.anime_season_year * 10 + YEAR_ONLY_RANK)

# The day a media ended as far as MAL dates it: docs/features/search.md#sorting. NULL where MAL gives
# the end only as a year, since the premiere would then contradict it.
FINISHED_ON = case((Media.aired_to_year.is_(None), func.coalesce(Media.aired_to, Media.aired_from)))

# The year it ended in where `FINISHED_ON` has no day for it. Over several media, count it only as that
# section does: past the year of their latest date.
FINISHED_IN = case((FINISHED_ON.is_(None), func.coalesce(Media.aired_to_year, Media.anime_season_year)))

# Where the release sort puts an announcement that has no year yet: after every real
# season, since `check_season_year_4_digits` caps the year at 2200.
TBA_SEASON_KEY = 99_999


def _season_start(key):
    """The first day of the season a `TIMELINE_KEY` names, read off its `year * 10 + rank`
    (Winter 1 → January, Fall 4 → October); a bare year's last day, the last date there is for
    TBA, NULL for NULL. The SQL twin of `recommender_compute._start_day`'s season branch."""
    first_day = func.make_date(key // 10, key % 10 * 3 - 2, 1, type_=Date)
    return case(
        (key == TBA_SEASON_KEY, date.max),
        (key % 10 == YEAR_ONLY_RANK, _year_end(key // 10)),
        else_=first_day,
    )


def _year_end(year):
    """December 31st: where a sort by date places what MAL gives only a year for."""
    return func.make_date(year, 12, 31, type_=Date)


def _announced_keys() -> tuple:
    """An anime's announcement for every key on the season timeline: its closest announced
    main-story season, else TBA when it is announced only undated."""
    return (
        func.min(TIMELINE_KEY).filter(ANNOUNCED_MAIN_STORY),
        func.max(case((ANNOUNCED_MAIN_STORY & Media.anime_season_year.is_(None), TBA_SEASON_KEY))),
    )


def _release_key(*, having: bool):
    """The release sort's key, per media or, with `having`, per anime: the timeline in
    docs/features/search.md#sorting."""
    unaired = Media.airing_status == AIRING_STATUS_NOT_YET_AIRED
    if not having:
        return func.coalesce(TIMELINE_KEY, case((unaired, TBA_SEASON_KEY)))
    return func.coalesce(*_announced_keys(), func.max(TIMELINE_KEY).filter(MAIN_STORY & ~unaired))


def season_label(key: int | None) -> str | None:
    """A `TIMELINE_KEY` as the `anime_season` value it encodes, or "TBA"."""
    if key is None:
        return None
    if key == TBA_SEASON_KEY:
        return "TBA"
    year, rank = divmod(key, 10)
    return season_filter(None if rank == YEAR_ONLY_RANK else SEASONS_IN_ORDER[rank - 1], year)


class _AiredParts(NamedTuple):
    """What the latest-aired sort reads off a media or an anime's main story:
    docs/features/search.md#sorting. Every reader takes them in `_aired_key`'s precedence."""
    dated: Any  # the date it sits at of its own: the later of its last finish and the finale
    year: Any  # the year alone of that finish, where MAL gives no more: `dated` then only stands for it
    finale: Any  # the finale MAL dates for what airs now
    airing: Any  # whether anything airs now
    announced: Any  # where its announcement sits on the season timeline: a `TIMELINE_KEY`, TBA included


def _aired_parts(*, having: bool) -> _AiredParts:
    """`_AiredParts` per media or, with `having`, per anime over its main story. `greatest`
    skips a NULL, so `dated` is NULL only with neither a finish nor a finale."""
    finished = Media.airing_status == AIRING_STATUS_FINISHED_AIRING
    airing = Media.airing_status == AIRING_STATUS_CURRENTLY_AIRING
    # (last finish, the last year of those without a date, finale, airing, announced) at either grain.
    grain: tuple[Any, Any, Any, Any, Any]
    if not having:
        unaired = Media.airing_status == AIRING_STATUS_NOT_YET_AIRED
        grain = (
            case((finished, FINISHED_ON)), case((finished, FINISHED_IN)), case((airing, Media.aired_to)), airing,
            case((unaired, _release_key(having=False))),
        )
    else:
        grain = (
            func.max(FINISHED_ON).filter(MAIN_STORY & finished),
            func.max(FINISHED_IN).filter(MAIN_STORY & finished),
            func.max(Media.aired_to).filter(MAIN_STORY & airing),
            func.bool_or(MAIN_STORY & airing),
            func.coalesce(*_announced_keys()),
        )
    last_finish, last_year, finale, airs, announced = grain
    known = func.greatest(last_finish, finale, type_=Date)
    # A year alone stands at its end, capped at today: a finish in the running year is no later than that.
    by_year = last_year > func.coalesce(func.extract("year", known), 0)
    year = case((by_year, last_year))
    dated = case((by_year, func.least(_year_end(last_year), utc_today(), type_=Date)), else_=known)
    return _AiredParts(dated, year, finale, airs, announced)


def _aired_key(*, having: bool):
    """The latest-aired sort's key, per media or, with `having`, per anime: one date over
    `_aired_parts`, docs/features/search.md#sorting."""
    parts = _aired_parts(having=having)
    return func.coalesce(parts.dated, case((parts.airing, utc_today())), _season_start(parts.announced))


def _announced_key(*, having: bool):
    """The newest-announcement sort's key, per media or, with `having`, per anime:
    docs/features/search.md#sorting."""
    if not having:
        return case((ANNOUNCED_MAIN_STORY, Media.created_at))
    return func.max(Media.created_at).filter(ANNOUNCED_MAIN_STORY)


def _announced_type(*, having: bool):
    """The media type of the announcement `_announced_key` dates: the newest-added one."""
    if not having:
        return case((ANNOUNCED_MAIN_STORY, Media.media_type))
    newest_first = aggregate_order_by(Media.media_type, Media.created_at.desc(), Media.id.desc())
    return func.array_agg(newest_first).filter(ANNOUNCED_MAIN_STORY)[1]


def display_title(model: type[Anime] | type[Media], name_language: NameLanguage):
    """The title a card shows: the SQL twin of the frontend's `resolveTitle`, so the
    title sort orders what the card displays."""
    preferred = {NameLanguage.english: model.name_eng, NameLanguage.japanese: model.name_jap}.get(name_language)
    return model.title if preferred is None else func.coalesce(func.nullif(preferred, ""), model.title)


def utc_today() -> date:
    """Today in UTC; a function so a test can move it."""
    return datetime.now(UTC).date()



def ranked_by(sort: SortKey, query: str) -> SortKey:
    """What a search is ordered by, for the ORDER BY and the value a card shows alike:
    docs/features/search.md#sorting. RELEVANCE comes back only with a query, meaning its
    own match order."""
    return SortKey.TOP_RATED if sort == SortKey.RELEVANCE and not query else sort


def sort_key(sort: SortKey, name_language: NameLanguage, *, having: bool = False, personal=None) -> Any:
    """The value `sort` orders a row by, as `sort_order` reads it: NULL where the row has no
    value for the sort, which is what `sort_order` puts last."""
    model: type[Anime] | type[Media] = Anime if having else Media
    if having:
        score, votes = weighted_mean_score_expr(), weighted_mean_votes_expr()
    else:
        score, votes = Media.score, Media.scored_by
    match sort:
        case SortKey.SCORE:
            return score
        case SortKey.POPULARITY:
            return votes
        case SortKey.ADDED:
            return model.created_at
        case SortKey.RELEASE:
            return _release_key(having=having)
        case SortKey.AIRED:
            return _aired_key(having=having)
        case SortKey.ANNOUNCED:
            return _announced_key(having=having)
        case SortKey.TITLE:
            return display_title(model, name_language)
        case SortKey.RANDOM:
            return func.md5(cast(model.uuid, Text) + utc_today().isoformat())
        case SortKey.YOUR_RATING | SortKey.FOR_YOU:
            assert personal is not None
            return personal
        case SortKey.TOP_RATED:
            return weighted_score_expr(score, votes)
    raise ValueError(f"{sort} orders by its query's own match, no value of the row's")


def sort_order(
    sort: SortKey, sort_dir: SortDir | None, name_language: NameLanguage, *, query: str,
    having: bool = False, personal=None, tiebreak: tuple = (),
) -> list | None:
    """ORDER BY for `sort` over Media rows, or over the anime grain's grouped rows with
    `having` (aggregates and Anime columns only, both valid under its GROUP BY).

    The key comes first, NULLS LAST in either direction, so an unscored or unseasoned
    row never leads an ascending list. Ties go to the weighted score, then to the PK in
    the sort's direction. That makes newest-first end `created_at DESC, …, id DESC`, as
    `recency_order` would. It doesn't go through that helper, which would put the PK
    straight after the timestamp: rows added in one transaction share `created_at`, and
    among them the better one should lead.

    RELEVANCE with a query returns None, so each pass keeps its own match order.

    The personal sorts order by `personal`, the key the DAO that joins the caller's own rows
    passes (docs/features/search.md, Personal filters and sort), and break its ties by
    `tiebreak` first. Latest aired breaks its ties by whether the row sits at a date of its own
    (a finish or a finale), so a day's finales and the seasons airing undated, which sit at
    today, form two blocks rather than interleaving by score: newest first, the dated rows
    lead."""
    ranked = ranked_by(sort, query)
    if ranked == SortKey.RELEVANCE:
        return None
    if sort in UNDIRECTED_SORTS:
        sort_dir = None
    sort = ranked
    model: type[Anime] | type[Media] = Anime if having else Media
    key = sort_key(sort, name_language, having=having, personal=personal)
    weighted = sort_key(SortKey.TOP_RATED, name_language, having=having)
    ascending = sort_dir == SortDir.ASC if sort_dir else sort in ASCENDING_SORTS
    direction = asc if ascending else desc
    if sort == SortKey.AIRED:
        tiebreak = (direction(_aired_parts(having=having).dated.isnot(None)), *tiebreak)
    return [direction(key).nulls_last(), *tiebreak, weighted.desc().nulls_last(), direction(model.id)]


def per_owner(*columns, ids: list[int], per_anime: bool):
    """`(id, *columns)` for each of `ids` — an anime over its media, grouped, or a media
    alone: the shape every value read over a page of hits takes."""
    owner = Media.anime_id if per_anime else Media.id
    stmt = select(owner, *columns).select_from(Media).where(owner.in_(ids))
    return stmt.group_by(owner) if per_anime else stmt


async def announcements_by_id(
    db: AsyncSession, ids: list[int], *, per_anime: bool,
) -> dict[int, tuple[datetime | None, MediaType | None]]:
    """Each of `ids`' newest-announcement key and the type of the announcement it dates."""
    stmt = per_owner(_announced_key(having=per_anime), _announced_type(having=per_anime), ids=ids, per_anime=per_anime)
    return {id_: (at, kind) for id_, at, kind in (await db.execute(stmt)).tuples().all()}


async def release_season_by_id(db: AsyncSession, ids: list[int], *, per_anime: bool) -> dict[int, str | None]:
    """The season each of `ids` sits at under the release sort."""
    stmt = per_owner(_release_key(having=per_anime), ids=ids, per_anime=per_anime)
    return {id_: season_label(key) for id_, key in (await db.execute(stmt)).tuples().all()}


async def aired_by_id(
    db: AsyncSession, ids: list[int], *, per_anime: bool,
) -> dict[int, SortValueFields]:
    """Each of `ids`' place under the latest-aired sort: `_aired_key`'s precedence, saying which
    part won. Its date is the key's own `dated`, so the place shown is the one ordered by, or
    the year alone where the date only stands for one. A tie of the finale with the last finish reads as
    airing: the date is the same either way, and that season still airs."""
    def place(dated, year, finale, airing, key) -> SortValueFields:
        if year:
            return SortValueFields(finale_year=year, airing_now=False)
        if dated:
            return SortValueFields(finale_on=dated, airing_now=dated == finale)
        if airing:
            return SortValueFields(airing_now=True)
        return SortValueFields(sort_season=season_label(key), airing_now=False)

    stmt = per_owner(*_aired_parts(having=per_anime), ids=ids, per_anime=per_anime)
    return {id_: place(*row) for id_, *row in (await db.execute(stmt)).tuples().all()}


async def fetch_search_results(db: AsyncSession, *passes, order: list | None = None) -> list:
    """Every row's first column from the first of `passes` that returns any — the
    strict statement, then looser ones only while nothing has matched.

    `order`, a `sort_order` when given, replaces each pass's own: the passes decide which rows
    match, the sort only their order. Hence a retry rather than one query at the
    loosest test trimmed afterwards — the trim is only correct while the match is the
    primary sort key."""
    rows: list = []
    for stmt in passes:
        if order:
            stmt = stmt.order_by(None).order_by(*order)
        rows = list((await db.execute(stmt)).scalars().all())
        if rows:
            break
    return rows
