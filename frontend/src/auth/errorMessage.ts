import type { TFunction } from 'i18next';
import { ApiError } from '@/api';

/** Maps API error codes to user-facing, deliberately generic messages. */
export function errorMessage(err: unknown, t: TFunction): string {
  if (!(err instanceof ApiError)) return t('errors.generic');
  switch (err.code) {
    case 'invalid_credentials':
      return t('auth.errors.invalidCredentials');
    case 'email_not_verified':
      return t('auth.errors.emailNotVerified');
    case 'invalid_code':
      return t('auth.errors.invalidCode');
    case 'rate_limited':
      return t('auth.errors.rateLimited');
    case 'captcha_failed':
      return t('auth.errors.captcha');
    case 'google_failed':
      return t('auth.errors.google');
    case 'network_error':
      return t('errors.network');
    default:
      return t('errors.generic');
  }
}
