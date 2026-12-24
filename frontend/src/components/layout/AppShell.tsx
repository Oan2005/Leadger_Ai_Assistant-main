import { t } from '@/lib/i18n';
import { useEffect, useState } from 'react';
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { ChevronsUpDown, LogOut, Menu as MenuIcon, UserRound, X } from 'lucide-react';
import { cn } from '@/lib/cn';
import { useCurrentUser, useAuth } from '@/lib/auth/AuthProvider';
import { NAV, roleLabel } from '@/lib/roles';
import { companyName } from '@/lib/storage';
import { useStorage } from '@/lib/queries';
import { useEmailLanguageSync } from '@/lib/useEmailLanguageSync';
import { formatNumber } from '@/lib/format';
import { Avatar } from '@/components/ui/Avatar';
import { Menu, MenuContent, MenuItem, MenuLabel, MenuSeparator, MenuTrigger } from '@/components/ui/Menu';
import { Logo } from './Logo';
import { LanguageSwitcher } from '@/components/LanguageSwitcher';

const SECTION_LABEL = { workspace: /* i18n */ 'Workspace', manage: /* i18n */ 'Manage', account: /* i18n */ 'Account' } as const;

function StorageMeter() {
  const { data, isError } = useStorage();
  if (isError || !data) return null;
  const pct = data.percent;
  return (
    <NavLink to="/settings/company" className="mx-3 mb-3 block rounded-lg border border-line bg-surface px-3 py-3 hover:border-line-strong">
      <div className="flex items-baseline justify-between">
        <span className="eyebrow">{t('Knowledge base')}</span>
        <span className="font-mono text-2xs text-ink-3">{pct.toFixed(pct < 10 ? 1 : 0)}%</span>
      </div>
      <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-ink/[0.07]" role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct} aria-label={t('Knowledge base storage used')}>
        <div className={cn('h-full rounded-full', pct > 90 ? 'bg-danger' : pct > 75 ? 'bg-warn' : 'bg-accent')} style={{ width: `${Math.max(pct, 1.5)}%` }} />
      </div>
      <p className="mt-1.5 text-2xs text-ink-3">
        {data.limit
          ? t('{used} of {limit} chunks indexed', { used: formatNumber(data.used), limit: formatNumber(data.limit) })
          : t('{used} chunks indexed', { used: formatNumber(data.used) })}
      </p>
    </NavLink>
  );
}

function SidebarContent({ onNavigate }: { onNavigate?: () => void }) {
  const { user, role } = useCurrentUser();
  const workspace = companyName.get(user.company_id);
  const items = NAV.filter((n) => n.roles.includes(role));
  const sections = (['workspace', 'manage', 'account'] as const).filter((s) => items.some((i) => i.section === s));

  return (
    <div className="flex h-full flex-col">
      <div className="px-5 pb-4 pt-5">
        <Logo />
        <div className="mt-4 rounded-lg border border-line bg-surface px-3 py-2.5">
          <p className="truncate text-[13.5px] font-medium text-ink">{workspace ?? t('Your workspace')}</p>
          <p className="text-2xs text-ink-3">{t('{role} access', { role: roleLabel(role) })}</p>
        </div>
      </div>

      <nav className="flex-1 overflow-y-auto px-3 pb-4" aria-label={t('Main')}>
        {sections.map((section) => (
          <div key={section} className="mb-4">
            <p className="eyebrow px-2.5 pb-1.5">{t(SECTION_LABEL[section])}</p>
            <ul className="space-y-0.5">
              {items
                .filter((i) => i.section === section)
                .map((item) => (
                  <li key={item.to}>
                    <NavLink
                      to={item.to}
                      onClick={onNavigate}
                      className={({ isActive }) =>
                        cn(
                          'group flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-[14px] transition-colors',
                          isActive ? 'bg-primary text-primary-fg' : 'text-ink-2 hover:bg-ink/5 hover:text-ink',
                        )
                      }
                    >
                      <item.icon className="h-[17px] w-[17px] shrink-0" aria-hidden />
                      {t(item.label)}
                    </NavLink>
                  </li>
                ))}
            </ul>
          </div>
        ))}
      </nav>

      {role === 'admin' && <StorageMeter />}
    </div>
  );
}

