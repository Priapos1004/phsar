import * as cls from '#lib/styles/classes.ts';
import type {
	HotReason,
	HotSetting,
	NotRanked,
	Recommendation,
	RecommendationFamily,
	RecommendationLine,
	RecommendationTiming,
} from '#lib/types/api.ts';
import { formatCompactNumber } from '#lib/utils/formatString.ts';
import { priorityLabel } from '#lib/utils/watchlist.ts';

/**
 * How a ranked tile says why (docs/features/recommender.md, "Verdicts, the hot tier and
 * reasons"): its dot, the tooltip's header, the rows in order and each line's words.
 *
 * Literal colours, as `COVERAGE_STYLE`'s are: a reason has to read the same under every
 * theme, and the families have to stay apart from each other and from the verdicts' greys,
 * which no theme's tokens promise.
 */
export const FAMILY_COLOUR: Record<RecommendationFamily, string> = {
	list: '#22c55e',
	timing: '#ec4899',
	taste: '#a855f7',
	quality: '#f59e0b',
	length: '#3b82f6',
};
// A held tile is grey whatever its verdict: the Recommended filter leaves it out, and the dot
// never claims more than the filter does.
const RANKED = '#a1a1aa';
const NOT_RECOMMENDED = '#ef4444';

/** A family whose share of the lift is below this drops out of the dot, so a dominant reason fills it. */
const WEDGE_FLOOR = 0.1;

interface Family {
	family: RecommendationFamily;
	lift: number;
	lines: RecommendationLine[];
}

/** The lifting lines' families by lift, largest first — the one the backend takes the heading
 *  from — each with its lines strongest first. */
function families(rec: Recommendation): Family[] {
	const by = new Map<RecommendationFamily, Family>();
	for (const line of rec.lines) {
		if (line.multiplier <= 1) continue;
		let f = by.get(line.family);
		if (!f) by.set(line.family, (f = { family: line.family, lift: 0, lines: [] }));
		f.lift += Math.log(line.multiplier);
		f.lines.push(line);
	}
	return [...by.values()].sort((a, b) => b.lift - a.lift);
}

/** A recommended tile's pie: each family past `WEDGE_FLOOR` with its share of what they lift together.
 *  The largest stays whatever the floor, so the pie is never empty and opens with the heading's family. */
export function wedges(rec: Recommendation): { family: RecommendationFamily; share: number }[] {
	const all = families(rec);
	const total = all.reduce((sum, f) => sum + f.lift, 0);
	const kept = all.filter((f, i) => i === 0 || f.lift / total >= WEDGE_FLOOR);
	const keptTotal = kept.reduce((sum, f) => sum + f.lift, 0);
	return kept.map((f) => ({ family: f.family, share: f.lift / keptTotal }));
}

/** The dot's CSS background: the pie clockwise from 12 o'clock, or one verdict colour. */
export function dotBackground(rec: Recommendation): string {
	if (rec.held || rec.verdict === 'ranked') return RANKED;
	if (rec.verdict === 'not_recommended') return NOT_RECOMMENDED;
	const pie = wedges(rec);
	if (!pie.length) return RANKED;
	let at = 0;
	const stops = pie.map(({ family, share }) => `${FAMILY_COLOUR[family]} ${pct(at)} ${pct((at += share))}`);
	return `conic-gradient(${stops.join(', ')})`;
}

const pct = (share: number) => `${(share * 100).toFixed(2)}%`;

/** Each reason an anime reads hot as the tooltip badges it (`cls.hotBadge`). A record, so a new
 *  reason fails the type check until it has a badge. */
const HOT_BADGE: Record<HotReason, { label: string; class: string }> = {
	airing: { label: 'Airing', class: cls.hotBadge.airing },
	soon: { label: 'Due next season', class: cls.hotBadge.soon },
};

/** The badges after a tile's header, in the order the backend lists the reasons. */
export const hotBadges = (rec: Recommendation) => rec.hot.map((reason) => HOT_BADGE[reason]);

/** The hot level's options in the settings card, widest first, each with the line under the label
 *  while it is chosen: docs/features/recommender.md, "The hot tier". */
