import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router';
import { QueryClientProvider } from '@tanstack/react-query';
import { CssBaseline, GlobalStyles } from '@mui/material';
import { ThemeProvider } from '@mui/material/styles';
import '@fontsource/inter/400.css';
import '@fontsource/inter/500.css';
import '@fontsource/inter/600.css';
import '@fontsource/inter/700.css';
// Inter has no Armenian glyphs — Noto Sans Armenian renders Armenian text consistently on every OS
import '@fontsource/noto-sans-armenian/400.css';
import '@fontsource/noto-sans-armenian/500.css';
import '@fontsource/noto-sans-armenian/600.css';
import '@fontsource/noto-sans-armenian/700.css';

import './i18n';
import { theme } from './theme/theme';
import { App } from './App';
import { AuthProvider } from './auth/AuthProvider';
import { NotificationsProvider } from './components/common/Notifications';
import { Providers } from './AppProviders';
import { queryClient } from './queryClient';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ThemeProvider theme={theme} defaultMode="system">
      <CssBaseline enableColorScheme />
      {/* We show the required reCAPTCHA notice text on the forms, so the floating badge can be hidden */}
      <GlobalStyles styles={{ '.grecaptcha-badge': { visibility: 'hidden' } }} />
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <NotificationsProvider>
            <AuthProvider>
              <Providers>
                <App />
              </Providers>
            </AuthProvider>
          </NotificationsProvider>
        </BrowserRouter>
      </QueryClientProvider>
    </ThemeProvider>
  </StrictMode>,
);
