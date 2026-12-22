import type { AnimeRatingCoverage } from '#lib/types/api.ts';

/** The looks the coverage marking has (docs/features/ratings.md); `coverageTier` picks one
 *  from a rated state. */
export type CoverageTier = 'some' | 'main' | 'all';

export function coverageTier(state: AnimeRatingCoverage['state']): CoverageTier {
	return state === 'all' || state === 'main' ? state : 'some';
}

/**
 * How each coverage tier marks a card or, on the galaxy panel, a bare cover. Where it is
 * drawn, and why on the card rather than the art, is USER_FLOWS 5.3; what each tier
 * means is docs/features/ratings.md.
 *
 * - **`edge`** and **`hairline`** are the two-tone card edge: the metal, plus a
 *   line in the opposite key beside it. The second tone is what keeps the edge
 *   visible against both the light and the dark theme background — a near-black
 *   edge alone disappears on a dark page. They stay COLOURS rather than one
 *   composed `box-shadow`, because the cards draw the edge with different
 *   properties: `/search` can use `box-shadow` (it displaces a static ring that
 *   `Card.Root` sets and nothing animates), while the `/ratings` card and the
 *   Browse tile must use `outline` — their box-shadow is a composed Tailwind chain
 *   (`shadow-sm` plus its `group-hover:` variants) that an inline box-shadow would
 *   beat, costing marked cards their hover lift.
 * - **`band`** paints the card: an inward-fading band on search, a flat footer
 *   tint on `/ratings` and the Browse tile. Gradients need a large area to read across, which is why
 *   the metal is legible here and is not in a thin band. On the galaxy panel's covers it
 *   is the search card's band at a few pixels, read beside the ring rather than alone.
 * - **`foreground`** is the text colour `band` demands where it backs text.
 *
 * The literal colours break "theme tokens only" (`.claude/rules/frontend.md`) on
 * purpose: gold and obsidian have to mean gold and obsidian under every theme.
 * `some` is the theme token precisely because it is the ordinary tier.
 */
export const COVERAGE_STYLE: Record<
	CoverageTier,
	{ edge: string; hairline?: string; band: string; foreground?: string; label: string }
> = {
	all: {
		edge: '#0b0e13',
		hairline: 'rgba(226,232,240,0.6)',
		band: 'linear-gradient(135deg,#1b2027 0%,#05070a 18%,#39414b 38%,#0d1117 52%,#2b323b 72%,#06080b 100%)',
		foreground: '#e8edf3',
		label: 'Every aired entry completed'
	},
	main: {
		edge: '#c9922f',
		hairline: 'rgba(48,31,4,0.7)',
		band: 'linear-gradient(135deg,#f0c964 0%,#a8761b 18%,#ffeeb4 38%,#c9922f 52%,#e8c35e 72%,#96681a 100%)',
		foreground: '#241803',
		label: 'Every aired main-story entry completed'
	},
	some: {
		edge: 'var(--primary)',
		band: 'var(--primary)',
		label: 'Partly rated'
	}
};

/** A tier's crisp ring as a `box-shadow`; the defaults are the search card's widths, and a
 *  smaller box passes thinner ones. */
export function coverageRing({ edge, hairline }: (typeof COVERAGE_STYLE)[CoverageTier], metal = 2, line = 1.5): string {
	return `0 0 0 ${metal}px ${edge}` + (hairline ? `, 0 0 0 ${metal + line}px ${hairline}` : '');
}

/**
 * What the `/ratings` grid should draw for a tier.
 *
 * Every card on that page is rated by definition, so the base tier is true of all
 * of them and carries no information — drawing it would mark the whole grid.
 */
export function ratingsGridTier(tier: CoverageTier | undefined): CoverageTier | null {
	return tier && tier !== 'some' ? tier : null;
}
