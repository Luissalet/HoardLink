#!/usr/bin/env python3
"""Read the words of an app's interface and check them against the family glossary.

  python scripts/check_texts.py ../"Kafka's Hoard"            what fails, by rule
  python scripts/check_texts.py PATH --review                 also what a person should look at
  python scripts/check_texts.py PATH --list [--lang es]       every text, with its place
  python scripts/check_texts.py PATH --json                   the same for a script
  python scripts/check_texts.py PATH --only one-language      one rule (repeat it for more)

It reads JavaScript, TypeScript, JSX, HTML and Python without running them and needs nothing installed. Texts are paired
wherever an app writes them: L('es', 'en'), en ? 'x' : 'y', {es, en}, ['es', 'en'], dictionaries by key or by sentence,
data-en attributes. The words come from docs/commons/glossary.md. Exit code 1 when something fails.

A line with `texts: ignore` in a comment is left out (text for a machine, a quotation, a pattern).
"""
from __future__ import annotations
import argparse, ast, json, re, subprocess, sys
from collections import Counter, defaultdict
from html.parser import HTMLParser
from pathlib import Path

HERE = Path(__file__).resolve().parent
UI_ATTRS = {'title', 'placeholder', 'alt', 'label', 'aria-label', 'aria-description', 'aria-placeholder', 'aria-valuetext',
            'aria-roledescription', 'accessibilityLabel', 'accessibilityHint', 'hint', 'help', 'description', 'text', 'subtitle',
            'message', 'empty', 'heading', 'confirmLabel', 'cancelLabel', 'tooltip', 'caption', 'summary', 'emptyText'}
UI_KEYS = UI_ATTRS | {'ariaLabel', 'textContent', 'innerText', 'detail', 'note', 'error', 'body', 'confirm', 'cancel', 'header', 'legend'}
UI_CALLS = {'Error', 'toast', 'notify', 'alert', 'confirm', 'prompt', 'showToast', 'setError', 'setMessage', 'setNotice', 'setStatus',
            'note', 'say', 'HTTPException', 'ValueError', 'TypeError', 'flash', 'fail', 'status', 'announce'}
SKIP = re.compile(r'(^|/)(node_modules|dist|build|vendor|vendored|third_party|\.venv|assets|coverage|fixtures?|__pycache__|'
                  r'legacy_tests|e2e|tests?|\w+_tests|__tests__|benchmarks?|docs|examples?|evals?|migrations?|scripts|visual-runtime|tools-dev)(/|$)|\.min\.|\.test\.|\.spec\.|\.d\.ts$|'
                  r'(^|/)(test_|conftest)|_test\.py$|\.config\.')
SHARED = re.compile(r'(^|/)(hoard_link|hoard-commons|hoardlink)(/|$)|(^|/)(fam[-_][\w-]+|copilot|copilot-launcher|trace-view|gestures|hoard-theme)\.(js|py|css)$')
CODE = {'.js', '.jsx', '.ts', '.tsx', '.mjs'}
IGNORE = 'texts: ignore'

