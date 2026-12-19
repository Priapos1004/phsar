import { writable } from 'svelte/store';

/**
 * Whether the server stopped answering: set when a request's connection fails or the server stays
 * silent past its timeout, unless another request got an answer while it was out; cleared by the
 * next response of any status, a maintenance 503 included. Only api.ts's `send` writes it. A
 * caller's own abort says nothing about the server, so it leaves the store alone, whatever reason
 * the caller gave. A body that stalls after its headers doesn't set it either: the headers were an
 * answer, and a connection that really died fails the next request.
 */
export const serverUnreachable = writable(false);
