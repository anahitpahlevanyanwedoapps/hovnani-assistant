import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';
import hy from './locales/hy.json';
import en from './locales/en.json';

export const SUPPORTED_LANGUAGES = ['hy', 'en'] as const;
export type Language = (typeof SUPPORTED_LANGUAGES)[number];

const STORAGE_KEY = 'assistant.lang';

function initialLanguage(): Language {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved && (SUPPORTED_LANGUAGES as readonly string[]).includes(saved)) return saved as Language;
  } catch {
    /* storage unavailable */
  }
  return 'hy'; // Armenian is the default, same as Hovnani
}

void i18n.use(initReactI18next).init({
  resources: { hy: { translation: hy }, en: { translation: en } },
  lng: initialLanguage(),
  fallbackLng: 'hy',
  interpolation: { escapeValue: false }, // React already escapes
});

i18n.on('languageChanged', (lng) => {
  document.documentElement.lang = lng;
  try {
    localStorage.setItem(STORAGE_KEY, lng);
  } catch {
    /* ignore */
  }
});
document.documentElement.lang = i18n.language;

export default i18n;
