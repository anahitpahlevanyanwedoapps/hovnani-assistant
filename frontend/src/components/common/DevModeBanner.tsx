import { Box } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { config } from '@/config';

/** Thin strip shown while the in-browser mock API is active, so nobody mistakes it for production. */
export function DevModeBanner() {
  const { t } = useTranslation();
  if (!config.useMockApi) return null;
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
