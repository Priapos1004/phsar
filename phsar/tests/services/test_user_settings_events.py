"""The `user_settings_events_log` trigger and its migration's seed, against a real database.

A test runs in one transaction, so `now()` is the same for every write in it: an event is
made older by moving its `at`, which is all the merge window and the order read."""

from datetime import timedelta

import pytest
from sqlalchemy import delete, func, select, text, update

from app.daos.user_dao import UserDAO
from app.models.user_settings import HotSetting, NameLanguage, Theme, UserSettings
from app.models.user_settings_event import UserSettingsEvent
from tests._database import migration_module
from tests._helpers import make_user

SETTINGS = {c.name for c in UserSettings.__table__.columns} - {"id", "uuid", "created_at", "modified_at", "user_id"}


@pytest.fixture
async def settings(db_session):
    """A user with their settings row, every setting at its default."""
    user = await make_user(db_session, "settings-log-user")
    db_session.add(UserSettings(user_id=user.id))
    await db_session.flush()
    return db_session, user


async def _set(db, user, **values):
    await db.execute(update(UserSettings).where(UserSettings.user_id == user.id).values(**values))


async def _log(db, user, setting):
    return list((await db.scalars(
        select(UserSettingsEvent.value).where(UserSettingsEvent.user_id == user.id, UserSettingsEvent.setting == setting)
        .order_by(UserSettingsEvent.at, UserSettingsEvent.id)
    )).all())


async def _logged(db, user):
    return set((await db.scalars(select(UserSettingsEvent.setting).where(UserSettingsEvent.user_id == user.id))).all())


async def _age(db, days):
    """Move every logged event `days` into the past."""
    await db.execute(update(UserSettingsEvent).values(at=UserSettingsEvent.at - timedelta(days=days)))


async def test_a_new_users_settings_are_all_logged(settings):
    db, user = settings
    assert await _logged(db, user) == SETTINGS
    assert await _log(db, user, "recommend_hot") == ["all"]


async def test_every_hot_change_is_logged_however_soon(settings):
    """The audit reads the setting each pick was made under, so none of them merges."""
    db, user = settings
    for level in (HotSetting.none, HotSetting.all, HotSetting.finale_1_day):
        await _set(db, user, recommend_hot=level)
    assert await _log(db, user, "recommend_hot") == ["all", "none", "all", "finale_1_day"]


async def test_a_setting_changed_again_within_a_day_keeps_the_final_choice(settings):
    db, user = settings
    await _age(db, 10)
    await _set(db, user, theme=Theme.red)
    await _set(db, user, theme=Theme.blue)
    assert await _log(db, user, "theme") == ["default", "blue"]
    latest = await db.scalar(select(func.max(UserSettingsEvent.at)).where(UserSettingsEvent.setting == "theme"))
    assert latest == await db.scalar(select(func.now()))


async def test_a_setting_changed_back_within_a_day_leaves_nothing(settings):
    db, user = settings
    await _age(db, 10)
    await _set(db, user, theme=Theme.red)
    await _set(db, user, theme=Theme.default)
    assert await _log(db, user, "theme") == ["default"]


async def test_a_change_after_a_day_is_its_own_event(settings):
    db, user = settings
    await _age(db, 10)
    await _set(db, user, theme=Theme.red)
    await _age(db, 2)
    await _set(db, user, theme=Theme.blue)
    assert await _log(db, user, "theme") == ["default", "red", "blue"]


async def test_a_write_logs_only_the_settings_it_changed(settings):
    db, user = settings
    await _age(db, 10)
    await _set(db, user, theme=Theme.default, name_language=NameLanguage.japanese)
    assert await _log(db, user, "theme") == ["default"]
    assert await _log(db, user, "name_language") == ["english", "japanese"]


async def test_deleting_the_user_takes_their_history(settings):
    db, user = settings
    await UserDAO().delete(db, user)
    assert await _logged(db, user) == set()


async def test_the_migration_seeds_every_setting_as_found(settings):
    db, user = settings
    await db.execute(text("ALTER TABLE user_settings DISABLE TRIGGER user_settings_events_log"))
    await db.execute(delete(UserSettingsEvent))
    await _set(db, user, theme=Theme.green, recommend_hot=HotSetting.none)
    await db.execute(text(migration_module("c4d8e2a1f6b3").SEED))
    await db.execute(text("ALTER TABLE user_settings ENABLE TRIGGER user_settings_events_log"))
    assert await _logged(db, user) == SETTINGS
    assert (await _log(db, user, "theme"), await _log(db, user, "recommend_hot")) == (["green"], ["none"])
