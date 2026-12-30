import { t } from '@/lib/i18n';
import { lazy, Suspense } from 'react';
import { createBrowserRouter, Outlet, RouterProvider } from 'react-router-dom';
import { HomeRedirect, PublicOnly, RequireAuth, RequireRole } from '@/lib/auth/guards';
import { AppShell } from '@/components/layout/AppShell';
import { FullPageLoader, Spinner } from '@/components/ui/Spinner';
import SignIn from '@/pages/auth/SignIn';
import Register from '@/pages/auth/Register';
import AcceptInvite from '@/pages/auth/AcceptInvite';
import ForgotPassword from '@/pages/auth/ForgotPassword';
import ResetPassword from '@/pages/auth/ResetPassword';
import SsoCallback from '@/pages/auth/SsoCallback';
import Assistant from '@/pages/Assistant';
import Profile from '@/pages/Profile';
import MyHrRequests from '@/pages/MyHrRequests';
import NotFound from '@/pages/NotFound';

const Overview = lazy(() => import('@/pages/admin/Overview'));
const Analytics = lazy(() => import('@/pages/admin/Analytics'));
const Documents = lazy(() => import('@/pages/admin/Documents'));
const People = lazy(() => import('@/pages/admin/People'));
const Invitations = lazy(() => import('@/pages/admin/Invitations'));
const CompanySettings = lazy(() => import('@/pages/admin/CompanySettings'));
const Flagged = lazy(() => import('@/pages/admin/Flagged'));
const HrInbox = lazy(() => import('@/pages/admin/HrInbox'));
const SlackCallback = lazy(() => import('@/pages/admin/SlackCallback'));
const PlanUsage = lazy(() => import('@/pages/admin/PlanUsage'));
const PolicyGaps = lazy(() => import('@/pages/admin/PolicyGaps'));
const ApprovedAnswers = lazy(() => import('@/pages/admin/ApprovedAnswers'));
const AuditLog = lazy(() => import('@/pages/admin/AuditLog'));
const AnalyticsReport = lazy(() => import('@/pages/reports/AnalyticsReport'));

function PageFallback() {
  return (
    <div className="flex justify-center py-24 text-primary">
      <Spinner label={t('Loading page')} />
    </div>
  );
}

const router = createBrowserRouter([
  {
    element: <PublicOnly />,
    children: [
      { path: '/sign-in', element: <SignIn /> },
      { path: '/register', element: <Register /> },
      { path: '/forgot-password', element: <ForgotPassword /> },
    ],
  },
  // Opened from the reset email, signed in or not.
  { path: '/reset-password', element: <ResetPassword /> },
  // Where Google or Microsoft sends people back to; it signs them in, so it can't be PublicOnly.
  { path: '/auth/callback', element: <SsoCallback /> },
  // The backend's invitation email links to /company/invite/validate?token=…, so both paths open the same page.
  { path: '/invite', element: <AcceptInvite /> },
  { path: '/company/invite/validate', element: <AcceptInvite /> },
  {
    element: <RequireAuth />,
    children: [
      // Printable report: its own page, without the app's sidebar and header.
      {
        element: <RequireRole roles={['admin', 'hr']} />,
        children: [
          {
            path: '/reports/analytics',
            element: (
              <Suspense fallback={<FullPageLoader />}>
                <AnalyticsReport />
              </Suspense>
            ),
          },
        ],
      },
      {
        element: <AppShell />,
        children: [
          { index: true, element: <HomeRedirect /> },
          { path: '/assistant', element: <Assistant /> },
          { path: '/profile', element: <Profile /> },
          { path: '/requests', element: <MyHrRequests /> },
          {
            element: (
              <Suspense fallback={<PageFallback />}>
                <Outlet />
              </Suspense>
            ),
            children: [
              {
                element: <RequireRole roles={['admin', 'hr']} />,
                children: [
                  { path: '/overview', element: <Overview /> },
                  { path: '/analytics', element: <Analytics /> },
                  { path: '/flagged', element: <Flagged /> },
                  { path: '/hr-inbox', element: <HrInbox /> },
                  { path: '/policy-gaps', element: <PolicyGaps /> },
                  { path: '/approved-answers', element: <ApprovedAnswers /> },
                  { path: '/documents', element: <Documents /> },
                ],
              },
              {
                element: <RequireRole roles={['admin']} />,
                children: [
                  { path: '/people', element: <People /> },
                  { path: '/invitations', element: <Invitations /> },
                  { path: '/settings/company', element: <CompanySettings /> },
                  // Where Slack sends an admin back to after they approve the app.
                  { path: '/settings/slack', element: <SlackCallback /> },
                  { path: '/settings/plan', element: <PlanUsage /> },
                  { path: '/audit-log', element: <AuditLog /> },
                ],
              },
            ],
          },
        ],
      },
    ],
  },
  { path: '*', element: <NotFound /> },
]);

export default function App() {
  return <RouterProvider router={router} fallbackElement={<FullPageLoader />} />;
}