# ---------------------------------------------------------------- language
ES = set('''el la los las un una unos unas de del al que y o u en con sin por para se su sus es son está están hay no ya aún como más
menos este esta estos estas ese esa eso lo le les cada todo toda todos todas nada ningún ninguna sobre entre desde hasta cuando donde si
sólo solo también tu tus te me mi qué cómo cuál quién dónde cuándo ha han he fue ser hacer puede pueden abrir cerrar guardar guardado
borrar eliminar añadir quitar buscar crear editar nuevo nueva nuevos nuevas archivo archivos nombre fecha precio idioma ajustes enviar
copiar elegir cargar cargando ver volver siguiente anterior cancelar aceptar descartar conservar deshacer actualizar revisar hecho
pendiente pendientes texto carpeta tamaño tipo título origen resultado resultados búsqueda página ahora hoy mañana ayer día días hora
horas minuto minutos semana mes año ninguno falta faltan error-de listo activo activa abierto abierta cerrado cerrada'''.split())
EN = set('''the a an of to and or in on with without for from is are was were be been has have had not no yet as more less this that these
those it its each every all any nothing none about between since until when where if only also your you my what how which who why will can
could should open close save saved delete remove add search create edit new file files name date price language settings send copy choose
load loading see view back next previous cancel accept discard keep undo refresh review done pending text folder size type title source
result results page now today tomorrow yesterday day days hour hours minute minutes week month year missing ready active opened closed by
at does did do there their they them then than into up down out over again'''.split())
WORD = re.compile(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ']+")


def lang(text: str, sure=0) -> str:
    t = re.sub(r'\{[^}]*\}|<[^>]+>|https?://\S+', ' ', text)
    words = [w.lower() for w in WORD.findall(t)]
    if not words:
        return ''
    es = sum(w in ES for w in words) + 2 * sum(bool(re.search('[áéíóúñ]', w)) for w in words) + 2 * len(re.findall('[¿¡]', t))
    es += sum(bool(re.search(r'(ción|ciones|miento|ado|ados|ada|adas|idad|ando|iendo)$', w)) for w in words if len(w) > 5)
    en = sum(w in EN for w in words) + sum(bool(re.search(r"(tion|tions|ing|ness|ed|ly|'s|n't)$", w)) for w in words if len(w) > 4)
    return 'es' if es > en + sure else 'en' if en > es + sure else ''


CLASSES = re.compile(r'(^|\s)(?:[a-z]+:)*-?(?:flex|grid|block|hidden|inline|relative|absolute|panel|btn|field|input|label|card|'
                     r'(?:m|p|mt|mb|ml|mr|mx|my|pt|pb|pl|pr|px|py|gap|gap-x|gap-y|space-x|space-y|min-w|max-w|w|h|text|bg|border|rounded|font|items|justify|col|row|grid-cols|leading|tracking|shrink|z|top|left|right|bottom|overflow|opacity|ring|shadow|chip|icon|btn|is|h)-[\w\[\]./%-]+)(\s+[a-z][\w:\[\]./%-]*)*$')


def prose(text: str) -> bool:
    """Is this something a person reads, and not an identifier, a path, a class list or a selector?"""
    t = re.sub(r'\{\}', '', text).strip()
    if not re.search(r'[A-Za-zÁÉÍÓÚÑáéíóúñ]{2}', t) or re.match(r'^(https?:|/|\.|#|[\w.-]+/[\w./-]+$|M\d|--|@|&\w+;$)', t):
        return False
    if re.search(r'[;{}]\s*$|=>|\bfunction\b|\breturn\b|^\s*(SELECT|INSERT|UPDATE|DELETE|CREATE)\b|px\b|var\(|rgba?\(|\\[bsdw]|\(\?', t):
        return False
    if CLASSES.search(t):
        return False
    if ' ' not in t:
        return bool(re.fullmatch(r'[¿¡«"]?[A-ZÁÉÍÓÚÑ][a-záéíóúñü]{2,}[….:?!»"]?', t))
    return bool(re.search(r'[a-záéíóúñ]{2}', t)) and not re.fullmatch(r'[a-z0-9:_\-\[\]/.%()# ]+', t) or lang(t) != ''


# ---------------------------------------------------------------- JavaScript
class Tok:
    __slots__ = ('t', 'v', 'a', 'b', 'ctx', 'sub', 'raw')

    def __init__(s, t, v, a, b, ctx='', sub=None):
        s.t, s.v, s.a, s.b, s.ctx, s.sub = t, v, a, b, ctx, sub or []


ESC = {'n': '\n', 't': '\t', 'r': '\r', 'b': '\b', 'f': '\f', 'v': '\v', '0': '\0'}
KW = {'return', 'typeof', 'case', 'in', 'of', 'delete', 'void', 'new', 'else', 'do', 'await', 'yield', 'default', 'instanceof', 'throw'}
ID = re.compile(r'[A-Za-z_$À-ɏ][\w$À-ɏ]*')
NUM = re.compile(r'\d[\w.]*')


def cook(s: str) -> str:
    def one(m):
        g = m.group(1)
        if g[0] == 'u':
            return chr(int(g.strip('u{}'), 16)) if len(g) > 1 else 'u'
        if g[0] == 'x' and len(g) == 3:
            return chr(int(g[1:], 16))
        return '' if g == '\n' else ESC.get(g, g)
    return re.sub(r'\\(u\{[0-9a-fA-F]+\}|u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|[\s\S])', one, s)


class Lexer:
    def __init__(s, src, jsx, ts):
        s.s, s.n, s.jsx, s.ts = src, len(src), jsx, ts

    def code(s, i, stop, out, ctx=''):
        src, n = s.s, s.n
        stack, prev = [], None
        while i < n:
            c = src[i]
            if c.isspace():
                i += 1; continue
            if c == '/' and src[i:i + 2] == '//':
                j = src.find('\n', i); i = n if j < 0 else j; continue
            if c == '/' and src[i:i + 2] == '/*':
                j = src.find('*/', i + 2); i = n if j < 0 else j + 2; continue
            if c in '\'"':
                j = i + 1
                while j < n and src[j] != c and src[j] != '\n':
                    j += 2 if src[j] == '\\' else 1
                prev = Tok('s', cook(src[i + 1:j]), i, j + 1, ctx); out.append(prev); i = j + 1; continue
            if c == '`':
                i = s.template(i, out, ctx); prev = out[-1]; continue
            m = ID.match(src, i)
            if m:
                prev = Tok('id', m.group(), i, m.end(), ctx); out.append(prev); i = m.end(); continue
            m = NUM.match(src, i)
            if m:
                prev = Tok('n', m.group(), i, m.end(), ctx); out.append(prev); i = m.end(); continue
            start = prev is None or (prev.t == 'p' and prev.v not in (')', ']', '}')) or (prev.t == 'id' and prev.v in KW)
            if c == '/' and (start or (prev.t == 'p' and prev.v == '}')):
                j, cls = i + 1, False
                while j < n and src[j] != '\n' and (cls or src[j] != '/'):
                    if src[j] == '\\': j += 1
                    elif src[j] == '[': cls = True
                    elif src[j] == ']': cls = False
                    j += 1
                if j < n and src[j] == '/':
                    j += 1
                    while j < n and src[j].isalpha(): j += 1
                    prev = Tok('re', '', i, j, ctx); out.append(prev); i = j; continue
            if c == '<' and s.jsx and (start or prev.v in ('=>', ')', '}') and prev.t == 'p') and re.match(r'<(>|[A-Za-z_][\w.:-]*[\s/>])', src[i:i + 60]) \
                    and not (s.ts and re.match(r'<[A-Z]\w*(,|\s+extends\b|>\s*\()', src[i:i + 60])):
                i = s.element(i, out); prev = Tok('p', ')', i, i, ctx); out.append(prev); continue
            if c in '([{':
                stack.append(c)
            elif c in ')]}':
                if not stack:
                    if c == stop: return i + 1
                else: stack.pop()
            op = src[i:i + 2] if src[i:i + 2] in ('=>', '?.', '??', '||', '&&', '==', '!=') else c
            prev = Tok('p', op, i, i + len(op), ctx); out.append(prev); i += len(op)
        return i

    def template(s, i, out, ctx):
        src, n, a, parts, sub = s.s, s.n, i, [], []
        i += 1; b = i
        while i < n and src[i] != '`':
            if src[i] == '\\': i += 2; continue
            if src[i:i + 2] == '${':
                parts.append(cook(src[b:i])); parts.append('{}')
                inner = []
                i = s.code(i + 2, '}', inner, ctx); sub.append(inner); b = i; continue
            i += 1
        parts.append(cook(src[b:i]))
        out.append(Tok('tpl', ''.join(parts), a, i + 1, ctx, sub))
        return i + 1

    def element(s, i, out):
        src, n = s.s, s.n
        if src[i:i + 2] == '<>':
            i += 2
        else:
            m = re.compile(r'<[A-Za-z_][\w.:-]*').match(src, i); tag = m.group()[1:]; i = m.end()
            while i < n:
                c = src[i]
                if c.isspace(): i += 1; continue
                if src[i:i + 2] == '/>': return i + 2
                if c == '>': i += 1; break
                if src[i:i + 2] == '//' or src[i:i + 2] == '/*':
                    j = src.find('\n' if src[i + 1] == '/' else '*/', i); i = j + (1 if src[i + 1] == '/' else 2); continue
                if c == '{': inner = []; i = s.code(i + 1, '}', inner, 'spread'); out.append(Tok('x', '', i, i, '', [inner])); continue
                m = re.compile(r'[A-Za-z_][\w:.-]*').match(src, i)
                if not m: i += 1; continue
                name = m.group(); i = m.end()
                while i < n and src[i].isspace(): i += 1
                if i < n and src[i] == '=':
                    i += 1
                    while src[i].isspace(): i += 1
                    if src[i] in '\'"':
                        j = src.find(src[i], i + 1); out.append(Tok('s', src[i + 1:j], i, j + 1, name)); i = j + 1
                    elif src[i] == '{':
                        inner = []; a = i; i = s.code(i + 1, '}', inner, name); out.append(Tok('x', '', a, i, name, [inner]))
        b = i
        while i < n:
            c = src[i]
            if c in '<{':
                t = re.sub(r'\s+', ' ', src[b:i])
                if t.strip(): out.append(Tok('jt', t.strip(), b, i, 'child'))
                if c == '{':
                    inner = []; a = i; i = s.code(i + 1, '}', inner, 'child'); out.append(Tok('x', '', a, i, 'child', [inner]))
                elif src[i + 1] == '/':
                    return src.find('>', i) + 1
                elif re.match(r'<(>|[A-Za-z_])', src[i:i + 2]):
                    i = s.element(i, out)
                else: i += 1; continue
                b = i; continue
            i += 1
        return i


LANGKEY = {'es': 'es', 'en': 'en', 'spanish': 'es', 'english': 'en', 'es-es': 'es', 'en-gb': 'en', 'en-us': 'en', 'es_es': 'es', 'messages_es': 'es',
           'messages_en': 'en', 'copy_es': 'es', 'copy_en': 'en', 'text_es': 'es', 'text_en': 'en', 'title_es': 'es', 'title_en': 'en',
           'label_es': 'es', 'label_en': 'en', 'name_es': 'es', 'name_en': 'en'}


class Book:
    """Every text found in an app."""

    def __init__(s):
        s.pairs = []      # {es, en, file, line, how}
        s.lone = []       # {text, lang, file, line, where}
        s.html = []       # (file, line, text) of the pages
        s.spans = {}      # (file, line, text) -> place of the literal
        s.keys = defaultdict(dict)   # (scope, key) -> {es: (text, file, line), en: …}
        s.files = 0

    def seen(s):
        k = set()
        for p in s.pairs: k.update((norm(p['es']), norm(p['en'])))
        for v in s.keys.values(): k.update(norm(x[0]) for x in v.values())
        return k


def norm(t):
    return re.sub(r'\s+', ' ', re.sub(r'&nbsp;', ' ', t)).strip().strip('.:…').lower()


class Source:
    def __init__(s, book, path, src, name):
        s.book, s.path, s.src, s.name = book, path, src, name
        s.votes, s.pending, s.used = defaultdict(int), [], set()
        s.lines = [0] + [m.end() for m in re.finditer('\n', src)]

    def line(s, pos):
        import bisect
        return bisect.bisect_right(s.lines, pos)

    def ignored(s, pos):
        l = s.line(pos); a = s.lines[l - 1]; b = s.lines[l] if l < len(s.lines) else len(s.src)
        return IGNORE in s.src[a:b]

    def pair(s, how, x, y, pos, keys):
        """x and y are the two texts in the order written; the order of the languages is settled per form at the end."""
        a, b = lang(x), lang(y)
        if a and b and a == b and not (how.startswith(('L:', '?')) and s.votes.get(how)):
            pass
        s.votes[how] += (a == 'es') + (b == 'en') - (a == 'en') - (b == 'es')
        s.pending.append((how, x, y, pos, keys))

    def settle(s, votes):
        for how, x, y, pos, keys in s.pending:
            v = s.votes[how] or votes[how]
            if v == 0 or s.ignored(pos): continue
            es, en = (x, y) if v > 0 else (y, x)
            s.used.update(keys)
            s.book.pairs.append(dict(es=es, en=en, file=s.path, line=s.line(pos), how=how))

    def lone(s, text, pos, where, key):
        if re.search(r'Sin[oó]nimos|Synonyms|[Tt]ambi[eé]n:|\b(tool|herramienta)s? MCP', text): return   # a description for agents
        if where in ('_d()', 'Field()', 'tool()', 'Tool()', 'add_argument()', 'add_parser()', 'ArgumentParser()') and s.path.endswith('.py'): return
        if where == 'description' and re.search(r'(^|/)(server|tools?|mcp)[^/]*(/|\.)|\.(py|mjs)$', s.path): return
        halves = re.split(r'\s+/\s+|(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚ¿])', text)
        if len(halves) == 2 and {lang(halves[0]), lang(halves[1])} == {'es', 'en'}: return
        s.rest = getattr(s, 'rest', []); s.rest.append((text, pos, where, key))

    def finish(s, seen):
        for text, pos, where, key in getattr(s, 'rest', []):
            if key in s.used or s.ignored(pos) or not prose(text) or norm(text) in seen: continue
            s.book.lone.append(dict(text=text, lang=lang(text), file=s.path, line=s.line(pos), where=where))


def two_languages(x, y):
    a, b = lang(x), lang(y)
    return (a and b and a != b) or ((a or b) and a != b)


class Js(Source):
    def read(s, jsx, ts, offset=0):
        out = []
        Lexer(s.src, jsx, ts).code(offset, None, out)
        s.stream(out)

    def stream(s, T):
        n = len(T)
        # brackets, function names, object paths
        frames, i, s.last = [], 0, ''
        text = lambda k: T[k].t in ('s', 'tpl', 'jt')
        for i, k in enumerate(T):
            for sub in k.sub: s.stream(sub)
            if k.t == 'p' and k.v in '([{':
                name = ''
                if k.v == '(' and i and T[i - 1].t == 'id': name = T[i - 1].v
                if k.v in '{[' and i and T[i - 1].t == 'p':
                    if T[i - 1].v == '=':
                        j = i - 2
                        while j >= 0 and not (T[j].t == 'id' and (j == 0 or T[j - 1].v in ('const', 'let', 'var', ',', ';', '.', '}') )) and i - j < 14: j -= 1
                        name = T[j].v if j >= 0 and T[j].t == 'id' else ''
                    elif T[i - 1].v == ':' and i > 1 and T[i - 2].t in ('s', 'id'): name = T[i - 2].v
                    elif T[i - 1].v == ',' and i > 4 and T[i - 2].t == 'id' and T[i - 3].v == '.' and T[i - 4].t == 'id': name = T[i - 4].v + '.' + T[i - 2].v
                    elif T[i - 1].v == '?' and i > 1:
                        c, no = str(T[i - 2].v), i > 2 and T[i - 3].v == '!='
                        l = 'es' if re.search('^es$|spanish|^isEs', c, re.I) else 'en' if re.search('^en$|english|^isEn', c, re.I) else ''
                        if l: name = f'?{k.a}.' + ({'es': 'en', 'en': 'es'}[l] if no else l)
                    elif T[i - 1].v == ':' and s.last.startswith('?') and i > 1 and T[i - 2].v in ('}', ']'):
                        a, l = s.last.split('.'); name = a + '.' + {'es': 'en', 'en': 'es'}[l]
                frames.append([k.v, name, i, [], 0]); continue
            if k.t == 'p' and k.v in ')]}':
                if frames: f = frames.pop(); s.last = f[1]; s.close(T, f, i, frames)
                continue
            if k.t == 'p' and k.v == ',' and frames: frames[-1][4] += 1
            if not text(i): continue
            s.book.spans[(s.path, s.line(k.a), k.v)] = (k.a, k.b)
            f = frames[-1] if frames else None
            prv, nxt = (T[i - 1] if i else None), (T[i + 1] if i + 1 < n else None)
            pv, nv = (prv.v if prv and prv.t == 'p' else ''), (nxt.v if nxt and nxt.t == 'p' else '')
            iskey = f and f[0] == '{' and nv == ':' and pv in ('{', ',')
            if iskey: continue
            key = (k.a, k.b)
            single = (pv in ('(', '[', ',') and nv in (')', ']', ','))
            if f and f[0] in '([' and single: f[3].append((f[4], k, key))
            # x ? 'a' : 'b'
            if pv == '?' and nv == ':' and i + 2 < n and text(i + 2):
                cond = T[i - 2].v if i > 1 else ''
                neg = '' if i < 4 or T[i - 3].v not in ('!=', '!') and T[i - 3].v != '=' else ''
                if two_languages(k.v, T[i + 2].v) and (re.search(r'es|en|spa|lang|loc|idiom', str(cond), re.I)):
                    s.pair('?' + str(cond) + neg, k.v, T[i + 2].v, k.a, (key, (T[i + 2].a, T[i + 2].b)))
            where = k.ctx
            if pv == ':' and i > 1 and T[i - 2].t in ('id', 's') and f and f[0] == '{' and (i < 3 or T[i - 3].v in ('{', ',')):
                where = T[i - 2].v
                path = [q for x in frames if x[0] in '{[' for q in (x[1].split('.') if x[1] else ['' if x[0] != '[' else str(x[4])])] + [where]
                if T[i - 2].t == 's' and not re.fullmatch(r'[\w.:/~-]*[a-z_\d]', where[:1].lower() + where[1:] if ' ' in where else where if not re.fullmatch('[A-ZÁÉ][a-zé]+', where) else ' ') and lang(where) != lang(k.v) and prose(where):
                    s.pair('k:v', where, k.v, T[i - 2].a, (key,)); 
                else: s.keyed(path, k, key)
            elif pv == '=' and i > 1 and T[i - 2].t == 'id': where = T[i - 2].v
            elif f and f[0] == '[' and single:
                s.keyed([q for x in frames if x[0] in '{[' for q in (x[1] or str(x[4])).split('.')] + [str(f[4])], k, key)
                where = 'item'
            elif f and f[0] == '(' and f[1]: where = f[1] + '()'
            if k.t == 'tpl' and re.search(r'<[a-z][^>]*>', k.v) or k.t == 's' and re.search(r'</[a-z]+>', k.v):
                h = Html(s, k.a); h.feed(k.v); h.close(); continue
            ui = k.t == 'jt' or where in UI_KEYS or k.ctx in UI_ATTRS or where.rstrip('()') in UI_CALLS
            if k.ctx and k.ctx not in UI_ATTRS and k.ctx != 'child' and k.t != 'jt' and where == k.ctx: continue
            l = lang(k.v)
            if ui or l == 'es' and (' ' in k.v.strip() or re.search('[áéíóúñ]', k.v) or where.endswith('()') and re.fullmatch('[A-Z][a-z]{3,}', k.v)): s.lone(k.v, k.a, where or 'text', key)

    def close(s, T, f, i, frames):
        kind, name, start, args, commas = f
        if kind == '(' and name and name not in ('split', 'replace', 'join', 'test', 'match', 'includes', 'setAttribute', 'getItem', 'setItem', 'Set', 'Map', 'if'):
            for (n1, x, kx), (n2, y, ky) in zip(args, args[1:]):
                if n2 == n1 + 1 and prose_or_pair(x.v, y.v): s.pair('L:' + name, x.v, y.v, x.a, (kx, ky))
        if kind == '[' and commas <= 7:
            for (n1, x, kx), (n2, y, ky) in zip(args, args[1:]):
                if n2 == n1 + 1 and prose_or_pair(x.v, y.v): s.pair('[]' if commas < 3 and n1 == 0 else f'[{n1}]', x.v, y.v, x.a, (kx, ky))

    def keyed(s, path, k, key):
        for j, p in enumerate(path):
            l = LANGKEY.get(str(p).lower())
            if l:
                rest = '.'.join(map(str, path[:j] + ['*'] + path[j + 1:])); scope = f'{s.path}#{rest}'
                if j == len(path) - 1: scope += f'@{key[0] // 400}' if False else ''
                base = '.'.join(map(str, path[:j]))
                ident = (s.path, rest if j < len(path) - 1 else f'{rest}~{s.open_brace(key[0])}')
                s.book.keys[ident][l] = (k.v, s.path, s.line(k.a)); s.used.add(key); return
        l = LANGKEY.get(Path(s.path).stem.lower())
        if l:
            s.book.keys[(str(Path(s.path).parent), '.'.join(map(str, path)))][l] = (k.v, s.path, s.line(k.a)); s.used.add(key)

    def open_brace(s, pos):
        d = 0
        for j in range(pos - 1, max(-1, pos - 6000), -1):
            c = s.src[j]
            if c == '}': d += 1
            elif c == '{':
                if d == 0 and s.src[j - 1:j] != '$': return j
                d -= 1 if d else 0
        return 0


def prose_or_pair(x, y):
    return two_languages(x, y) and (prose(x) or prose(y)) and not re.search(r'^[a-z_-]+$', x + y) and not re.match(r'^(/|#|\.|https?:)', x)


class Html(HTMLParser):
    """Texts of a page or of a piece of markup inside a script."""
    HOOK = re.compile(r'^data-(en|es|copy|i18n|t|text|tr|label|key|l10n|msg)([-_].*)?$')
    VOID = {'br', 'img', 'input', 'hr', 'meta', 'link', 'source', 'path', 'use', 'rect', 'circle', 'line', 'i'}

    def __init__(s, src, offset=None):
        super().__init__(convert_charrefs=True)
        s.o, s.base, s.stack, s.script = src, offset, [], None

    def pos(s):
        if s.base is not None: return s.base
        l, c = s.getpos(); return s.o.lines[l - 1] + c

    def handle_starttag(s, tag, attrs):
        d = {k: v or '' for k, v in attrs}; p = s.pos(); key = lambda k: (p, k)
        hooks = [k for k in d if s.HOOK.match(k)]
        covered = bool(hooks)
        for k, v in d.items():
            m = re.match(r'data-en-?(.*)$', k)
            if m and v:
                a = {'aria': 'aria-label', 'label': 'aria-label', '': None}.get(m[1], m[1])
                if a and d.get(a): s.o.pair('data-en', d[a], v, p, (key(a),)); continue
                if a is None: s.o.src and s.stack_en(v, p); 
        if s.base is None: s.o.book.html += [(s.o.path, s.o.line(p), d[a]) for a in UI_ATTRS if d.get(a)]
        for a in UI_ATTRS:
            if d.get(a) and '{}' != d[a] and not any(h.endswith(('-' + a, a.replace('aria-', ''))) for h in hooks): s.o.lone(d[a], p, a, key(a))
        if tag == 'input' and d.get('type') in ('button', 'submit') and d.get('value'): s.o.lone(d['value'], p, 'value', key('value'))
        if tag not in s.VOID: s.stack.append([tag, covered, d.get('data-en')])

    def stack_en(s, v, p): pass

    def handle_startendtag(s, tag, attrs):
        s.handle_starttag(tag, attrs)
        if tag not in s.VOID and s.stack: s.stack.pop()

    def handle_endtag(s, tag):
        while s.stack:
            t = s.stack.pop()[0]
            if t == tag: break

    def handle_data(s, data):
        t = re.sub(r'\s+', ' ', data).strip()
        if not t: return
        top = s.stack[-1] if s.stack else ['', False, None]
        if top[0] == 'style' or top[0] in ('code', 'pre', 'kbd'): return
        if top[0] == 'script':
            if s.base is None and len(t) > 40:
                js = Js(s.o.book, s.o.path, s.o.src, s.o.name); js.lines = s.o.lines
                out = []; a = s.pos(); Lexer(s.o.src[:a + len(data)], False, False).code(a, None, out); js.stream(out)
                s.o.kids = getattr(s.o, 'kids', []); s.o.kids.append(js)
            return
        p = s.pos()
        if s.base is None: s.o.book.html.append((s.o.path, s.o.line(p), t))
        if top[2]: s.o.pair('data-en', t, top[2], p, ((p, t),))
        elif not any(x[1] for x in s.stack[-2:]): s.o.lone(t, p, top[0] or 'text', (p, t))


class Py(Source):
    def read(s):
        try: tree = ast.parse(s.src)
        except SyntaxError: return
        docs = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant): docs.add(id(n.value))
        s.docs = docs; s.walk(tree, [], '')

    def val(s, n):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in s.docs: return n.value
        if isinstance(n, ast.JoinedStr): return ''.join(v.value if isinstance(v, ast.Constant) else '{}' for v in n.values)

    def at(s, n): return s.lines[n.lineno - 1]
    def key(s, n): return (n.lineno, n.col_offset)

    def couple(s, how, a, b):
        x, y = s.val(a), s.val(b)
        if x and y and prose_or_pair(x, y): s.pair(how, x, y, s.at(a), (s.key(a), s.key(b)))

    def walk(s, n, path, where):
        if isinstance(n, ast.Call):
            f = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, 'id', '')
            if f in ('compile', 'match', 'search', 'sub', 'split', 'replace', 'startswith', 'execute', 'add_argument', 'findall', '_d', 'Field', 'tool', 'Tool', 'add_parser'): return
            for a, b in zip(n.args, n.args[1:]): s.couple('L:' + f, a, b)
            for c in ast.iter_child_nodes(n): s.walk(c, path, f + '()')
            kw = {k.arg: k.value for k in n.keywords}
            if 'es' in kw and 'en' in kw: s.couple_named(kw['es'], kw['en'])
            return
        if isinstance(n, ast.IfExp):
            c = ast.dump(n.test)
            if re.search(r"'(es|en)'|lang|spanish|english", c): s.couple('?' + c[-60:], n.body, n.orelse)
        if isinstance(n, (ast.Tuple, ast.List)) and len(n.elts) < 9:
            for j, (a, b) in enumerate(zip(n.elts, n.elts[1:])): s.couple('[]' if len(n.elts) == 2 else f'[{j}]', a, b)
        if isinstance(n, ast.Assign) and n.targets and isinstance(n.targets[0], ast.Name): path = [n.targets[0].id]
        if isinstance(n, ast.Dict):
            for k, v in zip(n.keys, n.values):
                name = k.value if isinstance(k, ast.Constant) else ''
                if s.val(v) is not None:
                    p = path + [str(name)]
                    for j, q in enumerate(p):
                        l = LANGKEY.get(q.lower())
                        if l:
                            s.book.keys[(s.path, '.'.join(p[:j] + ['*'] + p[j + 1:]) + (f'~{n.lineno}:{n.col_offset}' if j == len(p) - 1 else ''))][l] = (s.val(v), s.path, v.lineno)
                            s.used.add(s.key(v)); break
                    else:
                        if isinstance(name, str) and prose_or_pair(name, s.val(v)): s.pair('k:v', name, s.val(v), s.at(v), (s.key(v),))
                        else: s.walk(v, p, str(name))
                else: s.walk(v, path + [str(name)], where)
            return
        t = s.val(n)
        if t is not None:
            if lang(t) == 'es' and prose(t) and (' ' in t): s.lone(t, s.at(n), where or 'text', s.key(n))
            return
        for c in ast.iter_child_nodes(n): s.walk(c, path, where)

    def couple_named(s, a, b):
        x, y = s.val(a), s.val(b)
        if x and y: s.used.update((s.key(a), s.key(b))); s.book.pairs.append(dict(es=x, en=y, file=s.path, line=a.lineno, how='es=,en='))


