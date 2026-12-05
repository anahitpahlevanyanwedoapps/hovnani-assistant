import { useEffect, useRef, useState } from 'react';
import {
  Alert,
  AppBar,
  Box,
  Button,
  CircularProgress,
  Drawer,
  IconButton,
  Stack,
  Toolbar,
  Typography,
  useMediaQuery,
  useTheme,
} from '@mui/material';
import MenuIcon from '@mui/icons-material/Menu';
import { useNavigate, useParams } from 'react-router';
import { useTranslation } from 'react-i18next';
import { ApiError } from '@/api';
import { PreferencesMenu } from '@/components/common/PreferencesMenu';
import { DevModeBanner } from '@/components/common/DevModeBanner';
import { ConversationSidebar } from './ConversationSidebar';
import { Composer } from './Composer';
import { EmptyState } from './EmptyState';
import { AssistantBubble, ThinkingBubble, UserBubble } from './MessageBubble';
import { UserMenu } from './UserMenu';
import { useConversations, useMessages, useSendMessage } from './queries';

const SIDEBAR_WIDTH = 280;
// The model only sees the last 10 messages (backend HISTORY_LIMIT), so in longer chats earlier details get
// forgotten. From this many messages on, suggest starting a new chat.
const LONG_CONVERSATION_MESSAGES = 20;

