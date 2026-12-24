/**
 * A media poster carries `MediaInfo`'s spoiler guard: a see-all in the media view lists
 * entries past the viewer's frontier, and an anime poster never needs one.
 */
import { describe, it, expect, beforeEach } from 'vitest';
import { cleanup, render, screen } from '@testing-library/svelte';
import PosterCard from '#lib/components/PosterCard.svelte';
import { ratedStates } from '#lib/stores/ratingCoverage.ts';
import { spoilerVisibility } from '#lib/stores/spoilerVisibility.ts';
import { userSettings } from '#lib/stores/userSettings.ts';
import * as cls from '#lib/styles/classes.ts';
import type { AnimeSearchResult, MediaSearchResult, Recommendation } from '#lib/types/api.ts';
import type { SortKey } from '#lib/utils/search.ts';

const base = { uuid: 'm1', title: 'Sequel', name_eng: null, name_jap: null, cover_image: 'https://x.test/c.jpg' };
const media = { ...base, score: 8, scored_by: 10, is_rated: false } as unknown as MediaSearchResult;
const anime = { ...base, avg_score: 8, avg_scored_by: 10, media_types: [] } as unknown as AnimeSearchResult;
const tile = (row: AnimeSearchResult | MediaSearchResult, sort: SortKey | null = null) =>
	render(PosterCard, { props: { row, href: '/x', sort } });

beforeEach(() => {
	userSettings.set({ theme: 'default', name_language: 'english', default_search_view: 'anime', rating_step: '0.5', spoiler_level: 'blur', recommend_hot: 'all' });
	spoilerVisibility.set({ visible_media_uuids: [] });
	ratedStates.set(new Map());
});

describe('PosterCard', () => {
	it('guards a media cover past the frontier', () => {
		tile(media);
		expect(screen.getByText('Reveal')).toBeInTheDocument();
	});

	it('shows a media cover inside the frontier', () => {
		spoilerVisibility.set({ visible_media_uuids: ['m1'] });
		tile(media);
		expect(screen.queryByText('Reveal')).not.toBeInTheDocument();
	});

	it("reads a ranked anime's header and lines, and nothing for an unranked one", () => {
		const recommendation: Recommendation = {
			verdict: 'recommended',
			held: false,
			hot: [],
			lines: [
				{ concept: 'watchlist', family: 'list', multiplier: 3.9, timing: null, priority: 3, list_name: 'Isekai', listed_ago: 10 },
				{ concept: 'genre', family: 'taste', multiplier: 2.2, timing: null, genres: ['Isekai'] },
				{ concept: 'galaxy', family: 'taste', multiplier: 1.95, timing: null, sector: 'Fantasy', region: 'Reborn' },
			],
		};
		tile({ ...anime, recommendation } as AnimeSearchResult);
		expect(screen.getByText('Recommended because: Genre, Galaxy, Watchlist')).toBeInTheDocument();
		cleanup();
		tile({ ...anime, recommendation: null } as AnimeSearchResult);
		expect(screen.queryByText(/Recommended because/)).not.toBeInTheDocument();
	});

	it('never guards an anime cover', () => {
		tile(anime);
		expect(screen.queryByText('Reveal')).not.toBeInTheDocument();
	});

	it('bands the footer of a tile whose latest-aired line is about a season airing now, and no other', () => {
		const aired = (place: object) => tile({ ...anime, ...place } as AnimeSearchResult, 'aired');
		aired({ airing_now: true });
		expect(screen.getByText('Airing').parentElement).toHaveClass(cls.airingBadge.airing);
		cleanup();
		aired({ finale_on: '2019-03-28', airing_now: false });
		expect(screen.getByText('Finished Mar 28, 2019').parentElement).not.toHaveClass(cls.airingBadge.airing);
	});

	it('leaves the band off under a metal coverage tier, and keeps it under the base tier', () => {
		const airing = (state: 'main' | 'all' | 'in_progress') => {
			ratedStates.set(new Map([['m1', state]]));
			tile({ ...anime, airing_now: true } as AnimeSearchResult, 'aired');
			const footer = screen.getByText('Airing').parentElement;
			cleanup();
			return footer;
		};
		expect(airing('main')).not.toHaveClass(cls.airingBadge.airing);
		expect(airing('all')).not.toHaveClass(cls.airingBadge.airing);
		expect(airing('in_progress')).toHaveClass(cls.airingBadge.airing);
	});
});
