"""Two writes by one user at the same moment end as if one had followed the other: the second
waits on `UserDAO.lock`, then reads what the first committed.

`db_session` is one transaction, so it can't show this. The rows here are committed, each write
runs on a connection of its own, and the fixture deletes them again."""

import asyncio
import itertools
from typing import NamedTuple
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from sqlalchemy import delete, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import async_session_maker
from app.daos.rating_dao import RatingDAO
from app.daos.tag_dao import TagDAO
from app.daos.user_dao import UserDAO
from app.daos.watch_event_dao import WatchEventDAO
from app.daos.watchlist_dao import WatchlistDAO
from app.exceptions import (
    CouldNotValidateCredentialsError,
    DuplicateTagNameError,
    RatingNotFoundError,
    RewatchNotAllowedError,
    TagLimitError,
    TagNotFoundError,
)
from app.models.anime import Anime
from app.models.media import Media
from app.models.ratings import WatchStatus
from app.models.tag import Tag
from app.models.user_settings import UserSettings
from app.models.users import Users
from app.schemas.rating_schema import RatingBulkCreate, RatingCreate
from app.schemas.tag_schema import TagCreate, TagUpdate
from app.schemas.watchlist_schema import WatchlistBulkCreate, WatchlistCreate
from app.seeders import embedding_backfiller
from app.services import (
    auth_service,
    rating_service,
    recommender_service,
    spoiler_service,
    tag_service,
    watchlist_service,
)
from app.services.vector_embedding_service import (
    cosine_similarity,
    generate_embedding,
)
from tests import ON_DEV_DB
from tests._helpers import make_user, media_kwargs


class Shelf(NamedTuple):
    """A user and an anime of three main media, in story order."""
    user_id: int
    anime_id: int
    media_ids: list[int]
    media_uuids: list[UUID]


@pytest.fixture
async def shelf():
    if ON_DEV_DB:
        pytest.skip("commits rows; the suite's own database runs it")
    async with async_session_maker() as s:
        user = await make_user(s, "concurrent-user")
        s.add(UserSettings(user_id=user.id))
        anime = Anime(mal_id=-93000, title="A-concurrent")
        s.add(anime)
        await s.flush()
        media = [Media(**media_kwargs(anime.id, mal_id)) for mal_id in (-93003, -93002, -93001)]
        s.add_all(media)
        await s.commit()
    yield Shelf(user.id, anime.id, [m.id for m in media], [m.uuid for m in media])
    async with async_session_maker() as s:
        await s.execute(delete(Users).where(Users.id == user.id))
        await s.execute(delete(Anime).where(Anime.id == anime.id))
        await s.commit()


async def _run(write, *args):
    """One service call on its own session, as a request makes it."""
    async with async_session_maker() as s:
        return await write(s, *args)


def _save(shelf, note, *, media=0, status=WatchStatus.completed):
    data = RatingCreate(rating=7, note=note, watch_status=status)
    return _run(rating_service.upsert_rating, shelf.user_id, shelf.media_uuids[media], data)


async def _bulk_save(shelf, note):
    data = RatingBulkCreate(rating=7, note=note, media_uuids=shelf.media_uuids[:1])
    return (await _run(rating_service.bulk_upsert_ratings, shelf.user_id, data))[0]


def _delete(shelf, rating_uuid):
    return _run(rating_service.delete_rating, shelf.user_id, rating_uuid)


def _bulk_delete(shelf, _):
    return _run(rating_service.bulk_delete_ratings, shelf.user_id, shelf.media_uuids[:1])


def _rewatch(shelf, rating_uuid):
    return _run(rating_service.log_rewatch, shelf.user_id, rating_uuid)


async def _refused(write, error):
    with pytest.raises(error):
        await write


