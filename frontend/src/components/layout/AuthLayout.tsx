import type { ReactNode } from 'react';
import { Box, Paper, Stack, Typography } from '@mui/material';
import { Logo } from '@/components/common/Logo';
import { PreferencesMenu } from '@/components/common/PreferencesMenu';
import { DevModeBanner } from '@/components/common/DevModeBanner';

interface Props {
  title: string;
  subtitle?: string;
  children: ReactNode;
  footer?: ReactNode;
}

export function AuthLayout({ title, subtitle, children, footer }: Props) {
  return (
    <Box sx={{ minHeight: '100dvh', display: 'flex', flexDirection: 'column', bgcolor: 'background.default' }}>
      <DevModeBanner />
      <Stack
        direction="row"
        sx={{ px: { xs: 2, sm: 3 }, py: 1.5, alignItems: 'center', justifyContent: 'space-between' }}
      >
        <Logo />
        <PreferencesMenu />
      </Stack>

      <Box sx={{ flex: 1, display: 'grid', placeItems: 'center', px: 2, pb: 6 }}>
        <Paper
          variant="outlined"
          sx={{
            width: '100%',
            maxWidth: 420,
            p: { xs: 3, sm: 4 },
            borderRadius: 4,
            boxShadow: '0 8px 32px rgba(122, 81, 149, 0.08)',
          }}
        >
          <Typography variant="h5" component="h1" sx={{ mb: 0.75 }}>
            {title}
          </Typography>
          {subtitle && (
            <Typography variant="body2" sx={{ color: 'text.secondary', mb: 3 }}>
              {subtitle}
            </Typography>
          )}
          {children}
        </Paper>
        {footer && <Box sx={{ mt: 3, textAlign: 'center', color: 'text.secondary', fontSize: 14 }}>{footer}</Box>}
      </Box>
    </Box>
  );
}
