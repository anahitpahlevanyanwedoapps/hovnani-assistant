import { useEffect, useState } from 'react';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { Alert, Box, Button, Link, Stack, TextField } from '@mui/material';
import { Link as RouterLink, Navigate, useLocation } from 'react-router';
import { useTranslation } from 'react-i18next';
import { api } from '@/api';
import { AuthLayout } from '@/components/layout/AuthLayout';
import { useNotify } from '@/components/common/Notifications';
import { useAuth } from '@/auth/useAuth';
import { useCaptcha } from '@/auth/captcha';
import { errorMessage } from '@/auth/errorMessage';
import { verifySchema, type VerifyForm } from '@/auth/schemas';

const RESEND_SECONDS = 60;

export function VerifyEmailPage() {
  const { t } = useTranslation();
  const location = useLocation();
  const { acceptSession } = useAuth();
  const captcha = useCaptcha();
  const notify = useNotify();
  const state = location.state as { email?: string; devCode?: string } | null;
  const email = state?.email;

  const [devCode, setDevCode] = useState(state?.devCode);
  const [error, setError] = useState<string | null>(null);
  const [cooldown, setCooldown] = useState(RESEND_SECONDS);
  const [resending, setResending] = useState(false);

  useEffect(() => {
    if (cooldown <= 0) return;
    const timer = setTimeout(() => setCooldown((s) => s - 1), 1000);
    return () => clearTimeout(timer);
  }, [cooldown]);

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<VerifyForm>({ resolver: zodResolver(verifySchema), defaultValues: { code: '' } });

  if (!email) return <Navigate to="/register" replace />;

  const onSubmit = handleSubmit(async ({ code }) => {
    setError(null);
    try {
      acceptSession(await api.auth.verifyEmail({ email, code }));
    } catch (err) {
      setError(errorMessage(err, t));
    }
  });

  const resend = async () => {
    setError(null);
    setResending(true);
    try {
      const res = await api.auth.resendCode({ email, captchaToken: await captcha('resend_code') });
      setDevCode(res.devCode);
      setCooldown(RESEND_SECONDS);
      notify(t('auth.verify.resent'));
    } catch (err) {
      setError(errorMessage(err, t));
    } finally {
      setResending(false);
    }
  };

  return (
    <AuthLayout
      title={t('auth.verify.title')}
      subtitle={t('auth.verify.subtitle', { email })}
      footer={
        <Link component={RouterLink} to="/login">
          {t('common.back')}
        </Link>
      }
    >
      <Stack spacing={2} component="form" noValidate onSubmit={onSubmit}>
        {devCode && <Alert severity="info">{t('auth.verify.devCode', { code: devCode })}</Alert>}
        {error && <Alert severity="error">{error}</Alert>}
        <TextField
          label={t('auth.verify.code')}
          autoFocus
          autoComplete="one-time-code"
          {...register('code')}
          error={!!errors.code}
          helperText={errors.code && t(errors.code.message!)}
          slotProps={{
            htmlInput: {
              inputMode: 'numeric',
              maxLength: 6,
              style: { letterSpacing: '0.5em', fontSize: 22, textAlign: 'center' },
            },
          }}
        />
        <Button type="submit" variant="contained" size="large" loading={isSubmitting}>
          {t('auth.verify.submit')}
        </Button>
        <Box sx={{ textAlign: 'center' }}>
          <Button variant="text" disabled={cooldown > 0} loading={resending} onClick={() => void resend()}>
            {cooldown > 0 ? t('auth.verify.resendIn', { seconds: cooldown }) : t('auth.verify.resend')}
          </Button>
        </Box>
      </Stack>
    </AuthLayout>
  );
}