async def _done_or_waiting(task):
    """Until the write has finished or Postgres has it waiting for a lock."""
    waiting = text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'")
    while not task.done():
        # A session per look: the view stays as first read for the rest of a transaction.
        async with async_session_maker() as s:
            if await s.scalar(waiting):
                return
        await asyncio.sleep(0.01)


@pytest.fixture
def race(monkeypatch):
    """`race(first, second, owner, name)`: `first` stops just before it calls `owner.name` (its
    first call with arguments `when` accepts), `second` gets as far as it can, then `first` goes on."""
    async def _race(first, second, owner, name, when=lambda *_, **__: True):
        original = getattr(owner, name)
        reached, go = asyncio.Event(), asyncio.Event()

        async def stop_once(*args, **kwargs):
            if not reached.is_set() and when(*args, **kwargs):
                reached.set()
                await go.wait()
            return await original(*args, **kwargs)

        monkeypatch.setattr(owner, name, stop_once)
        async with asyncio.timeout(30), asyncio.TaskGroup() as tasks:
            one = tasks.create_task(first)
            await reached.wait()
            two = tasks.create_task(second)
            await _done_or_waiting(two)
            go.set()
        return one.result(), two.result()
    return _race


async def _ratings(shelf):
    """Each rating's note, and its note's embedding."""
    ratings = await _run(RatingDAO().get_all_by_user, shelf.user_id)
    return [(r.note, r.rating_search and r.rating_search.note_embedding) for r in ratings]


async def _log(shelf):
    return [event.status for event in await _run(WatchEventDAO().log, shelf.user_id)]


async def _visible(shelf):
    return await _run(spoiler_service.get_visible_media_ids, shelf.user_id)


async def _assert_rated(shelf, note):
    """One rating, holding `note` and its vector."""
    [(stored, embedding)] = await _ratings(shelf)
    assert stored == note
    if note is None:
        assert embedding is None
    else:
        assert cosine_similarity(embedding, await generate_embedding(note)) >= embedding_backfiller.SAME_VECTOR


@pytest.mark.parametrize(("first", "second"), [(_save, _save), (_save, _bulk_save)])
@pytest.mark.parametrize(("before", "after"), [
    ([], "second"), ([None], "second"), (["noted"], None),
], ids=["unrated", "no_note_yet", "note_cleared"])
async def test_the_second_of_two_saves_wins(shelf, race, first, second, before, after):
    for note in before:
        await _save(shelf, note)
    await race(first(shelf, "first"), second(shelf, after), rating_service, "_upsert_single_rating")
    await _assert_rated(shelf, after)


@pytest.mark.parametrize("remove", [_delete, _bulk_delete])
async def test_a_delete_during_a_save_leaves_no_rating(shelf, race, remove):
    rating = await _save(shelf, None)
    await race(_save(shelf, "first"), remove(shelf, rating.uuid), rating_service, "_upsert_single_rating")
    assert (await _ratings(shelf), await _log(shelf)) == ([], [])


@pytest.mark.parametrize("save", [_save, _bulk_save])
async def test_a_save_still_answers_when_a_delete_follows_at_once(shelf, race, save):
    rating = await _save(shelf, None)
    saved, _ = await race(
        save(shelf, "first"), _delete(shelf, rating.uuid), WatchEventDAO, "counts_for_user_media_ids")
    assert (saved.note, saved.watched_count) == ("first", 1)
    assert await _ratings(shelf) == []


async def test_a_delete_during_a_rewatch_leaves_no_rating(shelf, race):
    rating = await _save(shelf, None)
    await race(_rewatch(shelf, rating.uuid), _delete(shelf, rating.uuid), WatchEventDAO, "append_rewatch")
    assert (await _ratings(shelf), await _log(shelf)) == ([], [])


async def test_a_rewatch_still_counts_when_a_delete_follows_at_once(shelf, race):
    rating = await _save(shelf, None)
    logged, _ = await race(
        _rewatch(shelf, rating.uuid), _delete(shelf, rating.uuid), WatchEventDAO, "counts_for_user_media_ids")
    assert logged.watched_count == 2


