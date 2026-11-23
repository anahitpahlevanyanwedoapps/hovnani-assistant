import { useState, type ReactNode } from 'react';
import {
  Alert,
  AppBar,
  Box,
  Button,
  Card,
  CardContent,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  IconButton,
  MenuItem,
  Pagination,
  Stack,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Toolbar,
  Tooltip,
  Typography,
} from '@mui/material';
import ArrowBack from '@mui/icons-material/ArrowBack';
import ThumbUp from '@mui/icons-material/ThumbUp';
import ThumbDown from '@mui/icons-material/ThumbDown';
import CheckCircleOutlined from '@mui/icons-material/CheckCircleOutlined';
import { Link as RouterLink } from 'react-router';
import { useTranslation } from 'react-i18next';
import { REVIEW_FLAGS, type ReviewFlagFilter, type ReviewItem, type ReviewStatus } from '@/api';
import { PreferencesMenu } from '@/components/common/PreferencesMenu';
import { useNotify } from '@/components/common/Notifications';
import { CitationChip } from '@/features/chat/MessageBubble';
import { UserMenu } from '@/features/chat/UserMenu';
import { useMarkReviewed, useReviewList } from './queries';

const MAX_NOTE = 1000;
const FLAG_FILTERS: ReviewFlagFilter[] = [...REVIEW_FLAGS, 'feedback_down'];
// flags that mean something went wrong technically, shown in red; the rest in amber
const ERROR_FLAGS = new Set(['guardrail_error', 'emergency_check_error', 'retrieval_error', 'output_guardrail_error']);

function formatDate(iso: string, language: string) {
  return new Date(iso).toLocaleString(language === 'en' ? 'en-GB' : 'hy-AM', {
    dateStyle: 'medium',
    timeStyle: 'short',
  });
}

function FlagChip({ flag }: { flag: string }) {
  const { t } = useTranslation();
  const color = flag === 'not_covered' ? 'default' : ERROR_FLAGS.has(flag) ? 'error' : 'warning';
  return (
    <Tooltip title={t(`review.flagHelp.${flag}`, { defaultValue: '' })}>
      <Chip size="small" color={color} variant="outlined" label={t(`review.flags.${flag}`, { defaultValue: flag })} />
    </Tooltip>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <Box>
      <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600, display: 'block', mb: 0.5 }}>
        {label}
      </Typography>
      {children}
    </Box>
  );
}