# ---------------------------------------------------------------- glossary and rules
def glossary(path: Path):
    """Tables of docs/commons/glossary.md: | Español | English | Evita | Avoid | (labels) and | Palabra | Mejor | (words)."""
    labels, words, kind = [], [], None
    for row in path.read_text(encoding='utf-8').splitlines():
        if not row.startswith('|'): kind = None if not row.strip() else kind; continue
        c = [x.strip().replace('\\|', '|') for x in row.strip().strip('|').split('|')]
        if c[0] == 'Español': kind = 'labels'
        elif c[0] in ('Palabra', 'Word'): kind = 'es' if c[0] == 'Palabra' else 'en'
        elif set(''.join(c)) <= set('-: '): continue
        elif kind == 'labels' and len(c) >= 4:
            labels.append(dict(es=c[0], en=c[1], no_es=split(c[2]), no_en=split(c[3])))
        elif kind in ('es', 'en') and len(c) >= 2:
            for w in split(c[0]): words.append((kind, re.compile(r'(?<![\wáéíóúñ/.@-])' + re.escape(w).replace(r'\*', r'[\wáéíóúñ]*').replace(r'\ ', r'\s+') + r'(?![\wáéíóúñ/@-])', re.I), w, c[1]))
    return labels, words


UI_FILE = re.compile(r'(^|/)(client|ui|static|frontend|web|src|app|studio)(/|$)(?!.*\.py$)')


