import { useState } from 'react';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { Alert, Button, Link, Stack, TextField } from '@mui/material';
import { Link as RouterLink, useNavigate } from 'react-router';
import { useTranslation } from 'react-i18next';
import { api } from '@/api';
import { AuthLayout } from '@/components/layout/AuthLayout';
import { RecaptchaNotice } from '@/components/auth/OrDivider';
import { useCaptcha } from '@/auth/captcha';
import { errorMessage } from '@/auth/errorMessage';
import { forgotSchema, type ForgotForm } from '@/auth/schemas';

export function ForgotPasswordPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const captcha = useCaptcha();
  const [error, setError] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<ForgotForm>({ resolver: zodResolver(forgotSchema), defaultValues: { email: '' } });

  const onSubmit = handleSubmit(async ({ email }) => {
    setError(null);
    try {
      const res = await api.auth.forgotPassword({ email, captchaToken: await captcha('forgot_password') });
      // Same message whether or not the account exists (no account enumeration).
      navigate('/reset-password', { state: { email: email.trim().toLowerCase(), devCode: res.devCode } });
    } catch (err) {
      setError(errorMessage(err, t));
    }
  });

  return (
    <AuthLayout
      title={t('auth.forgot.title')}
      subtitle={t('auth.forgot.subtitle')}
      footer={
        <Link component={RouterLink} to="/login">
          {t('common.back')}
        </Link>
      }
    >
      <Stack spacing={2} component="form" noValidate onSubmit={onSubmit}>
        {error && <Alert severity="error">{error}</Alert>}
        <TextField
          label={t('common.email')}
          type="email"
          autoComplete="email"
          autoFocus
          {...register('email')}
          error={!!errors.email}
          helperText={errors.email && t(errors.email.message!)}
        />
        <Button type="submit" variant="contained" size="large" loading={isSubmitting}>
          {t('auth.forgot.submit')}
        </Button>
      </Stack>
      <RecaptchaNotice />
    </AuthLayout>
  );
}
