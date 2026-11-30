"""math_all.pkl (from math_parse.py) -> data/math/ (questions.json, index.json, sprites/, figures/).

Each question's inline math is packed into one grayscale sprite (data/math/sprites/<id>.png) and
written as <span class="m"> elements sized in em, so a question costs one image request.
"""
import collections, io, json, os, pickle, re, shutil
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, '..', 'data', 'math')
PX_PER_EM = 4 * 9.0          # math_parse renders at 4 px/pt; body text is 9 pt

ORDER = [
    ('Algebra', ['Linear equations in one variable', 'Linear functions', 'Linear equations in two variables',
                 'Systems of two linear equations in two variables', 'Linear inequalities in one or two variables']),
    ('Advanced Math', ['Nonlinear functions', 'Nonlinear equations in one variable and systems of equations in two variables',
                       'Equivalent expressions']),
    ('Problem-Solving and Data Analysis', ['Ratios, rates, proportional relationships, and units', 'Percentages',
                                           'One-variable data: Distributions and measures of center and spread',
                                           'Two-variable data: Models and scatterplots', 'Probability and conditional probability',
                                           'Inference from sample statistics and margin of error',
                                           'Evaluating statistical claims: Observational studies and experiments']),
    ('Geometry and Trigonometry', ['Area and volume', 'Lines, angles, and triangles', 'Right triangles and trigonometry', 'Circles']),
]
DIFF = ['Easy', 'Medium', 'Hard']

# The source PDF's rationale names the wrong letter for these two (the "Correct Answer" line and the math agree).
FIXES = {
    'bf5f80c6': [('Choice D is correct', 'Choice A is correct'), ('Choices A, B, and C are incorrect', 'Choices B, C, and D are incorrect')],
    '1e11190a': [('Choice C is correct', 'Choice B is correct'), ('Choices A and B are incorrect', 'Choices A and C are incorrect')],
}
LEAD = r'Choices? ([A-D](?:,? (?:and |or )?[A-D])*),? (?:is|are) '
NUM = re.compile(r'^-?(\d+(\.\d*)?|\.\d+)(/\d+)?$')
IMG = re.compile(r'<img class="m" src="([^"]+)" alt="" style="width:[^;]+;height:[^;]+;vertical-align:([^"]+)">')
SPAN = r'<span class="m" style="width:[\d.]+em[^"]*"></span>'
# a run of inline math (one expression is often cut into several images: "a/b", "=", "63/17") with the
# brackets, minus sign and punctuation that touch it; it is kept on one line so an equation never wraps
# in the middle and a line never starts with its comma
MATH_RUN = re.compile(r'[(\[−]*' + SPAN + r'(?:\s?[=+−<>≤≥×·]?\s?' + SPAN + r')*[.,;:?!)\]%°]*')
MAX_RUN_EM = 16          # longer runs may still wrap, or they would overflow a phone screen

def tidy(h):
    """Text fixes for the math HTML (the parts outside inline-math images)."""
    def text(t, after_open):
        t = t.replace('\x00', '·').replace('\ufe00', '')          # an unmapped glyph (x¹ · y²); a stray variation selector
        t = t.replace(' – ', ' − ')                                 # the source writes minus as an en dash: "w – 10"
        # …and a negative sign: "= –2", "(–1", "–ax", "x<sup>–2</sup>"; a range like 10–19 (also between two
        # math images) or "non–dog" stays a dash. U+2212 is never split from the number after it at a line break.
        t = re.sub(r'(^|[\s(\[=,;:/])–(?=[\d.(a-zA-Z])', lambda m: m.group(1) + ('−' if m.group(1) or after_open else '–'), t)
        return t
    parts = re.split(r'(<[^>]+>)', h)
    h = ''.join(p if p.startswith('<') else text(p, k == 0 or not parts[k - 1].startswith('</'))
                for k, p in enumerate(parts))
    h = re.sub(r'(</span>) -(?=[a-z])', r'\1-', h)                 # "7 -inch" -> "7-inch"
    h = re.sub(r'</u>( ?)<u>', r'\1', h)
    def run(m):
        g = m.group(0)
        spans = re.findall(r'width:([\d.]+)em', g)
        if (len(spans) < 2 and g.startswith('<') and g.endswith('</span>')) or sum(map(float, spans)) > MAX_RUN_EM: return g
        return f'<span class="mw">{g}</span>'
    return MATH_RUN.sub(run, h)

