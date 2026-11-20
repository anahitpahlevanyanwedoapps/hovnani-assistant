import { useRef, type KeyboardEvent } from 'react';
import { Box, IconButton, InputBase, Paper, Tooltip, Typography } from '@mui/material';
import ArrowUpward from '@mui/icons-material/ArrowUpward';
import { useTranslation } from 'react-i18next';

export const MAX_MESSAGE_LENGTH = 2000;

interface Props {
  value: string;
  onChange: (v: string) => void;
  onSend: () => void;
  disabled?: boolean;
  busy?: boolean;
}

export function Composer({ value, onChange, onSend, disabled, busy }: Props) {
  const { t } = useTranslation();
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const canSend = !disabled && !busy && value.trim().length > 0 && value.length <= MAX_MESSAGE_LENGTH;
  const nearLimit = value.length > MAX_MESSAGE_LENGTH * 0.8;

  const onKeyDown = (e: KeyboardEvent) => {
    // Enter sends, Shift+Enter = new line; ignore while an IME is composing (Armenian/other keyboards)
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      if (canSend) onSend();
    }
  };

  return (
    <Box>
      <Paper
        variant="outlined"
        onClick={() => inputRef.current?.focus()}
        sx={{
          display: 'flex',
          alignItems: 'flex-end',
          gap: 1,
          pl: 2,
          pr: 1,
          py: 1,
          borderRadius: 4,
          cursor: 'text',
          transition: 'border-color .15s, box-shadow .15s',
          '&:focus-within': { borderColor: 'primary.main', boxShadow: '0 0 0 3px rgba(122, 81, 149, 0.15)' },
        }}
      >
        <InputBase
          inputRef={inputRef}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder={t('chat.placeholder')}
          disabled={disabled}
          multiline
          maxRows={8}
          autoFocus
          fullWidth
          sx={{ py: 0.75, fontSize: 15 }}
          slotProps={{ input: { 'aria-label': t('chat.placeholder'), maxLength: MAX_MESSAGE_LENGTH + 200 } }}
        />
        <Tooltip title={t('chat.send')}>
          <span>
            <IconButton
              onClick={onSend}
              disabled={!canSend}
              aria-label={t('chat.send')}
              sx={{
                bgcolor: 'primary.main',
                color: 'primary.contrastText',
                width: 36,
                height: 36,
                '&:hover': { bgcolor: 'primary.dark' },
                '&.Mui-disabled': { bgcolor: 'action.disabledBackground' },
              }}
            >
              <ArrowUpward fontSize="small" />
            </IconButton>
          </span>
        </Tooltip>
      </Paper>
      <Box sx={{ display: 'flex', justifyContent: 'space-between', gap: 2, mt: 0.75, px: 1 }}>
        <Typography variant="caption" sx={{ color: 'text.secondary' }}>
          {t('chat.disclaimer')}
        </Typography>
        {nearLimit && (
          <Typography
            variant="caption"
            sx={{ color: value.length > MAX_MESSAGE_LENGTH ? 'error.main' : 'text.secondary', flexShrink: 0 }}
          >
            {value.length}/{MAX_MESSAGE_LENGTH}
          </Typography>
        )}
      </Box>
    </Box>
  );
}
