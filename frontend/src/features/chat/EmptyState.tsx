import { Box, ButtonBase, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { LogoMark } from '@/components/common/Logo';

const SUGGESTIONS = ['s1', 's2', 's3', 's4'] as const;

export function EmptyState({ onPick, disabled }: { onPick: (text: string) => void; disabled?: boolean }) {
  const { t } = useTranslation();
  return (
    <Box sx={{ textAlign: 'center', py: { xs: 4, md: 8 } }}>
      <Box sx={{ display: 'inline-block', mb: 2 }}>
        <LogoMark size={56} />
      </Box>
      <Typography variant="h5" component="h1" sx={{ mb: 1 }}>
        {t('chat.emptyTitle')}
      </Typography>
      <Typography sx={{ color: 'text.secondary', mb: 4, maxWidth: 460, mx: 'auto' }}>
        {t('chat.emptySubtitle')}
      </Typography>
      <Box
        sx={{
          display: 'grid',
          gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' },
          gap: 1.5,
          maxWidth: 640,
          mx: 'auto',
        }}
      >
        {SUGGESTIONS.map((key) => {
          const text = t(`chat.suggestions.${key}`);
          return (
            <ButtonBase
              key={key}
              disabled={disabled}
              onClick={() => onPick(text)}
              sx={{
                p: 2,
                borderRadius: 3,
                border: 1,
                borderColor: 'divider',
                bgcolor: 'background.paper',
                textAlign: 'left',
                justifyContent: 'flex-start',
                fontSize: 14,
                lineHeight: 1.45,
                color: 'text.primary',
                transition: 'border-color .15s, background-color .15s',
                '&:hover': { borderColor: 'primary.main', bgcolor: 'action.hover' },
              }}
            >
              {text}
            </ButtonBase>
          );
        })}
      </Box>
    </Box>
  );
}
