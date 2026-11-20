import { useState } from 'react';
import { Avatar, Box, Divider, IconButton, ListItemIcon, Menu, MenuItem, Tooltip, Typography } from '@mui/material';
import Logout from '@mui/icons-material/Logout';
import DevicesOther from '@mui/icons-material/DevicesOther';
import { useTranslation } from 'react-i18next';
import { useAuth } from '@/auth/useAuth';

function initials(name: string) {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0]!.toUpperCase())
    .join('');
}

export function UserMenu() {
  const { t } = useTranslation();
  const { user, logout, logoutAll } = useAuth();
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
  if (!user) return null;

  return (
    <>
      <Tooltip title={t('header.account')}>
        <IconButton onClick={(e) => setAnchor(e.currentTarget)} aria-label={t('header.account')} sx={{ p: 0.5 }}>
          <Avatar
            src={user.avatarUrl ?? undefined}
            sx={{ width: 34, height: 34, bgcolor: 'primary.main', fontSize: 14 }}
          >
            {initials(user.name || user.email)}
          </Avatar>
        </IconButton>
      </Tooltip>
      <Menu
        anchorEl={anchor}
        open={!!anchor}
        onClose={() => setAnchor(null)}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}
        transformOrigin={{ vertical: 'top', horizontal: 'right' }}
        slotProps={{ paper: { sx: { minWidth: 240 } } }}
      >
        <Box sx={{ px: 2, py: 1 }}>
          <Typography sx={{ fontWeight: 600 }}>{user.name}</Typography>
          <Typography variant="body2" sx={{ color: 'text.secondary' }}>
            {user.email}
          </Typography>
        </Box>
        <Divider />
        <MenuItem
          onClick={() => {
            setAnchor(null);
            void logout();
          }}
        >
          <ListItemIcon>
            <Logout fontSize="small" />
          </ListItemIcon>
          {t('auth.logout')}
        </MenuItem>
        <MenuItem
          onClick={() => {
            setAnchor(null);
            void logoutAll();
          }}
        >
          <ListItemIcon>
            <DevicesOther fontSize="small" />
          </ListItemIcon>
          {t('auth.logoutAll')}
        </MenuItem>
      </Menu>
    </>
  );
}
