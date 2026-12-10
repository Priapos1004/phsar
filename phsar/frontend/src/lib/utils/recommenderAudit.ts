import type { EChartsOption } from 'echarts';
import type { RecommendationFamily, RecommenderDriftGroup, RecommenderNight } from '#lib/types/api.ts';
import { chartTooltipStyle } from '#lib/utils/chartTheme.ts';
import { formatMonthDay } from '#lib/utils/formatString.ts';
import { TONE_CLASS } from '#lib/utils/recommendation.ts';

/**
 * The nightly refresh's audit as the admin reads it (docs/features/recommender.md, "The audit"):
 * every page that shows the audit reads these words, so a figure is explained the same way
 * wherever it appears.
 */

export type DriftMetric = 'turnover' | 'verdict_changes' | 'rbo';

export const DRIFT_METRICS: { key: DriftMetric; label: string; worst: string; tip: string }[] = [
	{
		key: 'turnover',
		label: 'Turnover',
		worst: 'the most anime new to the row',
		tip: "Anime new to a user's Home row against the ranking the refresh replaced.",
	},
	{
		key: 'verdict_changes',
		label: 'Verdicts',
		worst: 'the most verdicts changed',
		tip: "Anime whose verdict changed, among those both rankings hold. The verdict is the ranking's call on an anime: Recommended (likelier than a random pick, with a reason that lifts it), Ranked (in between: placed by its score, no call either way) or Not recommended (far less likely than a random pick). A move into or out of the hot tier counts as none.",
	},
	{
		key: 'rbo',
		label: 'Overlap',
		worst: 'the lowest overlap',
		tip: 'Rank-biased overlap of the whole order with the one it replaced: 1 alike, 0 nothing shared, the top places weighing most (the first ten two thirds).',
	},
];

/** The dashed line and the second figure of a cell: the one user whose row moved most. */
export const worstTip = (metric: { worst: string }) => `The median user, and the worst: the one with ${metric.worst}.`;

export const DRIFT_GROUPS: { key: 'quiet' | 'active'; label: string; tip: string }[] = [
	{
		key: 'quiet',
		label: 'Quiet',
		tip: "Users who rated nothing, left their watchlist alone and kept their settings since the ranking it replaced: their row moved only with time and the catalogue, so this is the row's own stability.",
	},
	{
		key: 'active',
		label: 'Active',
		tip: 'Users who rated, edited their watchlist or changed a setting since: their row moved partly because they did.',
	},
];

export const UNKNOWN_TIP =
	'Users whose replaced ranking was stored before the refresh could tell the two apart: in neither group.';

function formatDrift(metric: DriftMetric, value: number): string {
	if (metric !== 'rbo') return `${Number(value.toFixed(1))}`;
	const shown = value.toFixed(2);
	// An overlap only rounding to a bound gets a tilde: a bare 1.00 claims the two orders are the same.
	return Number(shown) !== value && (shown === '1.00' || shown === '0.00') ? `~${shown}` : shown;
}

/** A group's median and worst, "2 / 5", or a dash for a group without users. */
export function driftCell(group: RecommenderDriftGroup, metric: DriftMetric): string {
	const stat = group[metric];
	return stat ? `${formatDrift(metric, stat.median)} / ${formatDrift(metric, stat.worst)}` : '—';
}

/** The drift chart for one metric: per group, its median solid and its worst dashed, in the
 *  group's colour; a night whose group had no users leaves a gap. */
