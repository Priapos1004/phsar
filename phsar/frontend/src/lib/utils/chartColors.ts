/**
 * Chart color constants mirroring --color-chart-* from app.css.
 * ECharts requires raw color strings (not CSS var() references),
 * so these are maintained as JS constants alongside the CSS definitions.
 */
import { getActiveTheme } from '#lib/themes.ts';

export const CHART_COLORS = {
	chart1: 'oklch(0.558 0.288 302.321)', // primary purple
	chart2: 'oklch(0.696 0.17 162.48)',    // green
	chart3: 'oklch(0.769 0.188 70.08)',    // yellow
	chart4: 'oklch(0.627 0.265 303.9)',    // light purple
	chart5: 'oklch(0.645 0.246 16.439)',   // red
	teal: 'oklch(0.65 0.17 195)',          // red-theme replacement for chart5
} as const;

/** Watch-status colors for charts (raw hex — ECharts can't read CSS vars).
 * Kept aligned with the badge styles in styles/classes.ts (emerald / amber /
 * rose) so chart segments match the status badges on the rating cards. Also
 * reused as the positive / negative sentiment pair (completed = good = green,
 * dropped = bad = rose) in the attribute-correlation chart. */
export const STATUS_COLORS = {
	completed: '#10b981', // emerald-500
	on_hold: '#f59e0b', // amber-500
	dropped: '#f43f5e', // rose-500
} as const;

/** The one worst-to-best scale — red, yellow, green, purple — that scores (`scoreColor`)
 * and attribute values share, so "good" reads the same on every chart. An attribute value
 * takes the colour at its place in its option list: on a quality attribute that reads
 * worst to best (a three-step scale uses the first three); on the others the four simply
 * stay one per value, one set for every attribute. Fixed across themes, as STATUS_COLORS
 * is: the Crimson theme's colour would land on the worst end.
 * Yellow and green are faint on a light surface (under 3:1), so a bar or segment in them
 * needs a label beside it — the attribute bars' legend and segment gaps, the charts' axes. */
export const QUALITY_COLORS = [CHART_COLORS.chart5, CHART_COLORS.chart3, CHART_COLORS.chart2, CHART_COLORS.chart1] as const;

/** Maps a 0–10 score to its band's colour on the quality scale. */
export function scoreColor(score: number): string {
	return QUALITY_COLORS[score < 4 ? 0 : score < 6 ? 1 : score < 8 ? 2 : 3];
}

/** Canonical display order for relation types. */
export const RELATION_TYPE_ORDER = ['main', 'alternative_version', 'side_story', 'summary'] as const;

/** User-friendly display labels for relation types. */
export const RELATION_TYPE_LABELS: Record<string, string> = {
	main: 'Main Story',
	alternative_version: 'Alternative Version',
	side_story: 'Side Story',
	summary: 'Summary',
};

/**
 * Theme-aware chart colors: reads --color-chart-1 and --color-chart-4 from
 * CSS custom properties so they follow the active theme. Falls back to
 * static constants for SSR or pre-hydration.
 *
 * Per-theme palettes swap out static colors that would clash with the
 * theme's primary hue (e.g. red theme replaces the static red with teal).
 */
function cssVar(name: string, fallback: string): string {
	if (typeof document === 'undefined') return fallback;
	const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
	return value || fallback;
}

// Cache palette per theme to avoid repeated getComputedStyle calls
let cachedTheme: string | null = null;
let cachedPalette: string[] | null = null;

/**
 * Returns 5 visually distinct colors ordered so that the two same-hue
 * theme colors (primary at 0, ring at 4) are as far apart as possible.
 * Most attributes have ≤4 options, so they never hit both.
 */
export function getThemedChartColorPalette(): string[] {
	const theme = getActiveTheme();
	if (theme === cachedTheme && cachedPalette) return cachedPalette;

	const c1 = cssVar('--color-chart-1', CHART_COLORS.chart1);
	const c4 = cssVar('--color-chart-4', CHART_COLORS.chart4);

	switch (theme) {
		case 'red':
			cachedPalette = [c1, CHART_COLORS.chart2, CHART_COLORS.chart3, CHART_COLORS.teal, c4];
			break;
		case 'green':
			// Swap static green (chart2) → default purple to avoid clash
			cachedPalette = [c1, CHART_COLORS.chart1, CHART_COLORS.chart3, CHART_COLORS.chart5, c4];
			break;
		default: // blue + default have no clashes with the static palette
			cachedPalette = [c1, CHART_COLORS.chart2, CHART_COLORS.chart3, CHART_COLORS.chart5, c4];
	}
	cachedTheme = theme;
	return cachedPalette;
}

/**
 * Returns themed colors for relation types, using the themed palette
 * to avoid hue clashes (e.g. red theme's "main" shouldn't be purple).
 * Palette indices: 0=primary, 1=secondary, 2=yellow, 3=accent, 4=ring.
 *
 * main / side_story / summary are the three most-common types and frequently
 * appear adjacent on the timeline, so they get the three highest-contrast
 * slots (primary, accent red, secondary green). alternative_version takes
 * the high-saturation yellow.
 */
export function getThemedRelationTypeColors(): Record<string, string> {
	const palette = getThemedChartColorPalette();
	return {
		main: palette[0],
		alternative_version: palette[2],
		side_story: palette[3],
		summary: palette[1],
	};
}