async def test_a_downgrade_during_a_rewatch_leaves_no_completion(shelf, race):
    rating = await _save(shelf, None)
    downgrade = _save(shelf, None, status=WatchStatus.on_hold)
    await race(_rewatch(shelf, rating.uuid), downgrade, WatchEventDAO, "append_rewatch")
    assert await _log(shelf) == [WatchStatus.on_hold]


async def test_a_rewatch_during_a_downgrade_is_refused(shelf, race):
    rating = await _save(shelf, None)
    rewatch = _refused(_rewatch(shelf, rating.uuid), RewatchNotAllowedError)
    await race(_save(shelf, None, status=WatchStatus.on_hold), rewatch, rating_service, "_upsert_single_rating")
    assert await _log(shelf) == [WatchStatus.on_hold]


async def test_choosing_a_rating_being_deleted_as_the_history_start_is_refused(shelf, race):
    rating = await _save(shelf, None)
    choose = _run(recommender_service.choose_history_start, shelf.user_id, rating.uuid)
    await race(
        _delete(shelf, rating.uuid), _refused(choose, RatingNotFoundError),
        rating_service, "recompute_visibility",
    )


async def test_two_media_of_one_anime_both_move_the_spoiler_frontier(shelf, race):
    await race(_save(shelf, None, media=0), _save(shelf, None, media=1), spoiler_service, "_replace_user_visible_media")
    assert await _visible(shelf) == set(shelf.media_ids)


async def test_a_save_during_a_catalogue_refresh_keeps_its_spoiler_frontier(shelf, race):
    refresh = _run(spoiler_service.refresh_spoiler_cache_for_anime_ids, [shelf.anime_id])
    await race(
        refresh, _save(shelf, None), spoiler_service, "_replace_user_visible_media",
        when=lambda _, user_id, *__: user_id == shelf.user_id,  # the refresh takes each user in turn
    )
    assert await _visible(shelf) == set(shelf.media_ids[:2])


async def test_a_catalogue_refresh_during_a_save_reads_the_new_rating(shelf, race):
    """Catches a lock taken after the ratings are read; a missing one is caught by
    `test_a_save_during_a_catalogue_refresh_keeps_its_spoiler_frontier`."""
    refresh = _run(spoiler_service.refresh_spoiler_cache_for_anime_ids, [shelf.anime_id])
    await race(_save(shelf, None), refresh, spoiler_service, "_replace_user_visible_media")
    assert await _visible(shelf) == set(shelf.media_ids[:2])


async def test_an_older_catalogue_refresh_does_not_undo_a_newer_one(shelf, race):
    last = shelf.media_ids[-1]

    async def move_the_last_to_the_front(db):
        await db.execute(update(Media).where(Media.id == last).values(anime_season_year=2020))
        await db.commit()
        await spoiler_service.refresh_spoiler_cache_for_anime_ids(db, [shelf.anime_id])

    older = _run(spoiler_service.refresh_spoiler_cache_for_anime_ids, [shelf.anime_id])
    await race(
        older, _run(move_the_last_to_the_front), spoiler_service.user_dao, "lock",
        when=lambda _, user_id: user_id == shelf.user_id,
    )
    assert await _visible(shelf) == {last}


async def test_a_note_saved_during_its_reembed_keeps_its_own_vector(shelf, race):
    await _save(shelf, "noted")
    reembed = _run(embedding_backfiller.reembed_all_embeddings)
    await race(reembed, _save(shelf, "second"), embedding_backfiller, "regenerate_rating_embedding")
    await _assert_rated(shelf, "second")


async def test_a_reembed_during_a_save_encodes_the_new_note(shelf, race):
    await _save(shelf, "noted")
    reembed = _run(embedding_backfiller.reembed_all_embeddings)
    await race(_save(shelf, "second"), reembed, rating_service, "_upsert_single_rating")
    await _assert_rated(shelf, "second")


