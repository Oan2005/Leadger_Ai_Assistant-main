import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import {
  AsYouType,
  getCountries,
  getCountryCallingCode,
  isValidPhoneNumber,
  parsePhoneNumberFromString,
  type CountryCode,
} from 'libphonenumber-js';
import { Check, ChevronDown, Search } from 'lucide-react';
import { cn } from '@/lib/cn';
import { locale, t } from '@/lib/i18n';

/* ---------- Flags: one small SVG file per country, loaded only when shown ---------- */

const FLAG_URLS = import.meta.glob('/node_modules/country-flag-icons/3x2/*.svg', {
  eager: true,
  query: '?url',
  import: 'default',
}) as Record<string, string>;
const flagUrl = (code: CountryCode) => FLAG_URLS[`/node_modules/country-flag-icons/3x2/${code}.svg`];

export function Flag({ code, className }: { code: CountryCode; className?: string }) {
  const url = flagUrl(code);
  return url ? (
    <img src={url} alt="" aria-hidden loading="lazy" className={cn('h-3.5 w-[21px] shrink-0 rounded-[2px] object-cover shadow-[0_0_0_1px_rgb(0_0_0/0.08)]', className)} />
  ) : (
    <span className={cn('inline-block h-3.5 w-[21px] shrink-0 rounded-[2px] bg-ink/10', className)} aria-hidden />
  );
}

/* ---------- Countries ---------- */

/** Shown first: the region Leadger's customers are in. */
const SUGGESTED: CountryCode[] = ['JO', 'SA', 'AE', 'EG', 'KW', 'QA', 'BH', 'OM', 'IQ', 'PS', 'LB'];
export const DEFAULT_COUNTRY: CountryCode = 'JO';

interface Country {
  code: CountryCode;
  name: string;
  dial: string;
}

function countryList(): Country[] {
  let names: Intl.DisplayNames | null = null;
  try {
    names = new Intl.DisplayNames([locale(), 'en'], { type: 'region' });
  } catch {
    /* very old browsers */
  }
  return getCountries()
    .map((code) => ({ code, name: names?.of(code) ?? code, dial: `+${getCountryCallingCode(code)}` }))
    .sort((a, b) => a.name.localeCompare(b.name, locale()));
}

/** The browser's region (ar-SA → SA), when the phone library knows it. */
function browserCountry(): CountryCode | null {
  const known = new Set<string>(getCountries());
  for (const tag of typeof navigator !== 'undefined' ? navigator.languages ?? [navigator.language] : []) {
    const region = tag.split('-')[1]?.toUpperCase();
    if (region && known.has(region)) return region as CountryCode;
  }
  return null;
}

/** Splits a stored number ("+962791234567", or an older free-form one) into country and national digits. */
export function splitPhone(value: string | null | undefined, fallback: CountryCode = DEFAULT_COUNTRY) {
  const raw = (value ?? '').trim();
  if (!raw) return { country: browserCountry() ?? fallback, national: '' };
  const parsed = parsePhoneNumberFromString(raw, fallback);
  if (parsed?.country) return { country: parsed.country, national: parsed.nationalNumber };
  if (parsed) {
    // A calling code shared by several countries (+1, +7…): keep the digits, pick the main country.
    const main = getCountries().find((c) => getCountryCallingCode(c) === parsed.countryCallingCode);
    return { country: main ?? fallback, national: parsed.nationalNumber };
  }
  return { country: fallback, national: raw.replace(/\D/g, '') };
}

/** International format for display: "+962 7 9123 4567". Anything unparseable is shown as stored. */
export function formatPhone(value: string | null | undefined): string {
  if (!value) return '';
  const parsed = parsePhoneNumberFromString(value.trim());
  return parsed ? parsed.formatInternational() : value;
}

/** Validation for forms: '' when optional and empty. */
export function phoneNumberError(value: string, { optional = false } = {}): string | undefined {
  const { national } = splitPhone(value);
  if (!national) return optional ? undefined : t('Enter a phone number.');
  if (!isValidPhoneNumber(value)) return t('Enter a valid phone number for the selected country.');
  return undefined;
}

