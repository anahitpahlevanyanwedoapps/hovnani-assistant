import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, type ReviewQuery } from '@/api';

export const reviewKeys = {
  all: ['review'] as const,
  list: (q: ReviewQuery) => ['review', q.status, q.flag ?? 'all', q.page] as const,
};

export function useReviewList(query: ReviewQuery) {
  return useQuery({
    queryKey: reviewKeys.list(query),
    queryFn: () => api.admin.listReview(query),
    placeholderData: keepPreviousData,
  });
}

/** Marking one answer moves it from "open" to "reviewed", so every review list is refetched. */
export function useMarkReviewed() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, note }: { id: string; note?: string }) => api.admin.markReviewed(id, note),
    onSuccess: () => qc.invalidateQueries({ queryKey: reviewKeys.all }),
  });
}
