import { createTheme } from '@mui/material/styles';

// Parth's colours from the first UI: MUI blue for his messages, light blue for the assistant.
export const BRAND = {
  blue: '#1976D2',
  blueDark: '#1565C0',
  assistantBubble: '#bed5ec',
  sidebar: '#eef4fb',
  sidebarGradient: 'linear-gradient(180deg, #cfe3f6 0%, #e3eefa 45%, #f7fafd 85%, #ffffff 100%)',
  softButton: '#eef2f7',
  sidebarHover: 'rgba(25, 118, 210, 0.08)',
  sidebarActive: 'rgba(25, 118, 210, 0.14)',
  border: '#dbe5f1',
};

const theme = createTheme({
  palette: {
    primary: { main: BRAND.blue, dark: BRAND.blueDark },
    background: { default: '#ffffff' },
    text: { primary: '#1f2937', secondary: '#64748b' },
  },
  shape: { borderRadius: 10 },
  typography: {
    fontFamily: 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif',
    button: { textTransform: 'none', fontWeight: 600 },
  },
  components: {
    MuiButton: { defaultProps: { disableElevation: true } },
    MuiDialog: { styleOverrides: { paper: { borderRadius: 16 } } },
    MuiTooltip: { defaultProps: { arrow: true } },
  },
});

export default theme;