function ReviewCard({ item, onReview }: { item: ReviewItem; onReview: (item: ReviewItem) => void }) {
  const { t, i18n } = useTranslation();
  return (
    <Card variant="outlined" sx={{ borderRadius: 3 }}>
      <CardContent>
        <Stack spacing={2}>
          <Stack direction="row" useFlexGap sx={{ flexWrap: 'wrap', gap: 1, alignItems: 'center' }}>
            <Typography variant="body2" sx={{ color: 'text.secondary', mr: 1 }}>
              {formatDate(item.createdAt, i18n.language)}
            </Typography>
            {item.status && <Chip size="small" label={t(`review.status.${item.status}`)} />}
            <Chip size="small" variant="outlined" label={item.collection ?? t('review.noCollection')} />
            {item.flags.map((f) => (
              <FlagChip key={f} flag={f} />
            ))}
          </Stack>

          <Field label={t('review.question')}>
            <Typography sx={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
              {item.question ?? t('review.questionMissing')}
            </Typography>
          </Field>

          <Field label={t('review.answer')}>
            <Typography sx={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word', fontSize: 15, lineHeight: 1.6 }}>
              {item.answer}
            </Typography>
          </Field>

          {item.citations.length > 0 && (
            <Field label={t('chat.sources')}>
              <Stack direction="row" useFlexGap sx={{ flexWrap: 'wrap', gap: 0.75 }}>
                {item.citations.map((c) => (
                  <CitationChip key={c.id} c={c} />
                ))}
              </Stack>
            </Field>
          )}

          <Field label={t('review.rating')}>
            {item.feedback ? (
              <Stack direction="row" spacing={1} sx={{ alignItems: 'flex-start' }}>
                {item.feedback.rating === 'up' ? (
                  <ThumbUp fontSize="small" color="success" />
                ) : (
                  <ThumbDown fontSize="small" color="error" />
                )}
                <Typography variant="body2" sx={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
                  {item.feedback.comment ?? ''}
                </Typography>
              </Stack>
            ) : (
              <Typography variant="body2" sx={{ color: 'text.secondary' }}>
                {t('review.noRating')}
              </Typography>
            )}
          </Field>

          {item.reviewedAt ? (
            <Alert severity="success" icon={<CheckCircleOutlined />} sx={{ borderRadius: 2 }}>
              {t('review.reviewedOn', { date: formatDate(item.reviewedAt, i18n.language) })}
              {item.reviewNote && (
                <Typography variant="body2" sx={{ mt: 0.5, whiteSpace: 'pre-wrap' }}>
                  {item.reviewNote}
                </Typography>
              )}
            </Alert>
          ) : (
            <Box>
              {item.reviewNote && (
                <Typography variant="body2" sx={{ color: 'text.secondary', mb: 1, whiteSpace: 'pre-wrap' }}>
                  {t('review.previousNote')}: {item.reviewNote}
                </Typography>
              )}
              <Button variant="contained" size="small" onClick={() => onReview(item)}>
                {t('review.markReviewed')}
              </Button>
            </Box>
          )}
        </Stack>
      </CardContent>
    </Card>
  );
}

export function ReviewPage() {
  const { t } = useTranslation();
  const notify = useNotify();
  const [status, setStatus] = useState<ReviewStatus>('open');
  const [flag, setFlag] = useState<ReviewFlagFilter | ''>('');
  const [page, setPage] = useState(1);
  const [reviewing, setReviewing] = useState<ReviewItem | null>(null);
  const [note, setNote] = useState('');

  const list = useReviewList({ status, flag: flag || undefined, page });
  const mark = useMarkReviewed();
  const pageCount = list.data ? Math.max(1, Math.ceil(list.data.total / list.data.pageSize)) : 1;

  const submitReview = async () => {
    if (!reviewing) return;
    try {
      await mark.mutateAsync({ id: reviewing.id, note: note.trim() || undefined });
      notify(t('review.marked'));
      setReviewing(null);
      setNote('');
    } catch {
      notify(t('errors.generic'), 'error');
    }
  };

  return (
    <Box sx={{ minHeight: '100dvh', bgcolor: 'background.default' }}>
      <AppBar
        position="sticky"
        color="inherit"
        elevation={0}
        sx={{ borderBottom: 1, borderColor: 'divider', bgcolor: 'background.default' }}
      >
        <Toolbar sx={{ gap: 1.5, minHeight: { xs: 56, sm: 60 } }}>
          <Tooltip title={t('review.backToChat')}>
            <IconButton edge="start" component={RouterLink} to="/chat" aria-label={t('review.backToChat')}>
              <ArrowBack />
            </IconButton>
          </Tooltip>
          <Typography noWrap sx={{ flex: 1, fontWeight: 600, fontSize: 16 }}>
            {t('review.title')}
          </Typography>
          <PreferencesMenu />
          <UserMenu />
        </Toolbar>
      </AppBar>

      <Box sx={{ maxWidth: 900, mx: 'auto', px: { xs: 2, sm: 3 }, py: 3 }}>
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} sx={{ mb: 3, alignItems: { sm: 'center' } }}>
          <ToggleButtonGroup
            exclusive
            size="small"
            value={status}
            onChange={(_, v: ReviewStatus | null) => {
              if (v) {
                setStatus(v);
                setPage(1);
              }
            }}
          >
            <ToggleButton value="open">{t('review.open')}</ToggleButton>
            <ToggleButton value="reviewed">{t('review.reviewed')}</ToggleButton>
          </ToggleButtonGroup>
          <TextField
            select
            size="small"
            label={t('review.flagFilter')}
            value={flag}
            onChange={(e) => {
              setFlag(e.target.value as ReviewFlagFilter | '');
              setPage(1);
            }}
            sx={{ minWidth: 240 }}
          >
            <MenuItem value="">{t('review.allFlagged')}</MenuItem>
            {FLAG_FILTERS.map((f) => (
              <MenuItem key={f} value={f}>
                {t(`review.flags.${f}`)}
              </MenuItem>
            ))}
          </TextField>
          <Box sx={{ flex: 1 }} />
          {list.data && (
            <Typography variant="body2" sx={{ color: 'text.secondary' }}>
              {t('review.total', { count: list.data.total })}
            </Typography>
          )}
        </Stack>

        {list.isLoading && (
          <Box sx={{ display: 'grid', placeItems: 'center', py: 8 }}>
            <CircularProgress size={28} />
          </Box>
        )}
        {list.isError && (
          <Alert
            severity="error"
            action={
              <Button color="inherit" size="small" onClick={() => void list.refetch()}>
                {t('common.retry')}
              </Button>
            }
          >
            {t('review.errorLoad')}
          </Alert>
        )}
        {list.data && list.data.items.length === 0 && (
          <Typography sx={{ color: 'text.secondary', textAlign: 'center', py: 8 }}>{t('review.empty')}</Typography>
        )}

        <Stack spacing={2}>
          {list.data?.items.map((item) => (
            <ReviewCard key={item.id} item={item} onReview={setReviewing} />
          ))}
        </Stack>

        {pageCount > 1 && (
          <Box sx={{ display: 'flex', justifyContent: 'center', mt: 3 }}>
            <Pagination count={pageCount} page={page} onChange={(_, p) => setPage(p)} color="primary" />
          </Box>
        )}
      </Box>

      <Dialog open={!!reviewing} onClose={() => setReviewing(null)} fullWidth maxWidth="sm">
        <DialogTitle>{t('review.markReviewed')}</DialogTitle>
        <DialogContent>
          <TextField
            autoFocus
            fullWidth
            multiline
            minRows={3}
            sx={{ mt: 1 }}
            label={t('review.note')}
            value={note}
            onChange={(e) => setNote(e.target.value.slice(0, MAX_NOTE))}
            helperText={t('review.noteHelp')}
            slotProps={{ htmlInput: { maxLength: MAX_NOTE } }}
          />
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setReviewing(null)}>{t('common.cancel')}</Button>
          <Button variant="contained" onClick={() => void submitReview()} disabled={mark.isPending}>
            {t('review.markReviewed')}
          </Button>
        </DialogActions>
      </Dialog>
    </Box>
  );
}
