import {
  BarChart3,
  Building2,
  FileText,
  Inbox,
  LayoutDashboard,
  LifeBuoy,
  MessageSquareText,
  Send,
  UserRound,
  Users,
  type LucideIcon,
} from 'lucide-react';
import type { KnownRole, Role } from './api/types';

/** Mirrors the backend guards in app/auth/user_auth.py (require_admin / require_hr_admin / get_current_user). */
export function normalizeRole(role: Role | null | undefined): KnownRole {
  const r = String(role ?? '').toLowerCase();
  return r === 'admin' || r === 'hr' ? r : 'employee';
}

export const ROLE_LABEL: Record<KnownRole, string> = {
  admin: 'Administrator',
  hr: 'HR',
  employee: 'Employee',
};

export const ROLE_DESCRIPTION: Record<KnownRole, string> = {
  employee: 'Can ask the assistant, send questions to HR and manage their own profile.',
  hr: 'Employee access plus analytics, knowledge-base usage and the HR inbox.',
  admin: 'Full control: documents, people, invitations, analytics and company settings.',
};

export const INVITABLE_ROLES: KnownRole[] = ['employee', 'hr', 'admin'];

export interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  roles: KnownRole[];
  section: 'workspace' | 'manage' | 'account';
}

export const NAV: NavItem[] = [
  { to: '/overview', label: 'Overview', icon: LayoutDashboard, roles: ['admin', 'hr'], section: 'workspace' },
  { to: '/assistant', label: 'Assistant', icon: MessageSquareText, roles: ['admin', 'hr', 'employee'], section: 'workspace' },
  { to: '/analytics', label: 'Analytics', icon: BarChart3, roles: ['admin', 'hr'], section: 'workspace' },
  { to: '/hr-inbox', label: 'HR inbox', icon: Inbox, roles: ['admin', 'hr'], section: 'workspace' },
  { to: '/documents', label: 'Documents', icon: FileText, roles: ['admin'], section: 'manage' },
  { to: '/people', label: 'People', icon: Users, roles: ['admin'], section: 'manage' },
  { to: '/invitations', label: 'Invitations', icon: Send, roles: ['admin'], section: 'manage' },
  { to: '/settings/company', label: 'Company', icon: Building2, roles: ['admin'], section: 'manage' },
  { to: '/requests', label: 'My HR requests', icon: LifeBuoy, roles: ['admin', 'hr', 'employee'], section: 'account' },
  { to: '/profile', label: 'Profile', icon: UserRound, roles: ['admin', 'hr', 'employee'], section: 'account' },
];

export const homePath = (role: KnownRole) => (role === 'employee' ? '/assistant' : '/overview');