export const HOT_LEVELS: Record<HotSetting, { label: string; hint: string }> = {
	all: { label: 'All', hint: 'Airing now, or a new season due next season' },
	airing: { label: 'Airing only', hint: 'Airing now, nothing due next season' },
	finale_7_days: { label: 'Finale within 7 days', hint: 'Airing, its finale at most 7 days away' },
	finale_3_days: { label: 'Finale within 3 days', hint: 'Airing, its finale at most 3 days away' },
	finale_1_day: { label: 'Finale within 1 day', hint: 'Airing, its finale at most 1 day away' },
	none: { label: 'None', hint: 'Nothing airing or due next season' },
};

/** The words for why the ranking leaves an anime out (`NotRanked`): docs/features/recommender.md, "Serving". */
export const NOT_RANKED: Record<NotRanked, string> = {
	off_map: 'Not on the galaxy map yet, which the ranking reads',
	unaired: 'Nothing of its main story has aired yet',
	waiting: 'Nothing to start until more of it airs',
	finished: "You've finished its story; a rewatch is ranked once it's on your watchlist",
	dropped: 'You dropped it',
};

export function header(rec: Recommendation): string {
	if (rec.held) return 'Hot: ranked after the rest, as your settings ask';
	return { recommended: 'Recommended because', ranked: 'Ranked by', not_recommended: 'Not recommended because' }[rec.verdict];
}

export interface ReasonRow extends Factor {
	family: RecommendationFamily;
	label: string;
	/** Pieces that each move to the next line whole when they don't fit beside the last:
	 *  a galaxy's region, a count's "anime ago". */
	text: string[];
	/** The timing's words, and what the timing multiplies by. */
	timing?: { text: string[] } & Factor;
}

/** Muted where the printed multiplier reads ×1.0: a coloured ×1.0 would claim a direction it doesn't show. */
export const TONE_CLASS = { up: 'text-emerald-700', down: 'text-red-600', flat: 'text-muted-foreground' };

interface Factor {
	multiplier: string;
	tone: keyof typeof TONE_CLASS;
}

function factor(m: number): Factor {
	const multiplier = formatMultiplier(m);
	return { multiplier, tone: multiplier === '×1.0' ? 'flat' : m > 1 ? 'up' : 'down' };
}

/** The tooltip's rows, led by what the verdict says: a recommended tile's in the pie's order
 *  and then what pulls it down, a not-recommended one's the other way round, a ranked one's
 *  strongest first. A timed row splits its multiplier between the reason and its timing, the
 *  two multiplying to the whole, since two numbers read as both applied. */
export function reasonRows(rec: Recommendation): ReasonRow[] {
	const down = rec.lines.filter((line) => line.multiplier <= 1);
	const up = families(rec).flatMap((f) => f.lines);
	const lines =
		rec.verdict === 'recommended' ? [...up, ...down] : rec.verdict === 'not_recommended' ? [...down, ...up] : rec.lines;
	return lines.map((line) => ({
		family: line.family,
		...words(line),
		...factor(line.multiplier / (line.timing?.multiplier ?? 1)),
		timing: line.timing ? { text: clock(line.timing, line), ...factor(line.timing.multiplier) } : undefined,
	}));
}

/** Two significant digits: ×8.2, ×37, ×2.0, ×0.54. */
export function formatMultiplier(m: number): string {
	return `×${m >= 10 ? Number(m.toPrecision(2)) : m.toPrecision(2)}`;
}

/** Every count a user reads is in anime, the clock the ranking keeps. */
const animeAgo = (n: number) => (n === 0 ? 'since your last anime' : `${n} anime ago`);
/** Years count as an age does, completed ones, so a finale's years ago never reach back past its release year beside it. */
const days = (n: number) => (n < 60 ? `${n} day${n === 1 ? '' : 's'}` : n < 2 * 365.25 ? `${Math.round(n / 30.4)} months` : `${Math.floor(n / 365.25)} years`);
const hours = (h: number) => `${h < 10 ? h.toFixed(1) : Math.round(h)} h`;
const top = (share: number) => Math.max(1, Math.round(share));
/** A span the line never breaks inside: an en dash is otherwise a break opportunity. */
const range = (from: number, to: number) => (from === to ? `${from}` : `${from}\u2060–\u2060${to}`);
/** Each part but the last ends on its separator, so a break falls after it. */
const joined = (parts: (string | null | false | undefined)[], separator: string) => {
	const kept = parts.filter((part): part is string => !!part);
	return kept.map((part, i) => (i < kept.length - 1 ? `${part} ${separator}` : part));
};