def by_choice(pars):
    by = {}
    for p in pars:
        for seg in re.split(r'(?=' + LEAD.replace('(', '(?:', 1) + r')', p):
            m = re.match(LEAD, seg)
            if m:
                for L in re.findall(r'[A-D]', m.group(1)): by[L] = (by.get(L, '') + ' ' + seg.strip()).strip()
    return by

def answer_list(a):
    srcs = [a.get('line'), a.get('examples')]
    if not any(s and '<' not in s for s in srcs): srcs.append(a.get('rationale'))
    out = []
    for s in srcs:
        if not s or '<' in s: continue
        s = re.sub(r'(?<=\d),(?=\d{3}(?!\d))', '', s)        # 3,540 is one number, not "3" and "540"
        for t in re.split(r',|\bor\b|\band\b|\beither\b', s):
            t = t.strip().rstrip('.').replace('−', '-').replace(' ', '')
            if t and NUM.match(t) and t not in out: out.append(t)
    return out

def all_html(q):
    yield q['stem']
    for b in q['stimulus']:
        if 'html' in b: yield b['html']
        for r in b.get('rows', []):
            for c in r: yield c['html']
    for c in q['choices']: yield c['html']
    yield from q['rationale']['paragraphs']
    yield from q['rationale']['byChoice'].values()

FIG = re.compile(r'<img class="fig" src="(figures/[^"]+)\.png"[^>]*>')

