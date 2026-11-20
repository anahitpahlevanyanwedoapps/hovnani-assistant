import { Box } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { config } from '@/config';

/** Thin strip shown while chat answers come from the in-browser mock, so nobody mistakes them for real ones. */
export function DevModeBanner() {
  const { t } = useTranslation();
  if (!config.useMockChat) return null;
  return (
    <Box
      role="status"
      sx={{
        bgcolor: 'warning.main',
        color: 'warning.contrastText',
        fontSize: 12,
        fontWeight: 600,
        textAlign: 'center',
        py: 0.25,
        px: 1,
      }}
    >
      {t('common.devModeBanner')}
    </Box>
  );
}
