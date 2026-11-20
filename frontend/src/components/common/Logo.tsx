import { Box, Stack, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';

export function LogoMark({ size = 36 }: { size?: number }) {
  return (
    <Box
      component="svg"
      viewBox="0 0 64 64"
      sx={{ width: size, height: size, flexShrink: 0, display: 'block' }}
      aria-hidden
    >
      <rect width="64" height="64" rx="16" fill="#7A5195" />
      <path d="M32 48s-14-8.5-14-19a8 8 0 0 1 14-5.3A8 8 0 0 1 46 29c0 10.5-14 19-14 19z" fill="#fff" />
    </Box>
  );
}

export function Logo({ compact = false }: { compact?: boolean }) {
  const { t } = useTranslation();
  return (
    <Stack direction="row" spacing={1.25} sx={{ alignItems: 'center' }}>
      <LogoMark size={compact ? 30 : 36} />
      <Box sx={{ lineHeight: 1.1 }}>
        <Typography sx={{ fontWeight: 700, fontSize: compact ? 16 : 18, lineHeight: 1.2 }}>{t('app.name')}</Typography>
        {!compact && (
          <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block' }}>
            {t('app.tagline')}
          </Typography>
        )}
      </Box>
    </Stack>
  );
}
