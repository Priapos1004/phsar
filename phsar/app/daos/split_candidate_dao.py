"""DAO for SplitCandidate — admin queue surfacing disjoint-franchise
contamination flagged by `find_disjoint_franchises`.

Sibling to MergeCandidateDAO, whose admin workflow the interface mirrors,
but the table shape is asymmetric — one anime + JSONB clusters payload —
so the queries don't share a base.
"""

from collections.abc import Collection, Iterable, Mapping
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnExpressionArgument, delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.daos.base_dao import BaseDAO, recency_order, rows_affected
from app.models.anime import Anime
from app.models.media import Media
from app.models.media_studio import MediaStudio
from app.models.split_candidate import SplitCandidate, SplitCandidateStatus

type ClusterSignature = list[list[int]]


def cluster_signature(clusters: Iterable[Mapping[str, Any]]) -> ClusterSignature:
    """The natural key that makes detection idempotent: each cluster's member
    mal_ids, sorted. What a same or a changed one does to a pending row: "A
    pending split follows the catalogue" in docs/features/curation.md.
    """
    return sorted(sorted(c["member_mal_ids"]) for c in clusters)


class SplitCandidateDAO(BaseDAO[SplitCandidate]):
    def __init__(self):
        super().__init__(SplitCandidate)

    async def get_for_resolve(
        self, db: AsyncSession, uuid: UUID
    ) -> SplitCandidate | None:
        """Row-locked — see "A candidate resolves once" in docs/features/curation.md."""
        return await self.get_by_field(db, uuid=uuid, for_update=True)

    async def count_pending(self, db: AsyncSession) -> int:
        """Cheap status='pending' count for the admin bell's pinned
        reminder — paired with MergeCandidateDAO.count_pending. Sub-
        millisecond on the small pending set."""
        stmt = (
            select(func.count(SplitCandidate.id))
            .where(SplitCandidate.status == SplitCandidateStatus.pending)
        )
        return (await db.execute(stmt)).scalar_one()

    async def list_pending_with_anime(
        self, db: AsyncSession
    ) -> list[SplitCandidate]:
        """Pending candidates with the source anime + media + relation-edge
        sidecars + media studios eager-loaded (one roundtrip): admin needs media
        titles/types/sidecars (cluster previews) AND studios (source summary).
        FIFO by created_at, with the PK tiebreak that makes it actually first-in:
        the backfill inserts the whole initial set in one transaction, so every
        row shares a `created_at` and the queue would otherwise reshuffle between
        refreshes and lose the reviewer's place."""
        return await self._list_with_anime(
            db,
            SplitCandidateStatus.pending,
            (SplitCandidate.created_at.asc(), SplitCandidate.id.asc()),
        )

    async def list_dismissed_with_anime(
        self, db: AsyncSession
    ) -> list[SplitCandidate]:
        """DISMISSED candidates for the admin 'Dismissed decisions' history,
        newest dismissal first (`modified_at` desc). Deleting one (via
        `BaseDAO.delete`) clears the sticky-dismissal history in
        `upsert_pending`, so re-detection resurfaces it."""
        return await self._list_with_anime(
            db, SplitCandidateStatus.dismissed, recency_order(SplitCandidate)
        )

    async def _list_with_anime(
        self,
        db: AsyncSession,
        status: SplitCandidateStatus,
        order_by: tuple[ColumnExpressionArgument, ...],
    ) -> list[SplitCandidate]:
        """Shared query for the pending + dismissed lists — same eager-load,
        differ only in status filter + ordering.

        A tuple, so the dismissed list can pass `recency_order`'s pair: a bulk
        dismissal flips several candidates in one transaction and gives them one
        `modified_at`."""
        media_loader = selectinload(Anime.media).options(
            selectinload(Media.relation_edges),
            selectinload(Media.media_studio).selectinload(MediaStudio.studio),
        )
        stmt = (
            select(SplitCandidate)
            .where(SplitCandidate.status == status)
            .options(selectinload(SplitCandidate.anime).options(media_loader))
            .order_by(*order_by)
        )
        return list((await db.execute(stmt)).scalars().all())

    async def upsert_pending(
        self,
        db: AsyncSession,
        anime_id: int,
        clusters: list[dict],
        detected_by: str,
    ) -> bool:
        """Make `clusters` the anime's one pending split, unless the admin already
        decided on it: that sticks, and a pending row with other clusters goes
        all the same. Returns True if a row was inserted.
        """
        signature = cluster_signature(clusters)
        pending = await self.get_by_field(
            db, anime_id=anime_id, status=SplitCandidateStatus.pending
        )
        if pending is not None:
            if cluster_signature(pending.clusters) == signature:
                # The anchor or the bridges can change under the same members.
                pending.clusters = clusters
                return False
            await self.withdraw_pending(db, [anime_id])
        # See "A dismissal is sticky" in docs/features/curation.md.
        if signature in (await self.signatures_by_anime(db, [anime_id]))[anime_id]:
            return False

        stmt = pg_insert(SplitCandidate).values(
            anime_id=anime_id,
            clusters=clusters,
            detected_by=detected_by,
            status=SplitCandidateStatus.pending,
        )
        await db.execute(stmt)
        return True

    async def withdraw_pending(self, db: AsyncSession, anime_ids: Collection[int]) -> int:
        """Delete these anime's pending rows, because detection no longer finds
        their splits, and return how many went. Why not dismiss them: "A pending
        split follows the catalogue" in docs/features/curation.md. A row an admin
        is just deciding is safe, as in `DeleteCandidateDAO.withdraw_outdated`.
        """
        return rows_affected(await db.execute(
            delete(SplitCandidate).where(
                SplitCandidate.anime_id.in_(anime_ids),
                SplitCandidate.status == SplitCandidateStatus.pending,
            )
        ))

    async def signatures_by_anime(
        self, db: AsyncSession, anime_ids: Collection[int]
    ) -> dict[int, list[ClusterSignature]]:
        """The cluster signatures each of these anime already has a candidate for,
        whatever its status: detection doesn't raise those for it again. The merge
        card's preview reads it too, so the card can't promise a split that never comes."""
        stmt = select(SplitCandidate.anime_id, SplitCandidate.clusters).where(
            SplitCandidate.anime_id.in_(anime_ids)
        )
        signatures: dict[int, list[ClusterSignature]] = {anime_id: [] for anime_id in anime_ids}
        for anime_id, clusters in (await db.execute(stmt)).tuples():
            signatures[anime_id].append(cluster_signature(clusters))
        return signatures