def split(c): return [x.strip() for x in c.split(',') if x.strip() and x.strip() not in ('-', '—')]


EMOJI = re.compile('[\U0001F300-\U0001FAFF\u2705\u274C\u2728\u26A1\u2764\u2B50\u26A0]')
HOLE = re.compile(r'\{([\w.]*)\}|%\((\w+)\)s')
STYLE = [
    ('exclamation', 'both', re.compile(r'¡|\w!(\s|$|<)'), 'no exclamations'),
    ('emoji', 'both', EMOJI, 'no emoji'),
    ('three-dots', 'both', re.compile(r'[\w)»”] ?\.\.\.(?!\w|/|\.)'), 'write …'),
    ('straight-quotes', 'es', re.compile(r'(?<![=\w])"[^"<>=]{1,60}"(?![\w=])'), 'Spanish quotes: «…»'),
    ('dash', 'both', re.compile(r'\w[^—]* — \w'), 'no long dashes: a comma, a full stop or a column'),
    ('plural', 'both', re.compile(r'\w\((s|es|as|os|a|o)\)'), 'write both forms: 1 file, 2 files'),
    ('accent', 'es', re.compile(r'\b(sólo|guión|éste|ésta|éstos|éstas|aquél)\b', re.I), 'without accent'),
]
REVIEW = [
    ('dots', 'both', re.compile(r'\S · \S'), 'columns, commas or two lines instead of « · »'),
    ('explains-the-screen', 'es', re.compile(r'\b(aquí puedes|aquí (verás|aparecerán|se muestran|encontrarás)|desde aquí|esta (pantalla|página|sección) (muestra|permite|te)|en est[ae] (pantalla|página|sección|apartado))\b', re.I), 'do not explain the screen'),
    ('explains-the-screen', 'en', re.compile(r'\b(here you can|here you will|this (screen|page|section) (shows|lets|allows)|from here you|on this (screen|page))\b', re.I), 'do not explain the screen'),
    ('long', 'both', re.compile(r'^(?=.{221,})'), 'more than 220 characters'),
]
FAIL = {'one-language', 'missing-key', 'untranslated', 'holes', 'word', 'label'} | {r[0] for r in STYLE}


