import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, type Conversation, type FeedbackRequest, type Message, type SendMessageResponse } from '@/api';

export const chatKeys = {
  conversations: ['conversations'] as const,
  messages: (id: string) => ['messages', id] as const,
};

export function useConversations() {
  return useQuery({ queryKey: chatKeys.conversations, queryFn: () => api.chat.listConversations() });
}

export function useMessages(conversationId: string | undefined) {
  return useQuery({
    queryKey: chatKeys.messages(conversationId ?? 'none'),
    queryFn: () => api.chat.getMessages(conversationId!),
    enabled: !!conversationId,
  });
}

/** Writes the server response straight into the cache — no refetch needed. */
export function useSendMessage() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.chat.sendMessage,
    onSuccess: (res: SendMessageResponse) => {
      const { conversation, userMessage, assistantMessage } = res;
      qc.setQueryData<Message[]>(chatKeys.messages(conversation.id), (prev = []) => [
        ...prev,
        userMessage,
        assistantMessage,
      ]);
      qc.setQueryData<Conversation[]>(chatKeys.conversations, (prev = []) => [
        conversation,
        ...prev.filter((c) => c.id !== conversation.id),
      ]);
    },
  });
}

/** 👍 / 👎 on an answer; the rating is written into the cached message right away. */
export function useSendFeedback(conversationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ messageId, ...body }: { messageId: string } & FeedbackRequest) =>
      api.chat.sendFeedback(messageId, body),
    onSuccess: (res) => {
      qc.setQueryData<Message[]>(chatKeys.messages(conversationId), (prev = []) =>
        prev.map((m) => (m.id === res.messageId ? { ...m, feedback: res.rating } : m)),
      );
    },
  });
}

export function useDeleteConversation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.chat.deleteConversation,
    onSuccess: (_, id) => {
      qc.setQueryData<Conversation[]>(chatKeys.conversations, (prev = []) => prev.filter((c) => c.id !== id));
      qc.removeQueries({ queryKey: chatKeys.messages(id) });
    },
  });
}
