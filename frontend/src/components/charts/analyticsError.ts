import { t } from '@/lib/i18n';
import { ApiError, errorMessage } from '@/lib/api/client';

// The analytics queries fail server-side until a company has at least one conversation (AVG over zero rows).
export function analyticsErrorMessage(err: unknown) {
  if (err instanceof ApiError && err.status >= 500) {
    return t('Analytics couldn’t be calculated. New workspaces see this until employees have asked their first question.');
  }
  return errorMessage(err);
}
