// Sites where this extension does nothing: banks, payments, mail, and what is not a web page. There it reads nothing,
// puts nothing on the page and does not tell the Hub the address. The person can add sites and take any of these out.

/** The registered name of the site (`santander` is santander.es, www.santander.com and online.santander.com.mx). */
const BANKS = new Set(`abanca allianz-bank alliantcreditunion ally americanexpress arquia axisbank bancamarch bancamediolanum bancobpi bancofar bancopichincha
bancosantander bankia bankinter bankofamerica bankofireland barclays barclaycard bbva bbvanet bcp belfius bitstamp bitvavo bizum bmo bnpparibas boursorama
bunq cajaalmendralejo cajadeingenieros cajamar cajarural cajasur caixabank caixabanknow caixabankpc capitalone cetelem chase cibc citi citibank coinbase cofidis commerzbank
creand credit-agricole creditmutuel deutsche-bank deutschebank degiro dkb eurocajarural evobanco fidelity fineco first-direct globalcaja halifax hdfcbank hsbc
ibercaja icicibank imagin imaginbank ing ingdirect interactivebrokers intesasanpaolo kbc klarna kraken kutxabank kutxabanknet labanquepostale laboralkutxa lacaixa liberbank
lloydsbank millenniumbcp monzo myinvestor n26 nationwide natwest navyfederal novobanco openbank paypal paysafecard pibank pnc postbank rabobank raisin rbc redsys renta4 revolut
rothschildandco ruralvia sabadell bancsabadell santander santandertotta schwab scotiabank selfbank skrill societegenerale sparkasse starlingbank swedbank targobank tdbank traderepublic
triodos truelayer tsb ubs unicaja unicajabanco unicredit usaa usbank venmo volksbank wellsfargo westpac wise wizink`.split(/\s+/));
const BANK_HOSTS = ['dashboard.stripe.com', 'checkout.stripe.com', 'buy.stripe.com', 'pay.google.com', 'wallet.google.com', 'payments.google.com', 'pay.amazon.com', 'pay.amazon.es'];
const MAIL_HOSTS = `mail.google.com inbox.google.com outlook.live.com outlook.office.com outlook.office365.com outlook.com hotmail.com mail.yahoo.com mail.aol.com
mail.proton.me account.proton.me protonmail.com app.tuta.com mail.tutanota.com tutanota.com app.fastmail.com mail.zoho.com mail.zoho.eu mail.yandex.com mail.ru e.mail.ru gmx.com gmx.net
gmx.es navigator-lxa.mail.com icloud.com app.hey.com mail.missiveapp.com mail.superhuman.com mail.ovh.net mail.ionos.es mail.ionos.com
correo.telefonica.net correo.movistar.es webmail.vodafone.es mail.orange.es`.split(/\s+/);

/** Parts of a host that say it by themselves. */
const BANK_PARTS = /^(ebanking|e-banking|netbanking|onlinebanking|homebanking|bancaonline|banca|bancaelectronica|banking|tpv|oficinavirtualbanca)$/;
const MAIL_PARTS = /^(webmail|correo|correoweb|roundcube|rainloop|zimbra|owa|squirrelmail|imap)$/;
const BANK_NAMES = /(^|-)(banco|banca|bank|caja|caixa|kutxa)(-|$)|[a-z]bank$|^banc[ao]/;
/** Public endings of two parts that are common enough to matter here (santander.com.mx, barclays.co.uk). */
const DOUBLE = /\.(com|co|org|net|gob|gov|edu|ac)\.[a-z]{2}$/;

export function nameOf(host) {
  const parts = host.split('.');
  const keep = DOUBLE.test('.' + host) ? 3 : 2;
  return parts.length >= keep ? parts[parts.length - keep] : parts[0];
}

/** `example.com`, `*.example.com` or a whole address, to the host it names; '' for what is none. */
export function cleanSite(text) {
  let value = String(text || '').trim().toLowerCase().replace(/^\*\./, '');
  if (/^[a-z][a-z0-9+.-]*:\/\//.test(value)) { try { value = new URL(value).hostname; } catch { return ''; } }
  value = value.split(/[/:?#]/)[0].replace(/^www\./, '').replace(/\.$/, '');
  return /^[^\s.@,;]+(\.[^\s.@,;]+)*$/.test(value) ? value : '';
}
const under = (host, site) => host === site || host.endsWith('.' + site);

/**
 * Why nothing is done at `address`: 'bank', 'mail', 'person' (the person's own list) or 'page' (not a web page); '' to act.
 * `lists` is the person's own: {quiet: [sites], allowed: [sites]}.
 */
export function quietReason(address, lists = {}) {
  let url;
  try { url = new URL(String(address || '')); } catch { return 'page'; }
  if (!/^https?:$/.test(url.protocol)) return 'page';
  const host = url.hostname.toLowerCase().replace(/\.$/, '');
  if ((lists.quiet || []).some((site) => under(host, site))) return 'person';
  if ((lists.allowed || []).some((site) => under(host, site))) return '';
  if (/^[\d.]+$|^\[|^localhost$/.test(host)) return '';
  const parts = host.split('.');
  if (MAIL_HOSTS.some((site) => under(host, site)) || MAIL_PARTS.test(parts[0]) || (parts[0] === 'mail' && parts.length > 2)
      || /^\/(webmail|roundcube|owa|zimbra)(\/|$)/i.test(url.pathname)) return 'mail';
  const name = nameOf(host);
  if (BANKS.has(name) || BANK_NAMES.test(name) || BANK_HOSTS.some((site) => under(host, site)) || parts.slice(0, -1).some((part) => BANK_PARTS.test(part))) return 'bank';
  return '';
}

/** The address as the Hub is told it: no name, password or place in the page. A route kept after the # stays. */
export function publicAddress(address) {
  try {
    const url = new URL(address);
    url.username = ''; url.password = '';
    if (!/^#!?\//.test(url.hash)) url.hash = '';
    return url.href;
  } catch { return ''; }
}