async def test_a_reembed_lets_go_of_each_rating_before_the_next(shelf, race):
    for media in (0, 1):
        await _save(shelf, "noted", media=media)

    async def search_rows():
        # The pass replaces a rating's row, so a new uuid here is a committed re-embed.
        return {r.rating_search.uuid for r in await _run(RatingDAO().get_all_by_user, shelf.user_id)}

    before = await search_rows()
    turn = itertools.count(1)
    _, during = await race(
        _run(embedding_backfiller.reembed_all_embeddings), search_rows(),
        embedding_backfiller, "regenerate_rating_embedding", when=lambda *_, **__: next(turn) == 2,
    )
    assert len(during - before) == 1


@pytest.fixture
def delete_account(shelf, monkeypatch):
    """The user deleting their account: the user after it, None once gone."""
    monkeypatch.setattr(auth_service, "_verify_password", AsyncMock(return_value=True))

    async def delete_(db):
        await auth_service.delete_account(await db.get(Users, shelf.user_id), "x", db)
        return await db.get(Users, shelf.user_id)

    return lambda: _run(delete_)


async def test_an_account_deletion_during_a_save_waits_for_it(shelf, race, delete_account):
    await _save(shelf, None)
    _, user = await race(_save(shelf, "first"), delete_account(), rating_service, "_upsert_single_rating")
    assert user is None


async def test_a_save_during_an_account_deletion_is_refused(shelf, race, delete_account):
    save = _refused(_save(shelf, None), CouldNotValidateCredentialsError)
    await race(delete_account(), save, auth_service.user_dao, "delete")


async def test_a_reembed_goes_on_past_an_account_being_deleted(shelf, race, delete_account):
    await _save(shelf, "noted")
    reembed = _run(embedding_backfiller.reembed_all_embeddings)
    await race(delete_account(), reembed, auth_service.user_dao, "delete")


async def _add_ranking_state(shelf):
    """The ranking's state row, as an earlier ranking leaves it."""
    async with async_session_maker() as s:
        await recommender_service.recommendation_dao.lock(s, shelf.user_id)
        await s.commit()


@pytest.mark.parametrize("ranked", [False, True], ids=["never_ranked", "ranked"])
async def test_a_ranking_read_during_an_account_deletion_is_refused(shelf, race, delete_account, ranked):
    """Never ranked, the read waits to insert the state row; ranked, to lock it."""
    if ranked:
        await _add_ranking_state(shelf)
    read = _refused(_run(recommender_service.ensure_fresh, shelf.user_id), CouldNotValidateCredentialsError)
    await race(delete_account(), read, auth_service.user_dao, "delete")


async def test_an_account_deletion_during_a_ranking_recompute_waits_for_it(shelf, race, delete_account):
    """A state row this recompute inserted would itself hold the user, and the deletion would wait
    without the lock."""
    await _add_ranking_state(shelf)

    async def recompute(db):
        await recommender_service.refresh(db, shelf.user_id, await recommender_service.load_catalogue(db))

    _, user = await race(_run(recompute), delete_account(), recommender_service.recommendation_dao, "replace")
    assert user is None


async def test_the_lock_lets_an_insert_naming_the_user_through(shelf):
    async with async_session_maker() as writer, async_session_maker() as other:
        await UserDAO().lock(writer, shelf.user_id)
        await other.execute(text("SET LOCAL lock_timeout = '2s'"))
        other.add(Tag(user_id=shelf.user_id, name="other", color="#000000"))
        await other.flush()


def _create_list(shelf, name):
    return _run(tag_service.create_tag, shelf.user_id, TagCreate(name=name, color="#000000"))


def _rename_list(shelf, tag_uuid, name):
    return _run(tag_service.update_tag, shelf.user_id, tag_uuid, TagUpdate(name=name))


@pytest.fixture
async def films(shelf):
    """A list of the user's own."""
    return (await _create_list(shelf, "Films")).uuid


