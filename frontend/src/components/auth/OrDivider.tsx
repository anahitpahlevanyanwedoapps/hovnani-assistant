import { Divider, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';

export function OrDivider() {
  const { t } = useTranslation();
  return (
    <Divider sx={{ my: 2.5 }}>
      <Typography variant="caption" sx={{ color: 'text.secondary', textTransform: 'uppercase' }}>
        {t('common.or')}
      </Typography>
    </Divider>
  );
}

export function RecaptchaNotice() {
  const { t } = useTranslation();
  return (
    <Typography variant="caption" component="p" sx={{ color: 'text.secondary', mt: 2.5, lineHeight: 1.5 }}>
      {t('auth.recaptchaNotice')}
    </Typography>
  );
}
