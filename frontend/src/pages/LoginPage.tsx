import { useState } from 'react';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { Alert, Box, Button, Link, Stack, TextField } from '@mui/material';
import { Link as RouterLink, useLocation, useNavigate } from 'react-router';
import { useTranslation } from 'react-i18next';
import { api, ApiError } from '@/api';
import { AuthLayout } from '@/components/layout/AuthLayout';
import { PasswordField } from '@/components/common/PasswordField';
import { GoogleSignInButton } from '@/components/auth/GoogleSignInButton';
import { OrDivider, RecaptchaNotice } from '@/components/auth/OrDivider';
import { useAuth } from '@/auth/useAuth';
import { useCaptcha } from '@/auth/captcha';
import { errorMessage } from '@/auth/errorMessage';
import { loginSchema, type LoginForm } from '@/auth/schemas';

export function LoginPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const location = useLocation();
  const { acceptSession, sessionExpired } = useAuth();
  const captcha = useCaptcha();
  const [error, setError] = useState<string | null>(null);
  const notice = (location.state as { notice?: string } | null)?.notice;

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<LoginForm>({ resolver: zodResolver(loginSchema), defaultValues: { email: '', password: '' } });

  const onSubmit = handleSubmit(async (values) => {
    setError(null);
    try {
      const captchaToken = await captcha('login');
      acceptSession(await api.auth.login({ ...values, captchaToken }));
      // GuestRoute redirects to /chat once authenticated
    } catch (err) {
      if (err instanceof ApiError && err.code === 'email_not_verified') {
        const devCode = (err as ApiError & { devCode?: string }).devCode;
        navigate('/verify-email', { state: { email: values.email.trim().toLowerCase(), devCode } });
        return;
      }
      setError(errorMessage(err, t));
    }
  });

  return (
    <AuthLayout
      title={t('auth.login.title')}
      subtitle={t('auth.login.subtitle')}
      footer={
        <>
          {t('auth.login.noAccount')}{' '}
          <Link component={RouterLink} to="/register" sx={{ fontWeight: 600 }}>
            {t('auth.login.register')}
          </Link>
        </>
      }
    >
      <Stack spacing={2}>
        {sessionExpired && !error && <Alert severity="info">{t('auth.errors.sessionExpired')}</Alert>}
        {notice && !error && <Alert severity="success">{notice}</Alert>}
        {error && <Alert severity="error">{error}</Alert>}
      </Stack>

      <Box sx={{ mt: sessionExpired || notice || error ? 2 : 0 }}>
        <GoogleSignInButton onError={setError} />
      </Box>
      <OrDivider />

      <Box component="form" noValidate onSubmit={onSubmit}>
        <Stack spacing={2}>
          <TextField
            label={t('common.email')}
            type="email"
            autoComplete="email"
            autoFocus
            {...register('email')}
            error={!!errors.email}
            helperText={errors.email && t(errors.email.message!)}
          />
          <PasswordField
            label={t('common.password')}
            autoComplete="current-password"
            {...register('password')}
            error={!!errors.password}
            helperText={errors.password && t(errors.password.message!)}
          />
          <Box sx={{ textAlign: 'right', mt: '4px !important' }}>
            <Link component={RouterLink} to="/forgot-password" variant="body2">
              {t('auth.login.forgot')}
            </Link>
          </Box>
          <Button type="submit" variant="contained" size="large" loading={isSubmitting}>
            {t('auth.login.submit')}
          </Button>
        </Stack>
      </Box>
      <RecaptchaNotice />
    </AuthLayout>
  );
}