function words(line: RecommendationLine): { label: string; text: string[] } {
	switch (line.concept) {
		case 'watchlist':
			if (!line.priority) return { label: 'Watchlist', text: ['not on your watchlist'] };
			return {
				label: 'Watchlist',
				text: joined([priorityLabel(line.priority).toLowerCase(), line.list_name, line.listed_ago != null && `listed ${animeAgo(line.listed_ago)}`], '·'),
			};
		case 'continuation':
			if (!line.continues) {
				const habit = line.multiplier < 1 ? "you mostly go on with ones you've started" : 'you often start something new';
				return { label: 'New franchise', text: [habit] };
			}
			return {
				label: 'Continues',
				text: line.in_import
					? ['last watched', 'before your history start']
					: line.last_watched_ago != null
						? ['last watched', animeAgo(line.last_watched_ago)]
						: ["a franchise you've started"],
			};
		case 'finale': {
			const d = line.days;
			const text = d < 0 ? `ends in ${days(-d)}` : d === 0 ? 'ended today' : `ended ${days(d)} ago`;
			return { label: 'Finale', text: [text] };
		}
		case 'release':
			return { label: 'Release', text: [String(line.year)] };
		case 'genre':
			return { label: 'Genre', text: joined(line.genres, '·') };
		case 'galaxy': {
			const text = joined([line.sector, line.region], '›');
			return { label: 'Galaxy', text: text.length ? text : ['its place on the map'] };
		}
		case 'length':
			return { label: 'Length', text: [hours(line.hours)] };
		case 'mal':
			return { label: 'MAL', text: [line.top_percent != null ? `Top ${top(line.top_percent)}%` : 'no score'] };
		case 'predicted_score': {
			const share = top((1 - line.percentile) * 100);
			return line.own ? { label: 'Your score', text: [`top ${share}% of yours so far`] } : { label: 'Predicted', text: [`your top ${share}%`] };
		}
		case 'favourite':
			return { label: 'Favourite', text: [line.title ? `near “${line.title}”` : 'near one of your favourites'] };
		case 'hidden_gem':
			return { label: 'Hidden gem', text: joined([`MAL ${line.score.toFixed(2)}`, `${formatCompactNumber(line.votes)} votes`], '·') };
		case 'next_part':
			return { label: 'Next part', text: [`you go straight on ${Math.round(line.rate * 100)}%`, 'of the time'] };
	}
}

/** What a timing says was picked, and when: "last Harem pick", "12 anime ago". A noun rather than
 *  a verb's clause, so the piece stays short enough for the tooltip's width to hold it whole. */
function clock(t: RecommendationTiming, line: RecommendationLine): string[] {
	let what: string;
	switch (t.facet) {
		case 'list':
			what = `pick from ${(line.concept === 'watchlist' && line.list_name) || 'this list'}`;
			break;
		case 'genre':
			what = t.genre ? `${t.genre} pick` : 'pick of this genre';
			break;
		case 'sector':
		case 'region':
			what = `pick from this ${t.facet}`;
			break;
		case 'length':
			what = 'pick this long';
			break;
		case 'mal':
			what = t.band ? `Top ${range(t.band[0] || t.band[1], t.band[1])}% pick` : 'unscored pick';
			break;
		case 'release':
			what = `${range(t.first_year!, t.last_year!)} pick`;
			break;
		case 'finale_fresh':
		case 'finale_sequel': {
			const noun = t.facet === 'finale_sequel' ? 'sequel' : 'show';
			// The clock counts how long after its finale a show was started: past a year, that is
			// no longer fresh.
			const old = line.concept === 'finale' && line.days > 365;
			what = `${noun} this ${old ? 'old' : 'fresh'}`;
			break;
		}
		case 'continuation':
			what = t.continuation ? 'continuation' : 'new start';
			break;
	}
	if (t.in_import) return [`last ${what}`, 'before your history start'];
	if (t.ago == null) return [`no ${what} yet`];
	return [`last ${what}`, animeAgo(t.ago)];
}
