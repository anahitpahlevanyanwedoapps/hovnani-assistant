import { useState } from 'react';
import { Alert, AlertTitle, Box, Chip, IconButton, Stack, Tooltip, Typography } from '@mui/material';
import MenuBookOutlined from '@mui/icons-material/MenuBookOutlined';
import AutoStoriesOutlined from '@mui/icons-material/AutoStoriesOutlined';
import ContentCopy from '@mui/icons-material/ContentCopy';
import Check from '@mui/icons-material/Check';
import { useTranslation } from 'react-i18next';
import type { Citation, Message } from '@/api';
import { LogoMark } from '@/components/common/Logo';
import { ConfidenceLabel, QuickReplies, UnderstoodCard } from './AnswerDetails';
import { FeedbackButtons } from './FeedbackButtons';

/** Only allow http(s) links from the backend — never javascript:, data:, etc. */
function safeUrl(url: string | null | undefined): string | null {
  if (!url) return null;
  try {
    const u = new URL(url);
    return u.protocol === 'https:' || u.protocol === 'http:' ? u.href : null;
  } catch {
    return null;
  }
}

export function CitationChip({ c }: { c: Citation }) {
  const { t } = useTranslation();
  const url = safeUrl(c.url);
  const label = c.page ? `${c.sourceTitle} · ${t('chat.page', { page: c.page })}` : c.sourceTitle;
  const icon = c.collection === 'faith' ? <AutoStoriesOutlined /> : <MenuBookOutlined />;
  const chip = (
    <Chip
      size="small"
      variant="outlined"
      icon={icon}
      label={label}
      clickable={!!url}
      {...(url ? { component: 'a', href: url, target: '_blank', rel: 'noopener noreferrer' } : {})}
      sx={{
        maxWidth: '100%',
        borderColor: 'divider',
        '& .MuiChip-label': { overflow: 'hidden', textOverflow: 'ellipsis' },
      }}
    />
  );
  return c.author ? <Tooltip title={c.author}>{chip}</Tooltip> : chip;
}

export function UserBubble({ message, pending }: { message: Pick<Message, 'content'>; pending?: boolean }) {
  return (
    <Box sx={{ display: 'flex', justifyContent: 'flex-end' }}>
      <Box
        sx={{
          maxWidth: '85%',
          bgcolor: 'primary.main',
          color: 'primary.contrastText',
          px: 2,
          py: 1.25,
          borderRadius: '18px 18px 4px 18px',
          whiteSpace: 'pre-wrap',
          wordBreak: 'break-word',
          opacity: pending ? 0.75 : 1,
          fontSize: 15,
          lineHeight: 1.55,
        }}
      >
        {message.content}
      </Box>
    </Box>
  );
}

interface AssistantProps {
  message: Message;
  /** set only while the quick replies may be used (newest message, nothing being sent) */
  onQuickReply?: (text: string) => void;
}

export function AssistantBubble({ message, onQuickReply }: AssistantProps) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState(false);
  const refused = message.status === 'refused' || message.status === 'blocked';
  const citations = message.citations ?? [];

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(message.content);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard blocked */
    }
  };

  return (
    <Stack direction="row" spacing={1.5} sx={{ alignItems: 'flex-start' }}>
      <Box sx={{ pt: 0.25 }}>
        <LogoMark size={28} />
      </Box>
      <Box sx={{ minWidth: 0, flex: 1 }}>
        {message.referral && (
          <Alert severity={message.referral.urgent ? 'error' : 'warning'} sx={{ mb: 1.5, borderRadius: 3 }}>
            <AlertTitle>{t('chat.referralTitle')}</AlertTitle>
            {t('chat.referralBody')}
          </Alert>
        )}
        <Typography
          component="div"
          sx={{
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-word',
            fontSize: 15,
            lineHeight: 1.65,
            color: refused ? 'text.secondary' : 'text.primary',
            fontStyle: refused ? 'italic' : 'normal',
          }}
        >
          {message.content}
        </Typography>

        {citations.length > 0 && (
          <Box sx={{ mt: 1.5 }}>
            <Typography variant="caption" sx={{ color: 'text.secondary', fontWeight: 600, display: 'block', mb: 0.75 }}>
              {t('chat.sources')}
            </Typography>
            <Stack direction="row" useFlexGap sx={{ flexWrap: 'wrap', gap: 0.75 }}>
              {citations.map((c) => (
                <CitationChip key={c.id} c={c} />
              ))}
            </Stack>
          </Box>
        )}

        {onQuickReply && !!message.quickReplies?.length && (
          <QuickReplies fact={message.askedFact} replies={message.quickReplies} onPick={onQuickReply} />
        )}
        <ConfidenceLabel confidence={message.confidence} sources={citations.length} />
        {!message.askedFact && <UnderstoodCard analysis={message.analysis} />}

        <Stack direction="row" spacing={0.5} sx={{ mt: 1, alignItems: 'center', ml: -0.75 }}>
          <Tooltip title={copied ? t('chat.copied') : t('chat.copy')}>
            <IconButton size="small" onClick={() => void copy()} aria-label={t('chat.copy')}>
              {copied ? <Check fontSize="small" /> : <ContentCopy fontSize="small" />}
            </IconButton>
          </Tooltip>
          <FeedbackButtons message={message} />
        </Stack>
      </Box>
    </Stack>
  );
}

export function ThinkingBubble() {
  const { t } = useTranslation();
  return (
    <Stack direction="row" spacing={1.5} sx={{ alignItems: 'center' }} role="status" aria-live="polite">
      <LogoMark size={28} />
      <Stack direction="row" spacing={0.5} sx={{ alignItems: 'center' }}>
        {[0, 1, 2].map((i) => (
          <Box
            key={i}
            sx={{
              width: 7,
              height: 7,
              borderRadius: '50%',
              bgcolor: 'primary.main',
              animation: 'pulse 1.2s infinite ease-in-out',
              animationDelay: `${i * 0.15}s`,
              '@keyframes pulse': {
                '0%, 80%, 100%': { opacity: 0.25, transform: 'scale(0.8)' },
                '40%': { opacity: 1, transform: 'scale(1)' },
              },
            }}
          />
        ))}
        <Typography variant="body2" sx={{ color: 'text.secondary', pl: 1 }}>
          {t('chat.thinking')}
        </Typography>
      </Stack>
    </Stack>
  );
}