def check(book, labels, words):
    out = []
    add = lambda rule, x, text, why, l='': out.append(dict(rule=rule, file=x['file'], line=x['line'], lang=l, text=text, why=why, span=book.spans.get((x['file'], x['line'], text))))
    texts = []
    for (scope, key), v in book.keys.items():
        if 'es' in v and 'en' in v:
            book.pairs.append(dict(es=v['es'][0], en=v['en'][0], file=v['es'][1], line=v['es'][2], how='key', key=key, en_at=v['en'][1:]))
        else:
            l = next(iter(v)); t, f, n = v[l]
            whole = {x for (sc, k2), w in book.keys.items() if sc == scope for x in w}
            if len(whole) == 2 and prose(t): add('missing-key', dict(file=f, line=n), t, f"{key.split('~')[0]} has no {'English' if l == 'es' else 'Spanish'}", l)
            texts.append((l, t, dict(file=f, line=n)))
    for p in book.pairs:
        en_at = dict(file=p['en_at'][0], line=p['en_at'][1]) if 'en_at' in p else p
        texts += [('es', p['es'], p), ('en', p['en'], en_at)]
        a, b = lang(p['es'], 1), lang(p['en'], 1)
        n = len(WORD.findall(re.sub(r'\{[^}]*\}|<[^>]+>', '', p['es'])))
        if n >= 3 and (a == 'en' and b == 'en' or a == 'es' and b == 'es'):
            add('untranslated', p, f"{p['es']}  |  {p['en']}", 'both in ' + ('English' if a == 'en' else 'Spanish'))
        h = lambda t: Counter(x[0] or x[1] for x in HOLE.findall(t) if x[0] or x[1])
        if set(h(p['es'])) != set(h(p['en'])) and (p['how'] == 'key' or p['how'] == '[]' and a == 'es' and b == 'en'): add('holes', p, f"{p['es']}  |  {p['en']}", 'different {names}')
    for x in book.lone:
        l = x['lang'] or ('es' if re.search('[áéíóúñ]', x['text']) else '')
        if l: add('one-language', x, x['text'], f"only in {'Spanish' if l == 'es' else 'English'} ({x['where']})", l)
        texts.append((l, x['text'], x))
    lab = {'es': {}, 'en': {}}
    for g in labels:
        for w in g['no_es']: lab['es'][w.lower()] = g['es']
        for w in g['no_en']: lab['en'][w.lower()] = g['en']
    done = set()
    for l, t, x in texts:
        k = (l, t, x['file'], x['line'])
        if k in done: continue
        done.add(k)
        for rule, rl, rx, why in STYLE + REVIEW:
            if rl in ('both', l) and rx.search(t): add(rule, x, t, why, l)
        for rl, rx, w, why in words if prose(t) else ():
            if rl == l and (l == 'es' or UI_FILE.search(x['file'])) and (m := rx.search(t)): add('word', x, t, f'{m.group()} → {why}', l)
        whole = norm(re.sub(r'\{\}', '', t))
        if l in lab and whole in lab[l] and whole != lab[l][whole].lower() and not t.rstrip().endswith(('…', '...')): add('label', x, t, f'→ {lab[l][whole]}', l)
        elif l in lab:
            for w, good in lab[l].items():
                if whole.startswith(w + ' ') and len(whole.split()) <= 4 and not good.lower().startswith(w): add('label?', x, t, f'{w} → {good}', l); break
    return out


