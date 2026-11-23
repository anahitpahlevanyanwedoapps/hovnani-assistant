import { useState } from 'react';
import {
  Button,
  Dialog,
  DialogActions,
  DialogContent,
  DialogContentText,
  DialogTitle,
  IconButton,
  TextField,
  Tooltip,
} from '@mui/material';
import ThumbUpOutlined from '@mui/icons-material/ThumbUpOutlined';
import ThumbUp from '@mui/icons-material/ThumbUp';
import ThumbDownOutlined from '@mui/icons-material/ThumbDownOutlined';
import ThumbDown from '@mui/icons-material/ThumbDown';
import { useTranslation } from 'react-i18next';
import type { Message, Rating } from '@/api';
import { useNotify } from '@/components/common/Notifications';
import { useSendFeedback } from './queries';

const MAX_COMMENT = 500;

/** 👍 sends right away; 👎 first asks for an optional comment. */
export function FeedbackButtons({ message }: { message: Message }) {
  const { t } = useTranslation();
  const notify = useNotify();
  const mutation = useSendFeedback(message.conversationId);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [comment, setComment] = useState('');
  const current = message.feedback ?? null;

  const send = async (rating: Rating, text?: string) => {
    try {
      await mutation.mutateAsync({ messageId: message.id, rating, ...(text?.trim() ? { comment: text.trim() } : {}) });
      notify(t('feedback.thanks'));
      return true;
    } catch {
      notify(t('feedback.error'), 'error');
      return false;
    }
  };

  const submitDown = async () => {
    if (await send('down', comment)) {
      setDialogOpen(false);
      setComment('');
    }
  };

  return (
    <>
      <Tooltip title={t('feedback.helpful')}>
        <span>
          <IconButton
            size="small"
            onClick={() => void send('up')}
            disabled={mutation.isPending || current === 'up'}
            aria-label={t('feedback.helpful')}
            aria-pressed={current === 'up'}
            color={current === 'up' ? 'primary' : 'default'}
          >
            {current === 'up' ? <ThumbUp fontSize="small" /> : <ThumbUpOutlined fontSize="small" />}
          </IconButton>
        </span>
      </Tooltip>
      <Tooltip title={t('feedback.notHelpful')}>
        <span>
          <IconButton
            size="small"
            onClick={() => setDialogOpen(true)}
            disabled={mutation.isPending}
            aria-label={t('feedback.notHelpful')}
            aria-pressed={current === 'down'}
            color={current === 'down' ? 'primary' : 'default'}
          >
            {current === 'down' ? <ThumbDown fontSize="small" /> : <ThumbDownOutlined fontSize="small" />}
          </IconButton>
        </span>
      </Tooltip>

      <Dialog open={dialogOpen} onClose={() => setDialogOpen(false)} fullWidth maxWidth="sm">
        <DialogTitle>{t('feedback.dialogTitle')}</DialogTitle>
        <DialogContent>
          <DialogContentText sx={{ mb: 2 }}>{t('feedback.dialogBody')}</DialogContentText>
          <TextField
            autoFocus
            fullWidth
            multiline
            minRows={3}
            value={comment}
            onChange={(e) => setComment(e.target.value.slice(0, MAX_COMMENT))}
            placeholder={t('feedback.commentPlaceholder')}
            helperText={`${comment.length}/${MAX_COMMENT}`}
            slotProps={{ htmlInput: { maxLength: MAX_COMMENT } }}
          />
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setDialogOpen(false)}>{t('common.cancel')}</Button>
          <Button variant="contained" onClick={() => void submitDown()} disabled={mutation.isPending}>
            {t('feedback.send')}
          </Button>
        </DialogActions>
      </Dialog>
    </>
  );
}
