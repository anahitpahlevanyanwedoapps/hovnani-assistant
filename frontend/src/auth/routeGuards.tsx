import { Navigate, Outlet, useLocation } from 'react-router';
import { FullPageSpinner } from '@/components/common/FullPageSpinner';
import { useAuth } from './useAuth';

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

/** Login/register pages — signed-in users are sent back where they wanted to go (or the chat). */
export function GuestRoute() {
  const { status } = useAuth();
  const location = useLocation();
  if (status === 'loading') return <FullPageSpinner />;
  if (status === 'authenticated') {
    const from = (location.state as { from?: unknown } | null)?.from;
    // only same-app chat paths — never an arbitrary/external URL (open redirect)
    const target = typeof from === 'string' && /^\/chat(\/[\w-]+)?$/.test(from) ? from : '/chat';
    return <Navigate to={target} replace />;
  }
  return <Outlet />;
}