# ---------------------------------------------------------------- the app
def read_app(root: Path, shared=False, python=True):
    book, sources, votes = Book(), [], Counter()
    try: names = subprocess.run(['git', '-C', str(root), 'ls-files', '-z'], capture_output=True, check=True).stdout.decode().split('\0')
    except (OSError, subprocess.CalledProcessError): names = [str(p.relative_to(root)).replace('\\', '/') for p in root.rglob('*') if p.is_file()]
    own = (root / 'hoard_link' / 'hub').is_dir() or shared
    for name in names:
        ext = Path(name).suffix
        if ext not in CODE | {'.html', '.py'} or SKIP.search(name) or (SHARED.search(name) and not own) or (ext == '.py' and not python): continue
        p = root / name
        try: src = p.read_text(encoding='utf-8').replace('\r\n', '\n')
        except (OSError, UnicodeDecodeError): continue
        if len(src) > 3_000_000 or (ext in CODE and len(src) / (src.count('\n') + 1) > 500) or (ext in CODE and max(map(len, src.split('\n')), default=0) > 20000 and src.count('\n') < 60): continue
        book.files += 1
        if ext == '.html':
            o = Source(book, name, src, name); h = Html(o); h.feed(src); h.close(); sources += [o] + getattr(o, 'kids', [])
        elif ext == '.py':
            o = Py(book, name, src, name); o.read(); sources.append(o)
        else:
            o = Js(book, name, src, name)
            try: o.read(ext in ('.jsx', '.tsx', '.js'), ext in ('.ts', '.tsx'))
            except RecursionError: print('could not read', name, file=sys.stderr)
            sources.append(o)
    for o in sources:
        for k, v in o.votes.items(): votes[k] += v
    for o in sources: o.settle(votes)
    seen = book.seen()
    for o in sources: o.finish(seen)
    return book


