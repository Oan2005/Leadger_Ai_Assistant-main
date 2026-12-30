import {
  BadgeCheck,
  BarChart3,
  Building2,
  FileQuestion,
  FileText,
  Flag,
  Gauge,
  Inbox,
  LayoutDashboard,
  LifeBuoy,
  MessageSquareText,
  ScrollText,
  Send,
  UserRound,
  Users,
  type LucideIcon,
} from 'lucide-react';
import type { KnownRole, Role } from './api/types';
import { t } from './i18n';

/** Mirrors the backend guards in app/auth/user_auth.py (require_admin / require_hr_admin / get_current_user). */
export function normalizeRole(role: Role | null | undefined): KnownRole {
  const r = String(role ?? '').toLowerCase();
  return r === 'admin' || r === 'hr' ? r : 'employee';
}

export const ROLE_LABEL: Record<KnownRole, string> = {
  admin: /* i18n */ 'Administrator',
  hr: /* i18n */ 'HR',
  employee: /* i18n */ 'Employee',
};

export const ROLE_DESCRIPTION: Record<KnownRole, string> = {
  employee: /* i18n */ 'Can ask the assistant, send questions to HR and manage their own profile.',
  hr: /* i18n */ 'Employee access plus analytics, reading documents and the HR inbox.',
  admin: /* i18n */ 'Full control: documents, people, invitations, analytics and company settings.',
};

export const roleLabel = (role: KnownRole) => t(ROLE_LABEL[role]);
export const roleDescription = (role: KnownRole) => t(ROLE_DESCRIPTION[role]);

export const INVITABLE_ROLES: KnownRole[] = ['employee', 'hr', 'admin'];

export interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  roles: KnownRole[];
  section: 'workspace' | 'manage' | 'account';
}

export const NAV: NavItem[] = [
  { to: '/overview', label: /* i18n */ 'Overview', icon: LayoutDashboard, roles: ['admin', 'hr'], section: 'workspace' },
  { to: '/assistant', label: /* i18n */ 'Assistant', icon: MessageSquareText, roles: ['admin', 'hr', 'employee'], section: 'workspace' },
  { to: '/analytics', label: /* i18n */ 'Analytics', icon: BarChart3, roles: ['admin', 'hr'], section: 'workspace' },
  { to: '/flagged', label: /* i18n */ 'Flagged questions', icon: Flag, roles: ['admin', 'hr'], section: 'workspace' },
  { to: '/hr-inbox', label: /* i18n */ 'HR inbox', icon: Inbox, roles: ['admin', 'hr'], section: 'workspace' },
  { to: '/policy-gaps', label: /* i18n */ 'Missing policies', icon: FileQuestion, roles: ['admin', 'hr'], section: 'workspace' },
  { to: '/approved-answers', label: /* i18n */ 'Approved answers', icon: BadgeCheck, roles: ['admin', 'hr'], section: 'workspace' },
  { to: '/documents', label: /* i18n */ 'Documents', icon: FileText, roles: ['admin', 'hr'], section: 'manage' },
  { to: '/people', label: /* i18n */ 'People', icon: Users, roles: ['admin'], section: 'manage' },
  { to: '/invitations', label: /* i18n */ 'Invitations', icon: Send, roles: ['admin'], section: 'manage' },
  { to: '/settings/company', label: /* i18n */ 'Company', icon: Building2, roles: ['admin'], section: 'manage' },
  { to: '/settings/plan', label: /* i18n */ 'Plan & usage', icon: Gauge, roles: ['admin'], section: 'manage' },
  { to: '/audit-log', label: /* i18n */ 'Audit log', icon: ScrollText, roles: ['admin'], section: 'manage' },
  { to: '/requests', label: /* i18n */ 'My HR requests', icon: LifeBuoy, roles: ['admin', 'hr', 'employee'], section: 'account' },
  { to: '/profile', label: /* i18n */ 'Profile', icon: UserRound, roles: ['admin', 'hr', 'employee'], section: 'account' },
];

export const homePath = (role: KnownRole) => (role === 'employee' ? '/assistant' : '/overview');
