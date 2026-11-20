import type { TFunction } from 'i18next';
import { ApiError } from '@/api';

/** Maps API error codes to user-facing messages. */
export function errorMessage(err: unknown, t: TFunction): string {
  if (!(err instanceof ApiError)) return t('errors.generic');
  switch (err.code) {
    case 'LOGIN_BAD_CREDENTIALS':
      return t('auth.errors.invalidCredentials');
    case 'REGISTER_USER_ALREADY_EXISTS':
      return t('auth.errors.userExists');
    case 'REGISTER_INVALID_PASSWORD':
      return t('auth.errors.invalidPassword');
    case 'network_error':
      return t('errors.network');
    default:
      return t('errors.generic');
  }
}
