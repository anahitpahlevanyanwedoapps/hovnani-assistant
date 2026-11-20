import type { Api } from './client';
import { realApi } from './realApi';

/**
 * The rest of the app imports `api` and never cares whether it's the mock or the real backend.
 * The mock is loaded with a dynamic import so that, when it's disabled, the bundler drops it
 * entirely (a static import would ship it, because the module has side effects).
 */
export const api: Api = __USE_MOCK_API__ ? (await import('./mock/mockApi')).mockApi : realApi;

export * from './types';
export { onSessionExpired } from './http';
