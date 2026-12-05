import { useState } from 'react';
import { Box, ButtonBase, Chip, Collapse, Stack, Typography } from '@mui/material';
import ExpandMore from '@mui/icons-material/ExpandMore';
import CheckCircleOutline from '@mui/icons-material/CheckCircleOutlineOutlined';
import ErrorOutline from '@mui/icons-material/ErrorOutlineOutlined';
import InfoOutlined from '@mui/icons-material/InfoOutlined';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import type { Analysis, AskedFact, Confidence } from '@/api';

/** Small, quiet line under an answer: how well the sources support it. Nothing for `null`. */
export function ConfidenceLabel({ confidence, sources }: { confidence?: Confidence | null; sources: number }) {
  const { t } = useTranslation();
  if (!confidence) return null;
  const weak = confidence === 'low';
  const icon =
    confidence === 'none' ? (
      <InfoOutlined sx={{ fontSize: 15 }} />
    ) : weak ? (
      <ErrorOutline sx={{ fontSize: 15, color: 'warning.main' }} />
    ) : (
      <CheckCircleOutline sx={{ fontSize: 15, color: 'success.main' }} />
    );
  const text =
    confidence === 'none'
      ? t('chat.confidence.none')
      : weak
        ? t('chat.confidence.low')
        : t('chat.confidence.sources', { count: sources });
  return (
    <Stack direction="row" spacing={0.75} sx={{ mt: 1, alignItems: 'center', color: 'text.secondary' }}>
      {icon}
      <Typography variant="caption">{text}</Typography>
    </Stack>
  );
}

/** Chips with the answers to the assistant's age / grade question; tapping one sends it. */
export function QuickReplies({
  fact,
  replies,
  onPick,
}: {
  fact?: AskedFact | null;
  replies: string[];
  onPick: (text: string) => void;
}) {
  const { t } = useTranslation();
  return (
    <Box sx={{ mt: 1.5 }}>
      <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600, display: 'block', mb: 0.75 }}>
        {fact === 'grade' ? t('chat.quickReplies.grade') : t('chat.quickReplies.age')}
      </Typography>
      <Stack direction="row" useFlexGap sx={{ flexWrap: 'wrap', gap: 0.75 }}>
        {replies.map((r) => (
          <Chip key={r} label={r} clickable color="primary" variant="outlined" onClick={() => onPick(r)} />
        ))}
      </Stack>
    </Box>
  );
}

function ageText(age: number, t: TFunction): string {
  if (age < 1) return t('chat.understood.ageMonths', { count: Math.max(1, Math.round(age * 12)) });
  return t('chat.understood.ageYears', { count: Math.round(age * 10) / 10 });
}

/** "I understood": what the analysis extracted. Collapsed by default; empty fields are never shown. */
export function UnderstoodCard({ analysis }: { analysis?: Analysis | null }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  if (!analysis) return null;

  const rows: { label: string; value: string }[] = [];
  if (analysis.child_age != null) rows.push({ label: t('chat.understood.age'), value: ageText(analysis.child_age, t) });
  if (analysis.age_group)
    rows.push({ label: t('chat.understood.ageGroup'), value: t(`chat.understood.groups.${analysis.age_group}`) });
  if (analysis.grade != null) rows.push({ label: t('chat.understood.grade'), value: String(analysis.grade) });
  if (analysis.topic?.trim()) rows.push({ label: t('chat.understood.topic'), value: analysis.topic });
  if (analysis.context?.length) rows.push({ label: t('chat.understood.context'), value: analysis.context.join('; ') });
  if (analysis.already_tried?.length)
    rows.push({ label: t('chat.understood.alreadyTried'), value: analysis.already_tried.join('; ') });
  if (rows.length === 0) return null;

  return (
    <Box sx={{ mt: 1 }}>
      <ButtonBase
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        sx={{ borderRadius: 1, px: 0.5, py: 0.25, ml: -0.5, color: 'text.secondary', gap: 0.25 }}
      >
        <Typography variant="caption" sx={{ fontWeight: 600 }}>
          {t('chat.understood.title')}
        </Typography>
        <ExpandMore sx={{ fontSize: 18, transition: 'transform .15s', transform: open ? 'rotate(180deg)' : 'none' }} />
      </ButtonBase>
      <Collapse in={open} unmountOnExit>
        <Box
          component="dl"
          sx={{
            m: 0,
            mt: 0.75,
            p: 1.5,
            borderRadius: 2,
            border: 1,
            borderColor: 'divider',
            bgcolor: 'background.paper',
            display: 'grid',
            gridTemplateColumns: 'auto 1fr',
            columnGap: 1.5,
            rowGap: 0.5,
          }}
        >
          {rows.map((r) => (
            <Box key={r.label} sx={{ display: 'contents' }}>
              <Typography component="dt" variant="caption" sx={{ color: 'text.secondary' }}>
                {r.label}
              </Typography>
              <Typography component="dd" variant="caption" sx={{ m: 0, wordBreak: 'break-word' }}>
                {r.value}
              </Typography>
            </Box>
          ))}
        </Box>
      </Collapse>
    </Box>
  );
}
