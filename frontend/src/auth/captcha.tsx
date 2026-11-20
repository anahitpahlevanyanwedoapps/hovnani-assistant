import { createContext, useCallback, useContext, useMemo, type ReactNode } from 'react';
import { GoogleReCaptchaProvider, useGoogleReCaptcha } from 'react-google-recaptcha-v3';
import { config } from '@/config';

/**
 * reCAPTCHA v3 (invisible, score-based). Used ONLY on register / login / resend-code / forgot-password.
 * The token is verified by the backend with the secret key; the frontend never decides anything.
 * Without a site key (local dev) we send "dev-token", which the dev backend accepts.
 */
export type CaptchaAction = 'register' | 'login' | 'resend_code' | 'forgot_password';
type Execute = (action: CaptchaAction) => Promise<string>;

const CaptchaContext = createContext<Execute>(async () => 'dev-token');

function GoogleBridge({ children }: { children: ReactNode }) {
  const { executeRecaptcha } = useGoogleReCaptcha();
  const execute = useCallback<Execute>(
    async (action) => {
      if (!executeRecaptcha) throw new Error('reCAPTCHA not ready');
      return executeRecaptcha(action);
    },
    [executeRecaptcha],
  );
  return <CaptchaContext.Provider value={execute}>{children}</CaptchaContext.Provider>;
}

export function CaptchaProvider({ children, language }: { children: ReactNode; language: string }) {
  const devExecute = useMemo<Execute>(() => async () => 'dev-token', []);
  if (!config.recaptchaSiteKey) {
    return <CaptchaContext.Provider value={devExecute}>{children}</CaptchaContext.Provider>;
  }
  return (
    <GoogleReCaptchaProvider reCaptchaKey={config.recaptchaSiteKey} language={language} useRecaptchaNet>
      <GoogleBridge>{children}</GoogleBridge>
    </GoogleReCaptchaProvider>
  );
}

export function useCaptcha(): Execute {
  return useContext(CaptchaContext);
}
