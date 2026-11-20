import { useMemo, useState } from 'react';
import {
  Box,
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogContentText,
  DialogTitle,
  IconButton,
  List,
  ListItemButton,
  ListItemText,
  ListSubheader,
  Skeleton,
  Stack,
  Tooltip,
  Typography,
} from '@mui/material';
import AddIcon from '@mui/icons-material/Add';
import DeleteOutline from '@mui/icons-material/DeleteOutlined';
import { NavLink, useNavigate, useParams } from 'react-router';
import { useTranslation } from 'react-i18next';
import type { Conversation } from '@/api';
import { Logo } from '@/components/common/Logo';
import { useNotify } from '@/components/common/Notifications';
import { useConversations, useDeleteConversation } from './queries';

type Group = 'today' | 'yesterday' | 'earlier';

function groupOf(iso: string): Group {
  const d = new Date(iso);
  const start = new Date();
  start.setHours(0, 0, 0, 0);
  if (d >= start) return 'today';
  start.setDate(start.getDate() - 1);
  if (d >= start) return 'yesterday';
  return 'earlier';
}

export function ConversationSidebar({ onNavigate }: { onNavigate?: () => void }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { conversationId } = useParams();
  const { data, isLoading } = useConversations();
  const deleteMutation = useDeleteConversation();
  const [toDelete, setToDelete] = useState<Conversation | null>(null);
  const notify = useNotify();

  const groups = useMemo(() => {
    const map: Record<Group, Conversation[]> = { today: [], yesterday: [], earlier: [] };
    for (const c of data ?? []) map[groupOf(c.updatedAt)].push(c);
    return (['today', 'yesterday', 'earlier'] as const).filter((g) => map[g].length).map((g) => [g, map[g]] as const);
  }, [data]);

  const confirmDelete = async () => {
    if (!toDelete) return;
    try {
      await deleteMutation.mutateAsync(toDelete.id);
      if (toDelete.id === conversationId) navigate('/chat');
      setToDelete(null);
    } catch {
      notify(t('errors.generic'), 'error');
    }
  };

  return (
    <Stack sx={{ height: '100%' }}>
      <Box sx={{ px: 2, pt: 2, pb: 1.5 }}>
        <Logo />
      </Box>
      <Box sx={{ px: 1.5, pb: 1 }}>
        <Button
          fullWidth
          variant="outlined"
          startIcon={<AddIcon />}
          component={NavLink}
          to="/chat"
          onClick={onNavigate}
          sx={{ justifyContent: 'flex-start', borderColor: 'divider' }}
        >
          {t('chat.newChat')}
        </Button>
      </Box>

      <Box sx={{ flex: 1, overflowY: 'auto', px: 1, pb: 2 }}>
        {isLoading && (
          <Stack spacing={1} sx={{ p: 1 }}>
            {[0, 1, 2].map((i) => (
              <Skeleton key={i} variant="rounded" height={36} />
            ))}
          </Stack>
        )}
        {!isLoading && !groups.length && (
          <Typography variant="body2" sx={{ color: 'text.secondary', px: 1.5, py: 2 }}>
            {t('chat.noConversations')}
          </Typography>
        )}
        {groups.map(([group, items]) => (
          <List
            key={group}
            dense
            subheader={
              <ListSubheader disableSticky sx={{ bgcolor: 'transparent', lineHeight: '32px', fontSize: 12 }}>
                {t(`chat.${group}`)}
              </ListSubheader>
            }
          >
            {items.map((c) => (
              <ListItemButton
                key={c.id}
                component={NavLink}
                to={`/chat/${c.id}`}
                onClick={onNavigate}
                selected={c.id === conversationId}
                sx={{
                  borderRadius: 2,
                  pr: 0.5,
                  '& .delete-btn': { opacity: 0 },
                  '&:hover .delete-btn, &.Mui-selected .delete-btn, & .delete-btn:focus-visible': { opacity: 1 },
                }}
              >
                <ListItemText
                  primary={c.title || t('chat.untitled')}
                  slotProps={{ primary: { noWrap: true, sx: { fontSize: 14 } } }}
                />
                <Tooltip title={t('chat.delete')}>
                  <IconButton
                    className="delete-btn"
                    size="small"
                    aria-label={t('chat.delete')}
                    onClick={(e) => {
                      e.preventDefault();
                      e.stopPropagation();
                      setToDelete(c);
                    }}
                  >
                    <DeleteOutline fontSize="small" />
                  </IconButton>
                </Tooltip>
              </ListItemButton>
            ))}
          </List>
        ))}
      </Box>

      <Dialog open={!!toDelete} onClose={() => setToDelete(null)}>
        <DialogTitle>{t('chat.deleteConfirmTitle')}</DialogTitle>
        <DialogContent>
          <DialogContentText>{t('chat.deleteConfirmBody')}</DialogContentText>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setToDelete(null)} color="inherit">
            {t('common.cancel')}
          </Button>
          <Button
            color="error"
            variant="contained"
            loading={deleteMutation.isPending}
            onClick={() => void confirmDelete()}
          >
            {t('chat.delete')}
          </Button>
        </DialogActions>
      </Dialog>
    </Stack>
  );
}