function UserMenu() {
  const { user, role } = useCurrentUser();
  const { signOut } = useAuth();
  const navigate = useNavigate();
  return (
    <Menu>
      <MenuTrigger className="flex items-center gap-2.5 rounded-lg py-1 pe-2 ps-1 text-start hover:bg-ink/5" aria-label={t('Account menu')}>
        <Avatar name={user.full_name} seed={user.user_id} size="sm" />
        <span className="hidden min-w-0 sm:block">
          <span className="block max-w-[160px] truncate text-[13.5px] font-medium leading-tight text-ink">{user.full_name}</span>
          <span className="block text-2xs leading-tight text-ink-3">{roleLabel(role)}</span>
        </span>
        <ChevronsUpDown className="hidden h-3.5 w-3.5 text-ink-3 sm:block" aria-hidden />
      </MenuTrigger>
      <MenuContent>
        <MenuLabel>
          <p className="truncate text-[13.5px] font-medium text-ink">{user.full_name}</p>
          <p className="truncate text-[12px] text-ink-3">{user.email}</p>
        </MenuLabel>
        <MenuSeparator />
        <MenuItem icon={<UserRound />} onSelect={() => navigate('/profile')}>
          {t('Profile')}
        </MenuItem>
        <MenuItem icon={<LogOut />} onSelect={() => void signOut()}>
          {t('Sign out')}
        </MenuItem>
      </MenuContent>
    </Menu>
  );
}

export function AppShell() {
  const [drawer, setDrawer] = useState(false);
  const location = useLocation();
  const { role } = useCurrentUser();
  const current = NAV.find((n) => location.pathname.startsWith(n.to));
  useEmailLanguageSync(role);

  useEffect(() => setDrawer(false), [location.pathname]);
  useEffect(() => {
    if (!drawer) return;
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setDrawer(false);
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [drawer]);

  return (
    <div className="min-h-screen bg-canvas">
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:start-3 focus:top-3 focus:z-[70] focus:rounded-md focus:bg-surface focus:px-3 focus:py-2 focus:shadow-pop">
        {t('Skip to content')}
      </a>

      <aside className="fixed inset-y-0 start-0 z-30 hidden w-[256px] border-e border-line bg-sunken lg:block">
        <SidebarContent />
      </aside>

      {drawer && (
        <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true" aria-label={t('Navigation')}>
          <div className="absolute inset-0 bg-ink/30 animate-fade-in" onClick={() => setDrawer(false)} />
          <div className="absolute inset-y-0 start-0 w-[280px] max-w-[85vw] animate-slide-in border-e border-line bg-sunken shadow-pop rtl:animate-none">
            <button
              onClick={() => setDrawer(false)}
              className="absolute end-3 top-4 rounded-md p-1.5 text-ink-3 hover:bg-ink/5 hover:text-ink"
              aria-label={t('Close navigation')}
            >
              <X className="h-5 w-5" />
            </button>
            <SidebarContent onNavigate={() => setDrawer(false)} />
          </div>
        </div>
      )}

      <div className="lg:ps-[256px]">
        <header className="sticky top-0 z-20 flex h-[60px] items-center justify-between gap-3 border-b border-line bg-canvas/90 px-4 backdrop-blur sm:px-6 lg:px-10">
          <div className="flex min-w-0 items-center gap-2">
            <button
              onClick={() => setDrawer(true)}
              className="-ms-1.5 rounded-md p-1.5 text-ink-2 hover:bg-ink/5 lg:hidden"
              aria-label={t('Open navigation')}
              aria-expanded={drawer}
            >
              <MenuIcon className="h-5 w-5" />
            </button>
            <nav aria-label={t('Breadcrumb')} className="min-w-0">
              <ol className="flex items-center gap-2 text-[13px] text-ink-3">
                <li className="hidden sm:block">{role === 'employee' ? 'Leadger' : t('Workspace')}</li>
                {current && (
                  <>
                    <li className="hidden sm:block" aria-hidden>
                      /
                    </li>
                    <li className="truncate font-medium text-ink" aria-current="page">
                      {t(current.label)}
                    </li>
                  </>
                )}
              </ol>
            </nav>
          </div>
          <div className="flex items-center gap-1">
            <LanguageSwitcher />
            <UserMenu />
          </div>
        </header>

        <main id="main" className="px-4 pb-16 pt-8 sm:px-6 lg:px-10">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
