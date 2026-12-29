import type { UserSettings } from '#lib/types/api.ts';

/** A user's settings with every field defaulted, so a test states only the fields it is about. Not
 *  named after its type, which is the store's name too. Shared (rules/tests.md, "A cross-file
 *  invariant needs an importable form"). */
export function settings(overrides: Partial<UserSettings> = {}): UserSettings {
	return {
		theme: 'default',
		name_language: 'english',
		default_search_view: 'anime',
		rating_step: '0.5',
		spoiler_level: 'off',
		recommend_hot: 'all',
		...overrides,
	};
}