def main(argv=None):
    sys.setrecursionlimit(20000)
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument('path', nargs='+'); a.add_argument('--review', action='store_true'); a.add_argument('--list', action='store_true')
    a.add_argument('--json', action='store_true'); a.add_argument('--lang', choices=['es', 'en']); a.add_argument('--only', action='append')
    a.add_argument('--no-python', action='store_true'); a.add_argument('--shared', action='store_true', help='also the copies of the shared code')
    a.add_argument('--max', type=int, default=12, help='lines per rule (0: all)'); a.add_argument('--summary', action='store_true')
    a.add_argument('--glossary', default=str(HERE.parent / 'docs' / 'commons' / 'glossary.md'))
    o = a.parse_args(argv); sys.stdout.reconfigure(encoding='utf-8')
    labels, words = glossary(Path(o.glossary)); code, dump = 0, {}
    for path in o.path:
        root = Path(path).resolve(); book = read_app(root, o.shared, not o.no_python)
        found = check(book, labels, words)
        if o.only: found = [f for f in found if f['rule'] in o.only]
        elif not o.review: found = [f for f in found if f['rule'] in FAIL]
        code |= any(f['rule'] in FAIL for f in found); by = defaultdict(list)
        for f in found: by[f['rule']].append(f)
        if o.json: dump[root.name] = dict(files=book.files, pairs=book.pairs, lone=book.lone, found=found); continue
        if o.list:
            for p in sorted(book.pairs, key=lambda p: (p['file'], p['line'])):
                print(f"{p['file']}:{p['line']}\t" + (p[o.lang] if o.lang else f"{p['es']}\t{p['en']}").replace('\n', ' '))
            for x in sorted(book.lone, key=lambda p: (p['file'], p['line'])):
                if not o.lang or x['lang'] == o.lang: print(f"{x['file']}:{x['line']}\t[{x['lang'] or '?'}] {x['text']}".replace('\n', ' '))
            continue
        print(f"{root.name}: {len(book.pairs)} texts in both languages, {len(book.lone)} in one, {book.files} files. " + (', '.join(f'{k} {len(v)}' for k, v in sorted(by.items(), key=lambda q: -len(q[1]))) or 'Nothing to fix'))
        if o.summary: continue
        for rule, fs in sorted(by.items()):
            print(f'\n{rule} ({len(fs)})')
            for f in fs[:o.max or None]: print(f"  {f['file']}:{f['line']}  {f['text'].strip()[:150]!r}  {f['why']}".replace('\\n', ' '))
            if o.max and len(fs) > o.max: print(f'  … {len(fs) - o.max} more (--max 0)')
    if o.json: json.dump(dump, sys.stdout, ensure_ascii=False, indent=1)
    return int(code)


if __name__ == '__main__':
    sys.exit(main())
