import { useState } from 'react';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { Alert, Box, Button, Link, Stack, TextField } from '@mui/material';
import { Link as RouterLink, useNavigate } from 'react-router';
import { useTranslation } from 'react-i18next';
import { api } from '@/api';
import { AuthLayout } from '@/components/layout/AuthLayout';
import { PasswordField } from '@/components/common/PasswordField';
import { useAuth } from '@/auth/useAuth';
import { errorMessage } from '@/auth/errorMessage';
import { registerSchema, type RegisterForm } from '@/auth/schemas';

export function RegisterPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { login } = useAuth();
  const [error, setError] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<RegisterForm>({
    resolver: zodResolver(registerSchema),
    defaultValues: { name: '', email: '', password: '', confirmPassword: '' },
  });

  const onSubmit = handleSubmit(async ({ name, email, password }) => {
    setError(null);
    try {
      await api.auth.register({ name, email, password });
    } catch (err) {
      setError(errorMessage(err, t));
      return;
    }
    try {
      await login(email, password);
      // GuestRoute now redirects to /chat
    } catch {
      // The account exists; only the automatic sign-in failed (e.g. network). Let the user sign in by hand.
      navigate('/login', { replace: true, state: { notice: t('auth.register.created') } });
    }
  });

  const fieldError = (key: keyof RegisterForm) => {
    const msg = errors[key]?.message;
    return { error: !!msg, helperText: msg ? t(msg) : undefined };
  };

  return (
    <AuthLayout
      title={t('auth.register.title')}
      subtitle={t('auth.register.subtitle')}
      footer={
        <>
          {t('auth.register.haveAccount')}{' '}
          <Link component={RouterLink} to="/login" sx={{ fontWeight: 600 }}>
            {t('auth.register.login')}
          </Link>
        </>
      }
    >
      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {error}
        </Alert>
      )}

      <Box component="form" noValidate onSubmit={onSubmit}>
        <Stack spacing={2}>
          <TextField
            label={t('common.name')}
            autoComplete="name"
            autoFocus
            {...register('name')}
            {...fieldError('name')}
          />
          <TextField
            label={t('common.email')}
            type="email"
            autoComplete="email"
            {...register('email')}
            {...fieldError('email')}
          />
          <PasswordField
            label={t('common.password')}
            autoComplete="new-password"
            {...register('password')}
            {...fieldError('password')}
            helperText={errors.password ? t(errors.password.message!) : t('auth.register.passwordHint')}
          />
          <PasswordField
            label={t('common.confirmPassword')}
            autoComplete="new-password"
            {...register('confirmPassword')}
            {...fieldError('confirmPassword')}
          />
          <Button type="submit" variant="contained" size="large" loading={isSubmitting}>
            {t('auth.register.submit')}
          </Button>
        </Stack>
      </Box>
    </AuthLayout>
  );
}
