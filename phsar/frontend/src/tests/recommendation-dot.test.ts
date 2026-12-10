/**
 * The anime hero's dot: a ranked anime's verdict and reasons, an unranked one's hollow ring and why.
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/svelte';
import RecommendationDot from '#lib/components/RecommendationDot.svelte';
import type { Recommendation } from '#lib/types/api.ts';

const ranked: Recommendation = {
	verdict: 'ranked',
	hot: false,
	lines: [{ concept: 'mal', family: 'quality', multiplier: 1.4, timing: null, top_percent: 5 }],
};

describe('RecommendationDot', () => {
	it('reads a ranked anime’s header and lines on a filled dot', () => {
		render(RecommendationDot, { props: { recommendation: ranked } });
		const label = screen.getByText('Ranked by: MAL');
		expect(label.previousElementSibling).toHaveStyle({ background: '#a1a1aa' });
	});

	it('says why an unranked anime is left out, on a hollow ring rather than the ranked grey', () => {
		render(RecommendationDot, { props: { recommendation: null, notRanked: 'dropped' } });
		const label = screen.getByText('Not ranked: You dropped it');
		const ring = label.previousElementSibling as HTMLElement;
		expect(ring).toHaveClass('border-dashed');
		expect(ring.style.background).toBe('');
	});

	it('renders nothing with neither', () => {
		const { container } = render(RecommendationDot, { props: { recommendation: null } });
		expect(container.textContent?.trim()).toBe('');
	});
});