export function ChatPage() {
  const { t, i18n } = useTranslation();
  const theme = useTheme();
  const isDesktop = useMediaQuery(theme.breakpoints.up('md'));
  const navigate = useNavigate();
  const { conversationId } = useParams();

  const [mobileOpen, setMobileOpen] = useState(false);
  const [draft, setDraft] = useState('');
  const [pending, setPending] = useState<{ content: string; conversationId?: string } | null>(null);
  // remember which conversation an error belongs to, so it disappears when you switch chats
  const [sendErrorState, setSendErrorState] = useState<{ cid?: string; message: string } | null>(null);
  const sendError = sendErrorState && sendErrorState.cid === conversationId ? sendErrorState.message : null;
  const setSendError = (message: string | null) => setSendErrorState(message ? { cid: conversationId, message } : null);

  const conversations = useConversations();
  const messagesQuery = useMessages(conversationId);
  const sendMutation = useSendMessage();
  const messages = conversationId ? (messagesQuery.data ?? []) : [];
  const showPending = !!pending && pending.conversationId === conversationId;
  const title = conversations.data?.find((c) => c.id === conversationId)?.title ?? t('app.tagline');

  // Closing the notice hides it until the next message in this conversation
  const [longNoticeDismissed, setLongNoticeDismissed] = useState<{ cid: string; count: number } | null>(null);
  const showLongNotice =
    !!conversationId &&
    messages.length >= LONG_CONVERSATION_MESSAGES &&
    !(longNoticeDismissed?.cid === conversationId && longNoticeDismissed.count === messages.length);

  // Keep the newest message in view
  const bottomRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [messages.length, showPending]);

  const send = async (text?: string) => {
    const content = (text ?? draft).trim();
    if (!content || sendMutation.isPending) return;
    setSendError(null);
    setDraft('');
    setPending({ content, conversationId });
    try {
      const language = i18n.language === 'en' ? 'en' : 'hy';
      const res = await sendMutation.mutateAsync({ conversationId, content, language });
      if (!conversationId) navigate(`/chat/${res.conversation.id}`, { replace: true });
    } catch (err) {
      setDraft(content); // give the text back so nothing is lost
      setSendError(err instanceof ApiError && err.code === 'network_error' ? t('errors.network') : t('chat.errorSend'));
    } finally {
      setPending(null);
    }
  };

  const sidebar = <ConversationSidebar onNavigate={() => setMobileOpen(false)} />;

  return (
    <Box sx={{ height: '100dvh', display: 'flex', flexDirection: 'column', bgcolor: 'background.default' }}>
      <DevModeBanner />
      <Box sx={{ flex: 1, display: 'flex', minHeight: 0 }}>
        {/* Sidebar: permanent on desktop, slide-over on mobile */}
        <Drawer
          variant={isDesktop ? 'permanent' : 'temporary'}
          open={isDesktop || mobileOpen}
          onClose={() => setMobileOpen(false)}
          ModalProps={{ keepMounted: true }}
          sx={{
            width: isDesktop ? SIDEBAR_WIDTH : undefined,
            flexShrink: 0,
            '& .MuiDrawer-paper': {
              width: SIDEBAR_WIDTH,
              boxSizing: 'border-box',
              position: isDesktop ? 'relative' : 'fixed',
              borderRight: 1,
              borderColor: 'divider',
              bgcolor: 'background.paper',
            },
          }}
        >
          {sidebar}
        </Drawer>

        <Box sx={{ flex: 1, display: 'flex', flexDirection: 'column', minWidth: 0 }}>
          <AppBar
            position="static"
            color="inherit"
            elevation={0}
            sx={{ borderBottom: 1, borderColor: 'divider', bgcolor: 'background.default' }}
          >
            <Toolbar sx={{ gap: 1.5, minHeight: { xs: 56, sm: 60 } }}>
              {!isDesktop && (
                <IconButton edge="start" onClick={() => setMobileOpen(true)} aria-label={t('header.openMenu')}>
                  <MenuIcon />
                </IconButton>
              )}
              <Typography noWrap sx={{ flex: 1, fontWeight: 600, fontSize: 16 }}>
                {conversationId ? title : t('chat.newChat')}
              </Typography>
              <PreferencesMenu />
              <UserMenu />
            </Toolbar>
          </AppBar>

          {/* Messages */}
          <Box sx={{ flex: 1, overflowY: 'auto' }}>
            <Box sx={{ maxWidth: 780, mx: 'auto', px: { xs: 2, sm: 3 }, py: 3 }}>
              {conversationId && messagesQuery.isLoading && (
                <Box sx={{ display: 'grid', placeItems: 'center', py: 8 }}>
                  <CircularProgress size={28} />
                </Box>
              )}
              {conversationId && messagesQuery.isError && (
                <Alert
                  severity="error"
                  action={
                    <Button color="inherit" size="small" onClick={() => void messagesQuery.refetch()}>
                      {t('common.retry')}
                    </Button>
                  }
                >
                  {t('chat.errorLoad')}
                </Alert>
              )}
              {!conversationId && !showPending && <EmptyState onPick={(text) => void send(text)} />}

              <Stack spacing={3}>
                {messages.map((m, i) =>
                  m.role === 'user' ? (
                    <UserBubble key={m.id} message={m} />
                  ) : (
                    <AssistantBubble
                      key={m.id}
                      message={m}
                      // quick replies only on the newest message: once the user replied they are gone
                      onQuickReply={
                        i === messages.length - 1 && !showPending && !sendMutation.isPending
                          ? (text) => void send(text)
                          : undefined
                      }
                    />
                  ),
                )}
                {showPending && (
                  <>
                    <UserBubble message={{ content: pending.content }} pending />
                    <ThinkingBubble />
                  </>
                )}
              </Stack>
              <div ref={bottomRef} />
            </Box>
          </Box>

          {/* Composer */}
          <Box sx={{ maxWidth: 780, width: '100%', mx: 'auto', px: { xs: 1.5, sm: 3 }, pb: { xs: 1.5, sm: 2 } }}>
            {sendError && (
              <Alert
                severity="error"
                sx={{ mb: 1.5 }}
                action={
                  <Button color="inherit" size="small" onClick={() => void send()}>
                    {t('common.retry')}
                  </Button>
                }
                onClose={() => setSendError(null)}
              >
                {sendError}
              </Alert>
            )}
            {showLongNotice && !sendError && (
              <Alert
                severity="info"
                sx={{ mb: 1.5 }}
                action={
                  <Button color="inherit" size="small" onClick={() => navigate('/chat')}>
                    {t('chat.newChat')}
                  </Button>
                }
                onClose={() => setLongNoticeDismissed({ cid: conversationId, count: messages.length })}
              >
                {t('chat.longConversation')}
              </Alert>
            )}
            <Composer value={draft} onChange={setDraft} onSend={() => void send()} busy={sendMutation.isPending} />
          </Box>
        </Box>
      </Box>
    </Box>
  );
}
