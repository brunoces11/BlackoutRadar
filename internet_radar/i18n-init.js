document.getElementById('lang-pt').setAttribute('aria-current', String(!RadarI18n.english));
document.getElementById('lang-en').setAttribute('aria-current', String(RadarI18n.english));
document.getElementById('lang-pt').addEventListener('click', () => RadarI18n.switchLanguage('pt'));
document.getElementById('lang-en').addEventListener('click', () => RadarI18n.switchLanguage('en'));
RadarI18n.restoreExpandedCards();
RadarI18n.apply();
const criativaiCta = document.getElementById('criativai-cta');
if (criativaiCta && RadarI18n.english) criativaiCta.href = 'https://criativai.site/contact';
