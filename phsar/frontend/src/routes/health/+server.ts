/**
 * Liveness probe for the container platform.
 *
 * Deliberately does not touch the backend. A liveness check should only report
 * what restarting *this* container can fix — folding the API's health in would
 * have the frontend restart-loop over an outage no restart of it can repair,
 * while it is still serving pages correctly.
 */
import { PUBLIC_APP_VERSION } from '$app/env/public';

export const GET = () => Response.json({ status: 'ok', version: PUBLIC_APP_VERSION });
