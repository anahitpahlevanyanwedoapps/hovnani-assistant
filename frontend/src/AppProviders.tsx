import type { ReactNode } from 'react';
import { GoogleOAuthProvider } from '@react-oauth/google';
import { useTranslation } from 'react-i18next';
import { config } from './config';
import { CaptchaProvider } from './auth/captcha';

function GoogleProvider({ children, language }: { children: ReactNode; language: string }) {
  return config.googleClientId ? (
    // key: re-load the Google script when the language changes so the button text follows
    <GoogleOAuthProvider key={language} clientId={config.googleClientId} locale={language}>
      {children}
    </GoogleOAuthProvider>
  ) : (
    <>{children}</>
  );
}

export function Providers({ children }: { children: ReactNode }) {
  const { i18n } = useTranslation();
  return (
    <CaptchaProvider language={i18n.language}>
      <GoogleProvider language={i18n.language}>{children}</GoogleProvider>
    </CaptchaProvider>
  );
}
