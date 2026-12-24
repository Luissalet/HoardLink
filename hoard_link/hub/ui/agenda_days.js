// Days and hours of the agenda as plain text («2026-12-24», «2026-12-24T17:00»): the Hub already put each one on its clock, and the
// browser converts nothing.
import {tr} from '/ui/page_parts.js';

const pad = n => String(n).padStart(2, '0');
export const local = () => tr('es-ES', 'en-GB');
export const dateOf = day => { const [y, m, d] = day.slice(0, 10).split('-').map(Number); return new Date(y, m - 1, d); };
export const dayOf = date => `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
export const plus = (day, n) => { const date = dateOf(day); date.setDate(date.getDate() + n); return dayOf(date); };
export const monday = day => plus(day, -((dateOf(day).getDay() + 6) % 7));
export const between = (a, b) => Math.round((dateOf(b) - dateOf(a)) / 864e5);
export const minutes = at => at.length > 10 ? Number(at.slice(11, 13)) * 60 + Number(at.slice(14, 16)) : 0;
/** `wall('2026-12-24', 1500)` is one in the morning of the 25th. */
export const wall = (day, n) => { const left = ((n % 1440) + 1440) % 1440; return `${plus(day, Math.floor(n / 1440))}T${pad(Math.floor(left / 60))}:${pad(left % 60)}`; };
export const later = (at, n) => wall(at.slice(0, 10), minutes(at) + n);
export const lasting = (a, b) => between(a, b) * 1440 + minutes(b) - minutes(a);
export const long = n => n < 60 ? `${n} min` : n % 60 ? `${Math.floor(n / 60)} h ${n % 60} min` : `${n / 60} h`;
export const short = at => dateOf(at).toLocaleDateString(local(), {weekday: 'short', day: 'numeric', month: 'short'}) + (at.length > 10 ? `, ${at.slice(11, 16)}` : '');
/** The last day a thing is on: one that ends at midnight does not take the day that begins. */
export const lastDay = item => { const end = item.wall.end || item.wall.start; return !item.all_day && end.slice(11) === '00:00' && end > item.wall.start ? plus(end, -1) : end.slice(0, 10); };
