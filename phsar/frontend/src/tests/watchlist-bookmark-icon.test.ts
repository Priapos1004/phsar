/**
 * The multi-list bookmark is a CSS mask beside lucide's own glyph, so a redrawn glyph would
 * leave it a different shape from the single-list bookmark next to it.
 */
import { describe, it, expect } from 'vitest';
import { render } from '@testing-library/svelte';
import Bookmark from '@lucide/svelte/icons/bookmark';
import { BOOKMARK_PATH } from '#lib/utils/watchlist.ts';

describe('BOOKMARK_PATH', () => {
	it("is the path lucide's bookmark renders", () => {
		const { container } = render(Bookmark);
		const paths = [...container.querySelectorAll('path')].map((p) => p.getAttribute('d'));
		expect(paths).toEqual([BOOKMARK_PATH]);
	});
});