def split_figure(assets, src):
    """Cut a figure holding two stacked graphs at the blank band nearest its middle."""
    im = Image.open(io.BytesIO(assets[src + '.png'])).convert('L')
    w, h = im.size; px = im.load()
    blank = [all(px[x, y] > 245 for x in range(0, w, 2)) for y in range(h)]
    cut = min((y for y in range(h // 4, 3 * h // 4) if blank[y]), key=lambda y: abs(y - h // 2), default=None)
    assert cut is not None, src
    out = []
    for k, box in (('a', (0, 0, w, cut)), ('b', (0, cut, w, h))):
        b = io.BytesIO(); im.crop(box).save(b, 'PNG', optimize=True)
        assets[f'{src}{k}.png'] = b.getvalue(); out.append(f'{src}{k}')
    return out

def spread_choice_figures(q, assets):
    """When choice letters are printed under their graphs, the graphs land one choice late
    (A gets two, D none), or two graphs are drawn as one image (A gets A+B, B is empty).
    Give each choice exactly one graph, in page order."""
    ch = q['choices']
    if not any(FIG.search(c['html']) for c in ch) or all(c['html'].strip() for c in ch): return
    if any(FIG.sub('', c['html']).strip() for c in ch): return
    tags = [m for c in ch for m in FIG.finditer(c['html'])]
    if len(tags) * 2 == len(ch):
        parts = []
        for m in tags:
            for s in split_figure(assets, m.group(1)): parts.append(m.group(0).replace(m.group(1) + '.png', s + '.png'))
    elif len(tags) == len(ch):
        parts = [m.group(0) for m in tags]
    else:
        raise AssertionError(('choice figures', q['id'], len(tags)))
    for c, p in zip(ch, parts): c['html'] = p

def main():
    res, assets = pickle.load(open(os.path.join(HERE, 'math_all.pkl'), 'rb'))
    if os.path.isdir(OUT): shutil.rmtree(OUT)
    for d in ('sprites', 'figures'): os.makedirs(os.path.join(OUT, d))
    rank = {(dom, sk): (i, j) for i, (dom, sks) in enumerate(ORDER) for j, sk in enumerate(sks)}
    qs = [q for _, q, _ in res]
    unknown = {(q['domain'], q['skill']) for q in qs} - set(rank)
    assert not unknown, unknown
    qs.sort(key=lambda q: (rank[(q['domain'], q['skill'])], DIFF.index(q['difficulty'])))
    figs_used = set(); total = 0
    for q in qs:
        if q['type'] == 'mcq': spread_choice_figures(q, assets)
        if q['id'] in FIXES:
            for old, new in FIXES[q['id']]:
                assert any(old in p for p in q['rationale']['paragraphs']), (q['id'], old)
                q['rationale']['paragraphs'] = [p.replace(old, new) for p in q['rationale']['paragraphs']]
            q['rationale']['byChoice'] = by_choice(q['rationale']['paragraphs'])
            q['notes'] = ['The source rationale named the wrong choice as correct; it was corrected to match the answer key.']
        if 'Math output error' in json.dumps(q):
            q.setdefault('notes', []).append('Some math is missing from this question in the College Board source (shown as “Math output error”).')
        if q['type'] == 'spr':
            q['answers'] = answer_list(q['answers'])
            assert q['answers'], q['id']
        else:
            q.pop('answers', None)
            assert q['answer'] and q['answer'] in 'ABCD', q['id']
        for b in q['stimulus']:
            b.pop('_bb', None)
            if b['type'] == 'figure':
                figs_used.add(b['src']); b['src'] = 'math/' + b['src']
        # ---- one sprite per question
        srcs = []
        for h in all_html(q):
            for m in IMG.finditer(h):
                if m.group(1) not in srcs: srcs.append(m.group(1))
        place = {}; sw = 0
        if srcs:
            ims = [Image.open(io.BytesIO(assets[s])).convert('L') for s in srcs]
            W = max(i.width for i in ims); H = sum(i.height + 2 for i in ims)
            sheet = Image.new('L', (W, H), 255); y = 0
            for s, im in zip(srcs, ims):
                sheet.paste(im, (0, y)); place[s] = (y, im.width, im.height); y += im.height + 2
            path = os.path.join(OUT, 'sprites', f'{q["id"]}.png')
            sheet.save(path, optimize=True); total += os.path.getsize(path)
            sw = W / PX_PER_EM
        url = f'data/math/sprites/{q["id"]}.png'
        f = lambda v: (f'{v / PX_PER_EM:.4f}'.rstrip('0').rstrip('.') or '0') + 'em'
        def sub(m):
            y, w, h = place[m.group(1)]
            return (f'<span class="m" style="width:{f(w)};height:{f(h)};vertical-align:{m.group(2)};'
                    f'background-image:url({url});background-size:{sw:.4f}em auto;background-position:0 -{f(y)}"></span>')
        def fix(h):
            h = IMG.sub(sub, h)
            for m in re.finditer(r'src="(figures/[^"]+)"', h): figs_used.add(m.group(1))
            return tidy(h.replace('src="figures/', 'src="data/math/figures/'))
        q['stem'] = fix(q['stem'])
        for b in q['stimulus']:
            if 'html' in b: b['html'] = fix(b['html'])
            for r in b.get('rows', []):
                for c in r: c['html'] = fix(c['html'])
        for c in q['choices']: c['html'] = fix(c['html'])
        q['rationale']['paragraphs'] = [fix(p) for p in q['rationale']['paragraphs']]
        q['rationale']['byChoice'] = {k: fix(v) for k, v in q['rationale']['byChoice'].items()}
        assert not any('<img class="m"' in h for h in all_html(q)), q['id']
    for name in figs_used:
        open(os.path.join(OUT, name), 'wb').write(assets[name])
    json.dump(qs, open(os.path.join(OUT, 'questions.json'), 'w'), ensure_ascii=False, indent=1)
    index = {}
    for q in qs:
        index.setdefault(q['domain'], {}).setdefault(q['skill'], {d: [] for d in DIFF})[q['difficulty']].append(q['id'])
    json.dump(index, open(os.path.join(OUT, 'index.json'), 'w'), ensure_ascii=False, indent=1)
    print(f'{len(qs)} questions ({sum(q["type"] == "spr" for q in qs)} grid-in), {len(figs_used)} figures, sprites {total / 1e6:.1f} MB')

if __name__ == '__main__':
    main()
