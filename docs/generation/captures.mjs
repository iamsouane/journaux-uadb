// Captures d'écran de Kibana pour le rapport (pile démarrée, après scripts/trafic.py).
//   cd docs/generation && npm install && npm run captures [-- nom]
// Connexion avec le compte « analyste » (lecture seule) : les captures montrent ce qu'il voit.
import { readFileSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const racine = fileURLToPath(new URL('../..', import.meta.url));
const env = Object.fromEntries(readFileSync(racine + '.env', 'utf8').split('\n')
  .filter((l) => l.includes('=') && !l.startsWith('#')).map((l) => [l.slice(0, l.indexOf('=')), l.slice(l.indexOf('=') + 1)]));
const KB = 'http://localhost:5601';
const sortie = racine + 'docs/captures/';
mkdirSync(sortie, { recursive: true });

const pages = {
  'tableau-de-bord': { url: '/app/dashboards#/view/tableau-journaux?_g=(time:(from:now-15m,to:now))', hauteur: 1900 },
  'erreurs': { url: '/app/discover#/view/recherche-erreurs?_g=(time:(from:now-15m,to:now))', hauteur: 1000 },
  'transitions': { url: '/app/discover#/view/recherche-transitions?_g=(time:(from:now-30m,to:now))', hauteur: 900 },
  'masquees': { url: '/app/discover#/view/recherche-masquees?_g=(time:(from:now-15m,to:now))', hauteur: 900 },
};
// Recherche d'un identifiant de corrélation précis : node captures.mjs parcours <identifiant>
const [, , seule, ident] = process.argv;
if (ident) {
  pages.parcours = {
    url: `/app/discover#/view/recherche-parcours?_g=(time:(from:now-1h,to:now))&_a=(query:(language:kuery,query:'correlation.id:"${ident}"'))`,
    hauteur: 800,
  };
}

const navigateur = await chromium.launch();
try {
  const page = await navigateur.newPage({ viewport: { width: 1600, height: 1000 }, locale: 'fr-FR' });
  await page.goto(KB + '/login');
  await page.fill('input[name="username"]', 'analyste');
  await page.fill('input[name="password"]', env.ANALYSTE_PASSWORD);
  await page.click('button[type="submit"]');
  await page.waitForURL((u) => !u.pathname.startsWith('/login'), { timeout: 60000 });
  for (const [nom, { url, hauteur }] of Object.entries(pages)) {
    if (seule && seule !== nom) continue;
    await page.setViewportSize({ width: 1600, height: hauteur });
    await page.goto(KB + url);
    // Attendre la fin des chargements (barre de progression globale de Kibana)
    await page.waitForLoadState('networkidle', { timeout: 60000 }).catch(() => {});
    await page.waitForTimeout(8000);
    await page.screenshot({ path: `${sortie}${nom}.png` });
    console.log(`docs/captures/${nom}.png`);
  }
} finally {
  await navigateur.close();
}
