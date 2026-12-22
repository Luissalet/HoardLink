// Days and hours of the page as plain text ("2026-12-24", "2026-12-24T17:00"): the server already put each one on its clock.
import {lang, tr} from '/ui/desk_text.js';

const loc = () => lang() === 'es' ? 'es-ES' : 'en-GB', pad = n => String(n).padStart(2, '0');
const at = day => new Date(day + 'T00:00:00Z');
const say = (day, o) => at(day).toLocaleDateString(loc(), {timeZone: 'UTC', ...o}).replace(/\./g, '').replace(',', '');
const cap = s => s[0].toUpperCase() + s.slice(1);

export const add = (day, n) => { const d = at(day); d.setUTCDate(d.getUTCDate() + n); return d.toISOString().slice(0, 10); };
export const between = (a, b) => Math.round((at(b) - at(a)) / 864e5);
export const mondayOf = day => add(day, -((at(day).getUTCDay() + 6) % 7));
export const monthOf = day => day.slice(0, 8) + '01';
export const weekend = day => [0, 6].includes(at(day).getUTCDay());
export const mins = w => w.length > 10 ? +w.slice(11, 13) * 60 + +w.slice(14, 16) : 0;
export const hm = w => w.slice(11, 16).replace(/^0/, '');
export const clock = m => Math.floor(m / 60) + ':' + pad(m % 60);
export const wall = (day, m) => { const d = add(day, Math.floor(m / 1440)), x = ((m % 1440) + 1440) % 1440; return `${d}T${pad(Math.floor(x / 60))}:${pad(x % 60)}`; };
export const plus = (w, m) => wall(w.slice(0, 10), mins(w) + m);
export const lasting = (a, b) => between(a.slice(0, 10), b.slice(0, 10)) * 1440 + mins(b) - mins(a);
export const dow = day => say(day, {weekday: 'short'});
export const num = day => String(+day.slice(8));
export const dayText = day => cap(say(day, {weekday: 'long', day: 'numeric', month: 'long', year: 'numeric'}).replace(/ de (\d{4})$/, ' de $1'));
export const near = (day, today) => !today ? cap(say(day, {weekday: 'short', day: 'numeric', month: 'short'})) : day === today ? tr('Hoy', 'Today') : day === add(today, 1) ? tr('Mañana', 'Tomorrow') : day === add(today, -1) ? tr('Ayer', 'Yesterday') : cap(say(day, {weekday: 'short', day: 'numeric', month: 'short', ...(day.slice(0, 4) === today.slice(0, 4) || Math.abs(between(today, day)) < 60 ? {} : {year: 'numeric'})}));
export const short = w => say(w.slice(0, 10), {weekday: 'short', day: 'numeric', month: 'short'}) + (w.length > 10 ? ', ' + hm(w) : '');
export const monthText = (a, b = a) => {
  const m = d => say(d, {month: 'long'}), y = d => d.slice(0, 4);
  return cap(a.slice(0, 7) === b.slice(0, 7) ? say(a, {month: 'long', year: 'numeric'}) : y(a) === y(b) ? `${m(a)} ${tr('y', 'and')} ${m(b)} ${tr('de ', '')}${y(a)}` : `${m(a)} ${tr('de ', '')}${y(a)} ${tr('y', 'and')} ${m(b)} ${tr('de ', '')}${y(b)}`);
};
export const long = m => m < 60 ? `${m} min` : m % 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m / 60} h`;
export const initials = () => [...Array(7)].map((_, i) => say(add('2026-12-21', i), {weekday: 'narrow'}));
