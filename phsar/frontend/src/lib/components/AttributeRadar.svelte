<script lang="ts">
	import EChart from '#lib/components/EChart.svelte';
	import { RATING_ATTRIBUTE_OPTIONS, getRatingAttr } from '#lib/types/api.ts';
	import { getThemedChartColorPalette } from '#lib/utils/chartColors.ts';
	import { chartTooltipStyle } from '#lib/utils/chartTheme.ts';
	import { optionLabel } from '#lib/utils/ratingAttributes.ts';
	import type { RatingOut, RatingScoreItem } from '#lib/types/api.ts';

	interface Props {
		// Accepts either shape — only the 11 attribute keys are read (via getRatingAttr),
		// which both RatingOut and the /ratings page's RatingScoreItem carry.
		ratings: RatingOut[] | RatingScoreItem[];
		/**
		 * Fires once the radar has painted — for the share-card capture. Passing it also
		 * turns the entrance animation OFF: a capture has no reason to wait out a grow-in it
		 * will never show.
		 */
		onReady?: () => void;
	}

	let { ratings, onReady }: Props = $props();

	// Quality attributes with a clear "bad to good" scale for radar visualization.
	// ending_quality deliberately excludes "not_applicable" — those ratings are
	// skipped by the scoreMap[val] !== undefined check in the averaging loop.
	const ATTR_SCORE_MAP: Record<string, Record<string, number>> = {
		animation_quality: { low: 1, normal: 2, good: 3, very_good: 4 },
		dialogue_quality: { flat: 1, normal: 2, deep: 3 },
		character_depth: { flat: 1, normal: 2, complex: 3 },
		story_quality: { weak: 1, average: 2, good: 3, outstanding: 4 },
		ending_quality: { unsatisfying: 1, neutral: 2, satisfying: 3, very_satisfying: 4 },
	};

	const RADAR_KEYS = Object.keys(ATTR_SCORE_MAP);
	const RADAR_LABELS = RADAR_KEYS.map((k) => RATING_ATTRIBUTE_OPTIONS[k].label);
	const RADAR_MAXES = RADAR_KEYS.map((k) => Math.max(...Object.values(ATTR_SCORE_MAP[k])));

	let radarData = $derived.by(() => {
		const avgs: number[] = [];
		const closestLabels: (string | null)[] = [];
		let hasData = false;

		for (let i = 0; i < RADAR_KEYS.length; i++) {
			const key = RADAR_KEYS[i];
			const scoreMap = ATTR_SCORE_MAP[key];

			let sum = 0;
			let count = 0;
			for (const r of ratings) {
				const val = getRatingAttr(r, key);
				if (val && scoreMap[val] !== undefined) {
					sum += scoreMap[val];
					count++;
				}
			}

			if (count > 0) {
				const rawAvg = sum / count;
				avgs.push(rawAvg / RADAR_MAXES[i]);
				hasData = true;
				const closest = Object.entries(scoreMap).reduce(
					(best, [k, score]) =>
						Math.abs(score - rawAvg) < Math.abs(best[1] - rawAvg)
							? ([k, score] as [string, number])
							: best,
					Object.entries(scoreMap)[0] as [string, number],
				);
				closestLabels.push(optionLabel(key, closest[0]));
			} else {
				avgs.push(0);
				closestLabels.push(null);
			}
		}

		return { avgs, closestLabels, hasData };
	});

	// Below ~300px the full-size web leaves its axis names no room and clips them: the
	// names take two lines and the web shrinks. The share card's radar is far wider.
	let width = $state(0);
	let narrow = $derived(width > 0 && width < 300);

	let radarOption = $derived.by(() => {
		const primaryColor = getThemedChartColorPalette()[0];
		return {
			animation: !onReady,
			radar: {
				indicator: RADAR_LABELS.map((name) => ({ name, max: 1 })),
				splitNumber: 3,
				shape: 'polygon' as const,
				radius: narrow ? '55%' : '75%',
				axisName: {
					// Muted when there's nothing plotted, so an empty web reads as "not rated"
					// rather than as a chart that failed to draw.
					color: radarData.hasData ? 'rgba(0,0,0,0.7)' : 'rgba(0,0,0,0.35)',
					fontSize: 12,
					formatter: narrow ? (name?: string) => (name ?? '').replace(' ', '\n') : undefined,
				},
				splitArea: {
					areaStyle: { color: ['rgba(0,0,0,0.02)', 'rgba(0,0,0,0.04)'] },
				},
				splitLine: { lineStyle: { color: 'rgba(0,0,0,0.08)' } },
			},
			series: [
				{
					type: 'radar' as const,
					emphasis: { disabled: true },
					data: [
						{
							name: 'Your Profile',
							value: radarData.hasData ? radarData.avgs : [],
							areaStyle: { color: primaryColor, opacity: 0.2 },
							lineStyle: { color: primaryColor, width: 2 },
							itemStyle: { color: primaryColor },
						},
					],
				},
			],
			tooltip: {
				...chartTooltipStyle,
				trigger: 'item' as const,
				confine: true,
				formatter: () =>
					RADAR_LABELS.map((label, i) => {
						const closestLabel = radarData.closestLabels[i];
						if (!closestLabel) return `${label}: <strong>--</strong>`;
						return `${label}: <strong>${closestLabel}</strong>`;
					}).join('<br/>'),
			},
		};
	});
</script>

<!-- Always rendered, even with nothing to plot: the bare web with muted labels reads as
     "not rated yet", and it keeps the radar and the pills beside it appearing together
     instead of the pills showing alone whenever no *quality* attribute was set. -->
<!-- w-full: in a centring flex parent a bare wrapper would shrink to the chart, and the
     chart (width 100% of it) to nothing. -->
<div class="w-full" bind:clientWidth={width}>
	<EChart option={radarOption} height="224px" {onReady} />
</div>
