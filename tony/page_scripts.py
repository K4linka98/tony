"""Scripts JavaScript executados na página para leitura estruturada.

Todos retornam listas pequenas (limitadas) para não estourar o contexto da IA.
"""

# Isto é JavaScript dentro de uma string Python: o navegador (Playwright) executa na página.
# VISIBLE_FN é colado no começo de cada script: "visible" diz se um elemento aparece na tela.
VISIBLE_FN = """
const visible = (el) => {
  if (!el || !el.getBoundingClientRect) return false;
  const r = el.getBoundingClientRect();
  const s = window.getComputedStyle(el);
  return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden' && s.opacity !== '0';
};
const clean = (t) => (t || '').replace(/\\s+/g, ' ').trim();
"""

# Cada script devolve uma lista PEQUENA (.slice limita): páginas grandes estourariam o contexto da IA.
TEXT = """
() => {""" + VISIBLE_FN + """
  return clean(document.body ? document.body.innerText : '').slice(0, 20000);
}
"""

LINKS = """
() => {""" + VISIBLE_FN + """
  return Array.from(document.querySelectorAll('a[href]'))
    .filter(visible)
    .map((a) => ({ text: clean(a.innerText || a.getAttribute('aria-label') || a.title), href: a.href }))
    .filter((l) => l.text && l.href.startsWith('http'))
    .slice(0, 150);
}
"""

BUTTONS = """
() => {""" + VISIBLE_FN + """
  const sel = 'button, input[type=button], input[type=submit], input[type=reset], [role=button]';
  return Array.from(document.querySelectorAll(sel))
    .filter(visible)
    .map((b) => ({
      text: clean(b.innerText || b.value || b.getAttribute('aria-label') || b.title),
      disabled: !!b.disabled,
    }))
    .filter((b) => b.text)
    .slice(0, 100);
}
"""

# Campos de formulário. Valores de senha voltam como *** (nunca expomos senhas à IA).
FORMS = """
() => {""" + VISIBLE_FN + """
  const fields = Array.from(document.querySelectorAll('input, select, textarea, [contenteditable=true]'))
    .filter((f) => visible(f) && !['hidden', 'submit', 'button'].includes(f.type));
  return fields.slice(0, 80).map((f) => ({
    tag: f.tagName.toLowerCase(),
    type: f.type || '',
    name: f.name || '',
    id: f.id || '',
    label: clean(f.labels && f.labels.length ? Array.from(f.labels).map((l) => l.innerText).join(' ') : ''),
    placeholder: f.placeholder || f.getAttribute('aria-label') || '',
    value: f.type === 'password' ? '***' : clean(f.value || '').slice(0, 200),
    required: !!f.required,
  }));
}
"""

IMAGES = """
() => {""" + VISIBLE_FN + """
  return Array.from(document.querySelectorAll('img'))
    .filter(visible)
    .map((i) => ({ alt: clean(i.alt), src: i.currentSrc || i.src, width: i.naturalWidth, height: i.naturalHeight }))
    .slice(0, 80);
}
"""

TABLES = """
() => {""" + VISIBLE_FN + """
  return Array.from(document.querySelectorAll('table')).filter(visible).slice(0, 15).map((t) => ({
    headers: Array.from(t.querySelectorAll('th')).map((th) => clean(th.innerText)).slice(0, 30),
    rows: Array.from(t.querySelectorAll('tr')).slice(0, 60)
      .map((tr) => Array.from(tr.querySelectorAll('td, th')).map((c) => clean(c.innerText).slice(0, 200)))
      .filter((r) => r.length),
  }));
}
"""

ARIA = """
() => {""" + VISIBLE_FN + """
  const sel = '[role], [aria-label], h1, h2, h3, nav, main, header, footer';
  return Array.from(document.querySelectorAll(sel)).filter(visible).slice(0, 150).map((el) => ({
    tag: el.tagName.toLowerCase(),
    role: el.getAttribute('role') || '',
    label: clean(el.getAttribute('aria-label') || '').slice(0, 120),
    text: clean(el.innerText).slice(0, 120),
  }));
}
"""

# Links de RESULTADOS de busca, em ordem. Usa seletores conhecidos por site e,
# se nada servir, links grandes fora de cabeçalho/menu/rodapé.
RESULT_LINKS = """
(what) => {""" + VISIBLE_FN + """
  const host = location.hostname;
  const bySite = [
    [/google\\./, '#search a:has(h3)'],
    [/youtube\\.com/, 'a#video-title[href*="/watch"], a#video-title-link[href*="/watch"]'],
    [/mercadolivre|mercadolibre/, 'a.poly-component__title, .ui-search-item__title a, a.ui-search-link__title-card, .ui-search-result__content-wrapper a'],
    [/amazon\\./, 'div[data-component-type="s-search-result"] h2 a, div[data-component-type="s-search-result"] a:has(h2)'],
    [/github\\.com/, '[data-testid="results-list"] a[href^="/"]:not([href*="/topics/"]):not([href*="/stargazers"]):not([href*="/forks"]):not([href*="/issues"]):not([href*="/pulls"]):not([href^="/login"])'],
    [/bing\\.com/, '#b_results h2 a'],
    [/duckduckgo\\.com/, 'a[data-testid="result-title-a"]'],
    [/shopee/, 'a[data-sqe="link"]'],
    [/wikipedia/, '.mw-search-result-heading a'],
  ];
  let links = [];
  for (const [re, sel] of bySite) {
    if (re.test(host)) { links = Array.from(document.querySelectorAll(sel)).filter(visible); break; }
  }
  window.__tonySiteMatched = links.length > 0;
  if (!links.length) {
    links = Array.from(document.querySelectorAll('main a[href], article a[href], #content a[href], a[href]'))
      .filter((a) => visible(a) && !a.closest('header, nav, footer, [role=navigation], [role=banner]')
        && clean(a.innerText).length >= 12 && a.href.startsWith('http')
        && a.href.split('#')[0] !== location.href.split('#')[0]
        && !/^(skip|pular|ir para o conte)/i.test(clean(a.innerText)));
  }
  const seen = new Set();
  const out = [];
  for (const a of links) {
    if (seen.has(a.href)) continue;
    seen.add(a.href);
    out.push(a);
  }
  window.__tonyResults = out;
  return out.map((a) => ({ text: clean(a.innerText || a.title).slice(0, 160), href: a.href })).slice(0, 30);
}
"""

# Textos dos botões de aceitar cookies, para fechar esses avisos automaticamente.
COOKIE_TEXTS = ("Aceitar", "Aceitar todos", "Aceito", "Concordo", "Entendi", "Accept all", "Accept", "I agree", "Got it")

# Sinais de que o site pediu verificação humana (captcha / bloqueio de robô).
CAPTCHA_CHECK = """
() => {
  const t = (document.title + ' ' + location.href).toLowerCase();
  const body = (document.body ? document.body.innerText : '').slice(0, 3000).toLowerCase();
  return /\\/sorry\\/|captcha|recaptcha|hcaptcha|cf-chl|account-verification|\\/gz\\/verif/.test(t)
    || /não sou um robô|nao sou um robo|i'm not a robot|verify you are human|unusual traffic|tráfego incomum/.test(body)
    || !!document.querySelector('iframe[src*="recaptcha"], iframe[src*="hcaptcha"], #challenge-form');
}
"""