export function driftOption(trend: RecommenderNight[], metric: DriftMetric, colours: [string, string]): EChartsOption {
	return {
		grid: { left: 8, right: 12, top: 12, bottom: 8, containLabel: true },
		tooltip: {
			...chartTooltipStyle,
			trigger: 'axis',
			formatter: (params: unknown) => {
				const night = trend[(params as { dataIndex: number }[])[0].dataIndex];
				const rows = DRIFT_GROUPS.map(({ key, label }) => {
					const g = night.drift[key];
					const users = `${g.users} user${g.users === 1 ? '' : 's'}`;
					const stat = g[metric];
					const values = stat ? `median ${formatDrift(metric, stat.median)} · worst ${formatDrift(metric, stat.worst)}` : 'none';
					return `${label} (${users}): ${values}`;
				});
				return [`<b>${formatMonthDay(night.finished_at)}</b>`, ...rows, `Unknown: ${night.drift.unknown}`].join('<br>');
			},
		},
		xAxis: {
			type: 'category',
			boundaryGap: false,
			data: trend.map((n) => formatMonthDay(n.finished_at)),
			axisLabel: { color: 'rgba(0,0,0,0.55)', fontSize: 10 },
			axisLine: { lineStyle: { color: 'rgba(0,0,0,0.15)' } },
		},
		yAxis: {
			type: 'value',
			min: 0,
			...(metric === 'rbo' ? { max: 1 } : { minInterval: 1 }),
			axisLabel: { color: 'rgba(0,0,0,0.55)', fontSize: 11 },
			splitLine: { lineStyle: { color: 'rgba(0,0,0,0.07)' } },
		},
		series: DRIFT_GROUPS.flatMap(({ key, label }, i) =>
			(['median', 'worst'] as const).map((stat) => ({
				name: `${label} ${stat}`,
				type: 'line' as const,
				emphasis: { disabled: true },
				symbolSize: 4,
				itemStyle: { color: colours[i] },
				lineStyle: { color: colours[i], width: stat === 'median' ? 2.5 : 1.5, type: stat === 'median' ? ('solid' as const) : ('dashed' as const) },
				data: trend.map((n) => n.drift[key][metric]?.[stat] ?? null),
			})),
		),
	};
}

export const WATCH_TIP =
	"How often users picked an anime their Home row was showing. A pick counts when the anime was on the row at any point between the user's previous start or finish and their start of it, the time they chose it in; finishing a show started earlier is no pick. Each user counts from the first time their row was shown.";
export const PLACE_TIP = 'The best place a pick held on a row while it was chosen.';
export const FAMILY_TIP =
	"The family of the heading it held that place under. A tile without a heading counts in none, so these can sum to fewer than the offered picks.";

export const FAMILY_LABEL: Record<RecommendationFamily, string> = {
	list: 'List',
	timing: 'Timing',
	taste: 'Taste',
	length: 'Length',
	quality: 'Quality',
};

export const FACTOR: Record<string, { label: string; tip: string }> = {
	priority: { label: 'Priority', tip: "Unlisted, or the watchlist entry's priority." },
	continuation: { label: 'Continuation', tip: "A fresh start, or a franchise's next part." },
	entry_age: { label: 'Entry age', tip: 'Anime picked since the watchlist entry was listed or its priority last raised.' },
	finale_fresh: { label: 'Finale, fresh start', tip: 'Days since the finale, for an anime that starts a franchise for the user.' },
	finale_sequel: { label: 'Finale, continuation', tip: "Days since the finale, for a franchise's next part." },
	binge: { label: 'Next part', tip: 'Going straight on whenever the user stopped with more of an anime left to watch.' },
};

/** Where the users' pooled picks sit against the prior: coloured once they are a clear step off it,
 *  bold once they are twice or half of it, so the rows to look at stand out and the numbers give
 *  the size. */
export function gapClass(pooled: number | null, prior: number | null): string {
	if (pooled == null || !prior) return '';
	const gap = pooled / prior;
	const far = gap >= 2 || gap <= 0.5 ? ' font-semibold' : '';
	if (gap >= 1.5) return `${TONE_CLASS.up}${far}`;
	if (gap <= 1 / 1.5) return `${TONE_CLASS.down}${far}`;
	return '';
}

export const PRIOR_TIPS = {
	prior:
		"The prior users' estimates shrink toward tonight: centred over the candidates, weighted by each user's evidence. In brackets the constant as written, where it differs: centring moves it, and a sloped band reads its two ends.",
	pooled:
		"The users' picks in the class over the picks expected had they chosen at random, pooled: recency-weighted, as the estimates read them. What they together say the prior should be: green where they pick the class clearly more than the prior says (×1.5 or more), red where clearly less, bold past twice or half.",
	own: "The lowest and the highest of each user's own picks over expected, unshrunk. Pooled always sits inside it, near the users with the most exposure; a wide range says one prior can't fit them all.",
	users:
		"The users whose prior predicts at least one pick in the class, so their picks have a count behind them: pooled and the range are over them. A user with less exposure would read ×0 without a pick and ×100 with one.",
};
