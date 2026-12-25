from pydantic import BaseModel, Field

from app.schemas.media_schema import MediaUnconnected


class SearchResultDB(BaseModel):
    # The anchor first: the anime is created from it.
    unconnected_media_list: list[MediaUnconnected]
    # Per-anime MAL relation edges as (source_mal_id, target_mal_id,
    # normalized_relation). save_service projects per-source for the
    # MediaRelationEdges sidecar; the merge / backfill paths read the
    # sidecar back when re-classifying.
    edges: list[tuple[int, int, str]]
    # Disjoint substance-passing franchises detected by
    # `find_disjoint_franchises` on the classified graph — empty in the
    # clean case. save_service inserts a SplitCandidate row after the
    # new Anime lands if this is non-empty, so admin can review and
    # split. See app/services/relation_classifier.py.
    disjoint_franchises: list[dict] = Field(default_factory=list)


class AttachToExistingAction(BaseModel):
    """A BFS graph that has no `main` relation but cross-links to exactly
    one existing anime in the catalog (typical case: seasonal sweep
    surfaces a side-story whose parent show is already in the DB).
    The caller looks up the parent Anime by `target_mal_id` (one of its
    existing Media mal_ids) and feeds `related_anime_graph` + `all_info`
    straight into `attach_search_result_to_anime`, the same primitive
    the 7c relations probe uses."""
    target_mal_id: int
    related_anime_graph: dict
    all_info: dict
    edges: list[tuple[int, int, str]] = Field(default_factory=list)


class SearchResultDBExtended(BaseModel):
    search_result_db_list: list[SearchResultDB]
    unwanted_media: set[tuple[int, str, str]]
    attach_actions: list[AttachToExistingAction] = Field(default_factory=list)
