"""Compare one saved human review (from the Evaluation page) with the draft labels.

    python evaluation/compare_human_review.py REVIEW.json [--bundle evaluation/development-v2] [--out DIR]

Reports decision agreement with Cohen's kappa, exact agreement of the whole output (decision, proposals ignoring
titles, and both code lists, with the v2.1 code synonyms merged), and a list of every disagreement.
"""
import argparse, collections, json, math
from pathlib import Path

SYNONYMS = {'missing_day': 'day_required', 'minute_rule_precision': 'manual_rule_minute_precision_not_supported'}


def norm_codes(xs):
    return sorted({SYNONYMS.get(x, x) for x in xs or []})


def norm_props(ps):
    out = []
    for p in ps or []:
        d = {k: v for k, v in (p.get('data') or {}).items() if k not in ('title',) and v not in (None, '', [], {})}
        for k in ('start_hour', 'end_hour', 'max_weekly_hours'):
            if k in d and float(d[k]).is_integer():
                d[k] = int(d[k])
        out.append(json.dumps({'kind': p.get('kind'), **d}, sort_keys=True))
    return sorted(out)


def kappa(pairs):
    n = len(pairs)
    po = sum(a == b for a, b in pairs) / n
    ca, cb = collections.Counter(a for a, _ in pairs), collections.Counter(b for _, b in pairs)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / (n * n)
    return None if pe == 1 else (po - pe) / (1 - pe)


def wilson(k, n, z=1.96):
    p = k / n; d = 1 + z * z / n; c = (p + z * z / (2 * n)) / d; h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0, c - h), min(1, c + h)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('review'); ap.add_argument('--bundle', default='evaluation/development-v2'); ap.add_argument('--out')
    a = ap.parse_args()
    raw = json.loads(Path(a.review).read_text(encoding='utf-8'))
    rec = raw.get('record', raw)
    gold = {json.loads(l)['id']: json.loads(l) for l in (Path(a.bundle) / 'cases.jsonl').read_text(encoding='utf-8').splitlines() if l.strip()}
    rows = []
    for item in rec['annotations']:
        g = gold[item['id']]['gold']; h = item['annotation']
        same_dec = h['decision'] == g['decision']
        same_props = norm_props(h.get('proposals')) == norm_props(g.get('proposals'))
        same_codes = norm_codes(h.get('clarifications')) == norm_codes(g.get('clarifications')) and norm_codes(h.get('unsupported')) == norm_codes(g.get('unsupported'))
        rows.append({'id': item['id'], 'family': gold[item['id']]['family_id'], 'language': gold[item['id']]['language'], 'text': gold[item['id']]['text'],
                     'human': h, 'draft': g, 'decision': same_dec, 'proposals': same_props, 'codes': same_codes, 'exact': same_dec and same_props and same_codes,
                     'rationale': item.get('rationale', '')})
    n = len(rows); dec = sum(r['decision'] for r in rows); ex = sum(r['exact'] for r in rows)
    k = kappa([(r['human']['decision'], r['draft']['decision']) for r in rows])
    by_lang = collections.defaultdict(lambda: [0, 0])
    for r in rows:
        by_lang[r['language']][0] += r['exact']; by_lang[r['language']][1] += 1
    fams = sorted({r['family'] for r in rows})
    fam_exact = sum(all(r['exact'] for r in rows if r['family'] == f) for f in fams)
    result = {'reviewer': rec.get('reviewer_id'), 'items': n, 'families': fams, 'decision_agreement': dec, 'decision_kappa': k,
              'exact_agreement': ex, 'exact_wilson_95': wilson(ex, n), 'families_fully_agreed': fam_exact,
              'exact_by_language': {l: f'{a}/{b}' for l, (a, b) in sorted(by_lang.items())},
              'confusion': dict(collections.Counter(f"{r['draft']['decision']}->{r['human']['decision']}" for r in rows)),
              'disagreements': [{k2: r[k2] for k2 in ('id', 'text', 'decision', 'proposals', 'codes', 'rationale')} | {'human': r['human'], 'draft': r['draft']} for r in rows if not r['exact']]}
    text = json.dumps(result, ensure_ascii=False, indent=1)
    if a.out:
        Path(a.out).mkdir(parents=True, exist_ok=True); (Path(a.out) / 'comparison.json').write_text(text, encoding='utf-8')
    print(json.dumps({k2: v for k2, v in result.items() if k2 != 'disagreements'}, ensure_ascii=False, indent=1))
    for d in result['disagreements']:
        print('\n--', d['id'], '|', d['text'])
        print('   decision same:', d['decision'], '| rules same:', d['proposals'], '| codes same:', d['codes'])
        print('   human:', json.dumps({x: d['human'].get(x) for x in ('decision', 'clarifications', 'unsupported')}, ensure_ascii=False), norm_props(d['human'].get('proposals')))
        print('   draft:', json.dumps({x: d['draft'].get(x) for x in ('decision', 'clarifications', 'unsupported')}, ensure_ascii=False), norm_props(d['draft'].get('proposals')))
        print('   rationale:', d['rationale'][:200])


if __name__ == '__main__':
    main()