/* ---------- The field ---------- */

interface PhoneInputProps {
  /** E.164, e.g. "+962791234567". */
  value: string;
  onChange: (e164: string) => void;
  id?: string;
  'aria-invalid'?: boolean;
  'aria-describedby'?: string;
  disabled?: boolean;
  autoFocus?: boolean;
}

/** A country picker (flag + calling code, searchable) and the national number. Emits E.164. */
export function PhoneInput({ value, onChange, id, disabled, autoFocus, ...aria }: PhoneInputProps) {
  const initial = useMemo(() => splitPhone(value), []); // eslint-disable-line react-hooks/exhaustive-deps
  const [country, setCountry] = useState<CountryCode>(initial.country);
  const [national, setNational] = useState(initial.national);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const wrapper = useRef<HTMLDivElement>(null);
  const numberInput = useRef<HTMLInputElement>(null);
  const searchInput = useRef<HTMLInputElement>(null);
  const listId = useId();

  const countries = useMemo(countryList, []);
  const byCode = useMemo(() => new Map(countries.map((c) => [c.code, c])), [countries]);
  const selected = byCode.get(country)!;

  const options = useMemo(() => {
    const q = query.trim().toLowerCase().replace(/^\+/, '');
    if (!q) {
      const suggested = SUGGESTED.map((c) => byCode.get(c)).filter(Boolean) as Country[];
      return [...suggested, ...countries.filter((c) => !SUGGESTED.includes(c.code))];
    }
    return countries.filter(
      (c) => c.name.toLowerCase().includes(q) || c.code.toLowerCase() === q || c.dial.slice(1).startsWith(q),
    );
  }, [query, countries, byCode]);

  // Keep the outside value in sync when the form resets it.
  useEffect(() => {
    const current = national ? `${selected.dial}${national}` : '';
    if (value !== current) {
      const next = splitPhone(value, country);
      setCountry(next.country);
      setNational(next.national);
    }
  }, [value]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!open) return;
    setActive(0);
    searchInput.current?.focus();
    const onDown = (e: MouseEvent) => !wrapper.current?.contains(e.target as Node) && setOpen(false);
    document.addEventListener('mousedown', onDown);
    return () => document.removeEventListener('mousedown', onDown);
  }, [open]);

  function emit(code: CountryCode, digits: string) {
    onChange(digits ? `+${getCountryCallingCode(code)}${digits}` : '');
  }

  function choose(code: CountryCode) {
    setCountry(code);
    setOpen(false);
    setQuery('');
    emit(code, national);
    numberInput.current?.focus();
  }

  function onNumber(text: string) {
    // A pasted international number picks its country.
    if (text.trim().startsWith('+') || text.trim().startsWith('00')) {
      const parsed = parsePhoneNumberFromString(text.trim().replace(/^00/, '+'));
      if (parsed) {
        const code = parsed.country ?? country;
        setCountry(code);
        setNational(parsed.nationalNumber);
        emit(code, parsed.nationalNumber);
        return;
      }
    }
    // A national trunk 0 ("0791…") isn't part of the international number.
    const digits = text.replace(/\D/g, '').replace(/^0+/, '').slice(0, 15);
    setNational(digits);
    emit(country, digits);
  }

  function onListKey(e: KeyboardEvent) {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActive((i) => Math.min(i + 1, options.length - 1));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActive((i) => Math.max(i - 1, 0));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      if (options[active]) choose(options[active].code);
    } else if (e.key === 'Escape') {
      e.preventDefault();
      setOpen(false);
    }
  }

  useEffect(() => {
    document.getElementById(`${listId}-${active}`)?.scrollIntoView({ block: 'nearest' });
  }, [active, listId]);

  const display = national ? new AsYouType(country).input(national) : '';

  return (
    <div ref={wrapper} className="relative">
      {/* The number is always left-to-right, also in Arabic. */}
      <div
        dir="ltr"
        className={cn(
          'flex h-10 w-full overflow-hidden rounded-lg border bg-surface transition-[border-color,box-shadow] duration-150 focus-within:border-primary focus-within:ring-[3px] focus-within:ring-primary/15',
          aria['aria-invalid'] ? 'border-danger' : 'border-line-strong',
          disabled && 'bg-sunken',
        )}
      >
        <button
          type="button"
          disabled={disabled}
          onClick={() => setOpen((o) => !o)}
          className="flex shrink-0 items-center gap-1.5 border-e border-line bg-sunken px-2.5 text-[14px] text-ink hover:bg-ink/[0.04] disabled:cursor-not-allowed"
          aria-haspopup="listbox"
          aria-expanded={open}
          aria-label={t('Country code: {country} {dial}', { country: selected.name, dial: selected.dial })}
        >
          <Flag code={country} />
          <span className="tabular">{selected.dial}</span>
          <ChevronDown className="h-3.5 w-3.5 text-ink-3" aria-hidden />
        </button>
        <input
          ref={numberInput}
          id={id}
          type="tel"
          inputMode="tel"
          autoComplete="tel-national"
          autoFocus={autoFocus}
          disabled={disabled}
          value={display}
          onChange={(e) => onNumber(e.target.value)}
          placeholder={placeholderFor(country)}
          className="min-w-0 flex-1 bg-transparent px-3 text-[14.5px] text-ink placeholder:text-ink-3 focus:outline-none disabled:cursor-not-allowed disabled:text-ink-3"
          {...aria}
        />
      </div>

      {open && (
        <div className="absolute start-0 z-50 mt-1 w-[min(320px,100%)] min-w-[260px] rounded-lg border border-line bg-surface shadow-pop">
          <div className="flex items-center gap-2 border-b border-line px-3">
            <Search className="h-4 w-4 shrink-0 text-ink-3" aria-hidden />
            <input
              ref={searchInput}
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                setActive(0);
              }}
              onKeyDown={onListKey}
              placeholder={t('Search country or code')}
              className="h-10 w-full bg-transparent text-[14px] text-ink placeholder:text-ink-3 focus:outline-none"
              role="combobox"
              aria-expanded
              aria-controls={listId}
              aria-activedescendant={options[active] ? `${listId}-${active}` : undefined}
              aria-label={t('Search country or code')}
            />
          </div>
          <ul id={listId} role="listbox" className="max-h-64 overflow-y-auto py-1" aria-label={t('Countries')}>
            {options.length === 0 && <li className="px-3 py-2 text-[13px] text-ink-3">{t('No matching country')}</li>}
            {options.map((c, i) => (
              <li
                key={c.code}
                id={`${listId}-${i}`}
                role="option"
                aria-selected={c.code === country}
                onMouseEnter={() => setActive(i)}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => choose(c.code)}
                className={cn(
                  'flex cursor-pointer items-center gap-2.5 px-3 py-1.5 text-[13.5px]',
                  i === active ? 'bg-ink/5' : '',
                  !query && i === SUGGESTED.length - 1 && 'mb-1 border-b border-line pb-2',
                )}
              >
                <Flag code={c.code} />
                <span className="min-w-0 flex-1 truncate text-ink">{c.name}</span>
                <span dir="ltr" className="tabular text-ink-3">{c.dial}</span>
                {c.code === country && <Check className="h-3.5 w-3.5 text-primary" aria-hidden />}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

const EXAMPLES: Partial<Record<CountryCode, string>> = {
  JO: '7 9123 4567',
  SA: '50 123 4567',
  AE: '50 123 4567',
  EG: '100 123 4567',
  KW: '500 12345',
  QA: '3312 3456',
  BH: '3600 1234',
  OM: '9212 3456',
  IQ: '791 234 5678',
  PS: '599 123 456',
  LB: '71 123 456',
  US: '201 555 0123',
  GB: '7400 123456',
};
const placeholderFor = (c: CountryCode) => EXAMPLES[c] ?? '';
