"""Whether a library bump moves the stored vectors.

Run from `phsar/` with the new versions installed, BEFORE the backend starts on them: a boot
that finds the vectors stale re-embeds the catalogue over what this compares against.
    PYTHONPATH=. ../.venv/bin/python ../.claude/skills/remeasure-embeddings/vectors_moved.py

The stored vectors are the old versions' output, so it re-encodes every anime and compares.
Every one, because a change can move only some: few descriptions are long enough to be
truncated. It only reads. What follows from the answer is in SKILL.md beside this file.
"""
import asyncio
from importlib.metadata import version

from sqlalchemy import select

from app.core.db import async_session_maker
from app.models.anime import Anime
from app.models.anime_search import AnimeSearch
from app.seeders.embedding_backfiller import SAME_VECTOR, embeddings_are_stale
from app.services.anime_search_service import anime_title_texts
from app.services.vector_embedding_service import (
    cosine_similarity,
    encode_description,
    model,
)


async def main():
    libraries = ("transformers", "tokenizers", "sentence-transformers", "torch")
    print(", ".join(f"{lib} {version(lib)}" for lib in libraries), "on", model.device)
    async with async_session_maker() as s:
        rows = (await s.execute(
            select(Anime, AnimeSearch.description_embedding).join(AnimeSearch, AnimeSearch.anime_id == Anime.id)
        )).all()
        cosines = [
            cosine_similarity(stored, await encode_description(anime_title_texts(anime), anime.description or ""))
            for anime, stored in rows
        ]
        stale = await embeddings_are_stale(s)
    print(f"{sum(c < SAME_VECTOR for c in cosines)} of {len(cosines)} anime moved, lowest cosine {min(cosines):.7f}")
    print(f"the next boot re-embeds: {'yes' if stale else 'no'}")


if __name__ == "__main__":
    asyncio.run(main())
