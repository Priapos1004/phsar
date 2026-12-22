/** Whether a promise has settled yet, read synchronously: for asserting that something is still waiting. */
export function track(promise: Promise<unknown>): () => 'pending' | 'settled' {
	let state: 'pending' | 'settled' = 'pending';
	promise.then(
		() => (state = 'settled'),
		() => (state = 'settled'),
	);
	return () => state;
}
