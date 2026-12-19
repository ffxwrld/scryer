import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';
import en from './locales/en.json';
import pl from './locales/pl.json';

export const LANGUAGE_STORAGE_KEY = 'scryer.language';

export type SupportedLanguage = 'en' | 'pl';

function readInitialLanguage(): SupportedLanguage {
  try {
    if (typeof window !== 'undefined' && window.localStorage) {
      const stored = window.localStorage.getItem(LANGUAGE_STORAGE_KEY);
      if (stored === 'pl' || stored === 'en') {
        return stored;
      }
    }
  } catch {
    // Ignore storage access errors in restricted contexts
  }
  return 'en';
}

const initialLanguage = readInitialLanguage();

void i18n.use(initReactI18next).init({
  resources: {
    en: { translation: en },
    pl: { translation: pl },
  },
  lng: initialLanguage,
  fallbackLng: 'en',
  supportedLngs: ['en', 'pl'],
  interpolation: {
    escapeValue: false,
  },
});

if (typeof document !== 'undefined') {
  document.documentElement.lang = initialLanguage;
}

i18n.on('languageChanged', (lng: string) => {
  const normalized: SupportedLanguage = lng === 'pl' ? 'pl' : 'en';
  try {
    if (typeof window !== 'undefined' && window.localStorage) {
      window.localStorage.setItem(LANGUAGE_STORAGE_KEY, normalized);
    }
  } catch {
    // Ignore storage access errors
  }
  if (typeof document !== 'undefined') {
    document.documentElement.lang = normalized;
  }
});

export { i18n };
export default i18n;