def _file(shelf, tag_uuid, note):
    data = WatchlistCreate(tag_uuid=tag_uuid, note=note)
    return _run(watchlist_service.upsert_watchlist, shelf.user_id, shelf.media_uuids[0], data)


async def _bulk_file(shelf, tag_uuid, note):
    data = WatchlistBulkCreate(tag_uuid=tag_uuid, note=note, media_uuids=shelf.media_uuids[:1])
    return (await _run(watchlist_service.bulk_upsert_watchlist, shelf.user_id, data))[0]


def _unfile(shelf, _):
    return _run(watchlist_service.delete_watchlist, shelf.user_id, shelf.media_uuids[0])


def _bulk_unfile(shelf, _):
    return _run(watchlist_service.bulk_delete_watchlist, shelf.user_id, shelf.media_uuids[:1])


def _empty_list(shelf, tag_uuid):
    return _run(tag_service.empty_tag, shelf.user_id, tag_uuid)


def _delete_list(shelf, tag_uuid):
    return _run(tag_service.delete_tag, shelf.user_id, tag_uuid, False)


async def _entries(shelf):
    return [item.note for item in await _run(watchlist_service.get_watchlist_items, shelf.user_id)]


# Each save with the read that builds its answer, after the one it decides on.
WATCHLIST_SAVES = [(_file, "get_by_uuid_and_user"), (_bulk_file, "get_by_uuids_and_user")]


@pytest.mark.parametrize(("save", "reread"), WATCHLIST_SAVES)
async def test_the_second_of_two_watchlist_saves_wins(shelf, films, race, save, reread):
    await race(save(shelf, films, "first"), save(shelf, films, "second"), WatchlistDAO, reread)
    assert await _entries(shelf) == ["second"]


@pytest.mark.parametrize(("save", "reread"), WATCHLIST_SAVES)
async def test_a_watchlist_save_still_answers_when_a_removal_follows_at_once(shelf, films, race, save, reread):
    saved, _ = await race(save(shelf, films, "first"), _unfile(shelf, films), WatchlistDAO, reread)
    assert (saved.note, await _entries(shelf)) == ("first", [])


@pytest.mark.parametrize("remove", [_unfile, _bulk_unfile, _empty_list, _delete_list])
async def test_a_removal_during_a_watchlist_save_leaves_no_entry(shelf, films, race, remove):
    await _file(shelf, films, None)
    await race(_file(shelf, films, "first"), remove(shelf, films), WatchlistDAO, "get_by_uuid_and_user")
    assert await _entries(shelf) == []


@pytest.mark.parametrize("write", [_file, _bulk_file, _rename_list])
async def test_a_write_to_a_list_being_deleted_is_refused(shelf, films, race, write):
    second = _refused(write(shelf, films, "New"), TagNotFoundError)
    await race(_delete_list(shelf, films), second, WatchlistDAO, "delete_all_by_user_and_tag_id")


@pytest.mark.parametrize("rename", [False, True], ids=["create", "rename"])
async def test_a_list_name_is_taken_once(shelf, films, race, rename):
    second = _rename_list(shelf, films, "New") if rename else _create_list(shelf, "New")
    await race(_create_list(shelf, "New"), _refused(second, DuplicateTagNameError), TagDAO, "create")


async def test_the_list_limit_holds_for_two_creates(shelf, race, monkeypatch):
    monkeypatch.setattr(tag_service, "TAGS_PER_USER_LIMIT", 1)
    await race(_create_list(shelf, "New"), _refused(_create_list(shelf, "Newer"), TagLimitError), TagDAO, "create")


async def test_a_rename_still_answers_when_the_list_goes_at_once(shelf, films, race):
    renamed, _ = await race(_rename_list(shelf, films, "New"), _delete_list(shelf, films), AsyncSession, "refresh")
    assert renamed.name == "New"
