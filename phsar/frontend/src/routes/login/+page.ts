import type { PageLoad } from './$types';
import { resolveNext } from '#lib/utils/returnTo.ts';

// Resolved before the page renders, so the hint is there from its first frame.
export const load: PageLoad = async ({ url }) => ({ next: await resolveNext(url) });
