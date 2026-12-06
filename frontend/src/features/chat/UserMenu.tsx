import { useState } from 'react';
import { Avatar, Box, Divider, IconButton, ListItemIcon, Menu, MenuItem, Tooltip, Typography } from '@mui/material';
import Logout from '@mui/icons-material/Logout';
import RateReviewOutlined from '@mui/icons-material/RateReviewOutlined';
import DeleteOutline from '@mui/icons-material/DeleteOutlined';
import { Link as RouterLink } from 'react-router';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import type { UserMemory } from '@/api';
import { useAuth } from '@/auth/useAuth';
import { useClearMemory, useMemory } from './queries';

function initials(name: string) {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0]!.toUpperCase())
    .join('');
}

/** "Child's age: 4 years" / "8 months" / "3–6 years", or null when nothing is remembered. */
function childAgeText(memory: UserMemory | undefined, t: TFunction) {
  if (memory?.childAge != null) {
    return memory.childAge < 1
      ? t('memory.childAgeMonths', { age: Math.max(1, Math.round(memory.childAge * 12)) })
      : t('memory.childAgeYears', { age: Math.floor(memory.childAge) });
  }
  if (memory?.ageRange) return t('memory.childAgeYears', { age: memory.ageRange });
  return null;
}

export function UserMenu() {
  const { t } = useTranslation();
  const { user, logout } = useAuth();
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
  // fetched when the menu opens, so it is always fresh
  const memory = useMemory(!!user && !!anchor);
  const clearMemory = useClearMemory();
  if (!user) return null;
  const ageText = childAgeText(memory.data, t);

  return (
    <>
      <Tooltip title={t('header.account')}>
        <IconButton onClick={(e) => setAnchor(e.currentTarget)} aria-label={t('header.account')} sx={{ p: 0.5 }}>
          <Avatar sx={{ width: 34, height: 34, bgcolor: 'primary.main', fontSize: 14 }}>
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
        {ageText && (
          <Box>
            <Box sx={{ px: 2, pt: 1, maxWidth: 280 }}>
              <Typography variant="caption" sx={{ color: 'text.secondary' }}>
                {t('memory.title')}
              </Typography>
              <Typography variant="body2">{ageText}</Typography>
              <Typography variant="caption" sx={{ color: 'text.secondary', display: 'block' }}>
                {t('memory.hint')}
              </Typography>
              {clearMemory.isError && (
                <Typography variant="caption" sx={{ color: 'error.main', display: 'block' }}>
                  {t('memory.forgetFailed')}
                </Typography>
              )}
            </Box>
            <MenuItem disabled={clearMemory.isPending} onClick={() => clearMemory.mutate()}>
              <ListItemIcon>
                <DeleteOutline fontSize="small" />
              </ListItemIcon>
              {t('memory.forget')}
            </MenuItem>
            <Divider />
          </Box>
        )}
        {user.isSuperuser && (
          <MenuItem component={RouterLink} to="/admin/review" onClick={() => setAnchor(null)}>
            <ListItemIcon>
              <RateReviewOutlined fontSize="small" />
            </ListItemIcon>
            {t('review.link')}
          </MenuItem>
        )}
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
      </Menu>
    </>
  );
}
