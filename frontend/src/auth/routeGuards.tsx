import { Navigate, Outlet, useLocation } from 'react-router';
import { FullPageSpinner } from '@/components/common/FullPageSpinner';
import type { User } from '@/api';
import { useAuth } from './useAuth';

/** Where a signed-in user starts: admins on the admin review page (they don't use the chat), others in the chat. */
export function homePath(user: User | null | undefined): string {
  return user?.isSuperuser ? '/admin/review' : '/chat';
}

/** Only for signed-in users. Remembers where the user wanted to go. */
export function ProtectedRoute() {
  const { status } = useAuth();
  const location = useLocation();
  if (status === 'loading') return <FullPageSpinner />;
  if (status === 'anonymous') return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  return <Outlet />;
}

/** Only for superusers (nest inside ProtectedRoute). Others see the chat; the backend enforces it anyway (403). */
export function AdminRoute() {
  const { user } = useAuth();
  if (!user?.isSuperuser) return <Navigate to="/chat" replace />;
  return <Outlet />;
}

/** "/": the signed-in user's start page (homePath), or the login page. */
export function HomeRedirect() {
  const { status, user } = useAuth();
  if (status === 'loading') return <FullPageSpinner />;
  if (status === 'anonymous') return <Navigate to="/login" replace />;
  return <Navigate to={homePath(user)} replace />;
}

// only same-app paths a user may have wanted before signing in — never an arbitrary/external URL (open redirect)
const CHAT_PATH = /^\/chat(\/[\w-]+)?$/;
const ADMIN_PATH = /^\/admin\/[\w-]+$/;

/** Login/register pages — signed-in users are sent back where they wanted to go (or their start page). */
export function GuestRoute() {
  const { status, user } = useAuth();
  const location = useLocation();
  if (status === 'loading') return <FullPageSpinner />;
  if (status === 'authenticated') {
    const from = (location.state as { from?: unknown } | null)?.from;
    const allowed = user?.isSuperuser ? ADMIN_PATH : CHAT_PATH;
    const target = typeof from === 'string' && allowed.test(from) ? from : homePath(user);
    return <Navigate to={target} replace />;
  }
  return <Outlet />;
}
