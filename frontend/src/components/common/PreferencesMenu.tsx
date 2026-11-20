import { useState } from 'react';
import { IconButton, ListItemIcon, ListItemText, ListSubheader, Menu, MenuItem, Tooltip } from '@mui/material';
import { useColorScheme } from '@mui/material/styles';
import TranslateIcon from '@mui/icons-material/Translate';
import LightModeOutlined from '@mui/icons-material/LightModeOutlined';
import DarkModeOutlined from '@mui/icons-material/DarkModeOutlined';
import SettingsBrightnessOutlined from '@mui/icons-material/SettingsBrightnessOutlined';
import Check from '@mui/icons-material/Check';
import { useTranslation } from 'react-i18next';

const LANGS = [
  { code: 'hy', label: 'Հայերեն' },
  { code: 'en', label: 'English' },
] as const;

/** Language + light/dark switch, shared by the auth screens and the chat header. */
export function PreferencesMenu() {
  const { t, i18n } = useTranslation();
  const { mode, setMode } = useColorScheme();
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);

  const modes = [
    { value: 'light', label: t('header.themeLight'), icon: <LightModeOutlined fontSize="small" /> },
    { value: 'dark', label: t('header.themeDark'), icon: <DarkModeOutlined fontSize="small" /> },
    { value: 'system', label: t('header.themeSystem'), icon: <SettingsBrightnessOutlined fontSize="small" /> },
  ] as const;

  return (
    <>
      <Tooltip title={`${t('header.language')} · ${t('header.theme')}`}>
        <IconButton onClick={(e) => setAnchor(e.currentTarget)} aria-label={t('header.language')}>
          <TranslateIcon />
        </IconButton>
      </Tooltip>
      <Menu
        anchorEl={anchor}
        open={!!anchor}
        onClose={() => setAnchor(null)}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}
        transformOrigin={{ vertical: 'top', horizontal: 'right' }}
      >
        <ListSubheader sx={{ lineHeight: '32px' }}>{t('header.language')}</ListSubheader>
        {LANGS.map((l) => (
          <MenuItem key={l.code} onClick={() => void i18n.changeLanguage(l.code)} selected={i18n.language === l.code}>
            <ListItemIcon>{i18n.language === l.code && <Check fontSize="small" />}</ListItemIcon>
            <ListItemText>{l.label}</ListItemText>
          </MenuItem>
        ))}
        <ListSubheader sx={{ lineHeight: '32px' }}>{t('header.theme')}</ListSubheader>
        {modes.map((m) => (
          <MenuItem key={m.value} onClick={() => setMode(m.value)} selected={mode === m.value}>
            <ListItemIcon>{m.icon}</ListItemIcon>
            <ListItemText>{m.label}</ListItemText>
          </MenuItem>
        ))}
      </Menu>
    </>
  );
}
