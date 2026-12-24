/**
 * The anime hero's dot: a ranked anime's verdict and reasons, an unranked one's hollow ring and why.
 */
import { describe, it, expect } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/svelte';
import RecommendationDot from '#lib/components/RecommendationDot.svelte';
import type { Recommendation } from '#lib/types/api.ts';

const ranked: Recommendation = {
	verdict: 'ranked',
	held: false,
	hot: [],
	lines: [{ concept: 'mal', family: 'quality', multiplier: 1.4, timing: null, top_percent: 5 }],
};

describe('RecommendationDot', () => {
	it('reads a ranked anime’s header and lines on a filled dot', () => {
		render(RecommendationDot, { props: { recommendation: ranked } });
		const label = screen.getByText('Ranked by: MAL');
		expect(label.previousElementSibling).toHaveStyle({ background: '#a1a1aa' });
	});

	it('says why a hot anime reads hot after its header, on badges and to a screen reader', async () => {
		render(RecommendationDot, { props: { recommendation: { ...ranked, held: true, hot: ['airing', 'soon'] } } });
		const trigger = screen.getByText('Hot: ranked after the rest, as your settings ask (Airing, Due next season): MAL').parentElement!;
		// A whole tap opens it: tooltip.test.ts's `tap` says why each event is needed.
		await fireEvent.pointerDown(trigger, { pointerType: 'touch' });
		await fireEvent.pointerUp(trigger, { pointerType: 'touch' });
		await fireEvent.click(trigger);
		const airing = await screen.findByText('Airing');
		expect([...airing.parentElement!.children].map((badge) => badge.textContent)).toEqual(['Airing', 'Due next season']);
		expect(airing.parentElement!.previousElementSibling?.textContent).toBe('Hot: ranked after the rest, as your settings ask');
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
