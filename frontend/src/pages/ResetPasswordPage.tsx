import { useState } from 'react';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { Alert, Button, Link, Stack, TextField } from '@mui/material';
import { Link as RouterLink, useLocation, useNavigate } from 'react-router';
import { useTranslation } from 'react-i18next';
import { api } from '@/api';
import { AuthLayout } from '@/components/layout/AuthLayout';
import { PasswordField } from '@/components/common/PasswordField';
import { errorMessage } from '@/auth/errorMessage';
import { resetSchema, type ResetForm } from '@/auth/schemas';

export function ResetPasswordPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const state = useLocation().state as { email?: string; devCode?: string } | null;
  const [error, setError] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<ResetForm>({
    resolver: zodResolver(resetSchema),
    defaultValues: { email: state?.email ?? '', code: '', newPassword: '', confirmPassword: '' },
  });

  const onSubmit = handleSubmit(async ({ email, code, newPassword }) => {
    setError(null);
    try {
      await api.auth.resetPassword({ email, code, newPassword });
      navigate('/login', { replace: true, state: { notice: t('auth.reset.success') } });
    } catch (err) {
      setError(errorMessage(err, t));
    }
  });

  const fieldError = (key: keyof ResetForm) => {
    const msg = errors[key]?.message;
    return { error: !!msg, helperText: msg ? t(msg) : undefined };
  };

  return (
    <AuthLayout
      title={t('auth.reset.title')}
      subtitle={t('auth.reset.subtitle')}
      footer={
        <Link component={RouterLink} to="/login">
          {t('common.back')}
        </Link>
      }
    >
      <Stack spacing={2} component="form" noValidate onSubmit={onSubmit}>
        {state?.email && <Alert severity="success">{t('auth.forgot.sent')}</Alert>}
        {state?.devCode && <Alert severity="info">{t('auth.verify.devCode', { code: state.devCode })}</Alert>}
        {error && <Alert severity="error">{error}</Alert>}
        <TextField
          label={t('common.email')}
          type="email"
          autoComplete="email"
          {...register('email')}
          {...fieldError('email')}
        />
        <TextField
          label={t('auth.verify.code')}
          autoComplete="one-time-code"
          autoFocus={!!state?.email}
          {...register('code')}
          {...fieldError('code')}
          slotProps={{ htmlInput: { inputMode: 'numeric', maxLength: 6 } }}
        />
        <PasswordField
          label={t('auth.reset.newPassword')}
          autoComplete="new-password"
          {...register('newPassword')}
          {...fieldError('newPassword')}
        />
        <PasswordField
          label={t('common.confirmPassword')}
          autoComplete="new-password"
          {...register('confirmPassword')}
          {...fieldError('confirmPassword')}
        />
        <Button type="submit" variant="contained" size="large" loading={isSubmitting}>
          {t('auth.reset.submit')}
        </Button>
      </Stack>
    </AuthLayout>
  );
}
