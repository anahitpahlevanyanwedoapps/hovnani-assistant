import { createTheme } from '@mui/material/styles';

/**
 * Material UI theme matching Hovnani's anonymous theme
 * (src/frontend/anonymous/theme/anonymousTheme.ts in hovnani-web):
 * primary #7A5195 / #6151A3, dark greys #1F1F1F / #242424, Inter.
 * Component defaults are softened to feel like Joy UI (flat buttons, rounded inputs).
 */
const brand = {
  main: '#7A5195',
  dark: '#6151A3',
  light: '#A07BB8',
  contrastText: '#FFFFFF',
};

export const theme = createTheme({
  cssVariables: { colorSchemeSelector: 'data' },
  colorSchemes: {
    light: {
      palette: {
        primary: brand,
        secondary: { main: '#6151A3' },
        background: { default: '#FBFAFC', paper: '#FFFFFF' },
        text: { primary: '#1F1F1F', secondary: '#5C5466' },
        divider: 'rgba(31, 31, 31, 0.08)',
      },
    },
    dark: {
      palette: {
        primary: { ...brand, main: '#A07BB8', contrastText: '#1F1F1F' },
        secondary: { main: '#8F82C7' },
        background: { default: '#1F1F1F', paper: '#242424' },
        text: { primary: '#F2EFF5', secondary: '#B3ABBB' },
        divider: 'rgba(255, 255, 255, 0.08)',
      },
    },
  },
  shape: { borderRadius: 10 },
  typography: {
    fontFamily: '"Inter", "Noto Sans Armenian", system-ui, -apple-system, "Segoe UI", sans-serif',
    button: { textTransform: 'none', fontWeight: 600 },
    h1: { fontWeight: 700 },
    h2: { fontWeight: 700 },
    h3: { fontWeight: 700 },
    h4: { fontWeight: 700 },
    h5: { fontWeight: 600 },
    h6: { fontWeight: 600 },
  },
  components: {
    MuiButton: {
      defaultProps: { disableElevation: true },
      styleOverrides: { root: { borderRadius: 10, paddingInline: 16 } },
    },
    MuiTextField: { defaultProps: { fullWidth: true, size: 'medium' } },
    MuiOutlinedInput: { styleOverrides: { root: { borderRadius: 10 } } },
    MuiPaper: { styleOverrides: { root: { backgroundImage: 'none' } } },
    MuiChip: { styleOverrides: { root: { fontWeight: 500 } } },
    MuiTooltip: { defaultProps: { arrow: true } },
  },
});
