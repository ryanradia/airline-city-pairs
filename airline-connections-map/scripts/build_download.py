"""Build the page's downloadable data from markets.json (and airline-city-pairs results for airport detail).

Usage: python scripts/build_download.py [path to airline-city-pairs/results]
Writes data/top100_city_markets_<period>.xlsx (tabs: Matrix, Pairs, Markets, Airports, Methodology)
and data/top100_city_markets_matrix_<period>.csv (the Matrix tab alone).
The Methodology tab is the text of the page's "Methodology & sources" dialog, so the two stay in sync.
"""
import html, json, pathlib, re, sys
import pandas as pd
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

ROOT = pathlib.Path(__file__).resolve().parent.parent
RES = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT.parent / 'airline-city-pairs' / 'results'
D = json.loads((ROOT / 'markets.json').read_text(encoding='utf-8'))
M, TAG = D['markets'], D['period']
names = [m['name'] for m in M]
N = len(M)

# Matrix: rows and columns in rank order, cells = journeys (both directions), diagonal blank
J = [[0] * N for _ in range(N)]
for i, j, t, c in D['pairs']:
    J[i][j] = J[j][i] = t
matrix = pd.DataFrame(J, index=pd.Index(names, name='City market'), columns=names).astype('Int64')
for i in range(N):
    matrix.iat[i, i] = pd.NA

# Pairs: one row per pair among the 100, including the 183 with no sampled journeys
rank_in = [{j: r + 1 for r, j in enumerate(sorted((j for j in range(N) if j != i), key=lambda j: (-J[i][j], j)))} for i in range(N)]
share = {(min(i, j), max(i, j)): c for i, j, t, c in D['pairs']}
rows = []
for i in range(N):
    for j in range(i + 1, N):
        t = J[i][j]
        rows.append({'City market 1': names[i], 'City market 2': names[j], 'Journeys, both ways': t,
                     '% with stops': round(share[(i, j)] * 100, 1) if t else None,
                     'Share of market 1 total (%)': round(t / M[i]['total'] * 100, 2),
                     'Share of market 2 total (%)': round(t / M[j]['total'] * 100, 2),
                     'Rank among market 1 connections': rank_in[i][j], 'Rank among market 2 connections': rank_in[j][i]})
pairs = pd.DataFrame(rows).sort_values(['Journeys, both ways', 'City market 1'], ascending=[False, True])

markets = pd.DataFrame({
    'Rank': [m['rank'] for m in M], 'City market': names, 'BTS city market ID': [int(m['k'][2:]) for m in M],
    'Total journeys (all domestic markets)': [m['total'] for m in M],
    'Journeys with the other 99': [sum(J[i]) for i in range(N)],
    'Airports (BTS city market)': None, 'Airports that define the map area': [', '.join(m['airports']) for m in M],
    'Map area (CBSAs)': ['; '.join(m['areas']) for m in M], 'Region (heatmap)': [m['region'] for m in M],
})

# Airports: every airport BTS assigns to these markets, with its retained journeys (origin + destination ends)
at = pd.read_csv(RES / f'airport_traffic_{TAG}.csv')
at = at[at.analysis_key.isin([m['k'] for m in M]) & (at.est_pax > 0)].copy()
idx = {m['k']: i for i, m in enumerate(M)}
at['share'] = at.est_pax / at.groupby('analysis_key').est_pax.transform('sum')
airports = pd.DataFrame({
    'Airport': at.Code, 'City market': at.analysis_key.map(lambda k: names[idx[k]]), 'Market rank': at.analysis_key.map(lambda k: idx[k] + 1),
    'Journey ends at airport (est.)': (at.est_pax + 0.5).astype(int), 'Share of market (%)': (at.share * 100).round(2),
    'Defines map area': at.share >= 0.0025,
}).sort_values(['Market rank', 'Journey ends at airport (est.)'], ascending=[True, False])
markets['Airports (BTS city market)'] = [', '.join(airports.loc[airports['Market rank'] == i + 1, 'Airport']) for i in range(N)]

# Methodology: the page's dialog text
page = (ROOT / 'index.html').read_text(encoding='utf-8')
body = re.search(r'<dialog id="about">.*?<div class="content">(.*?)</div>\s*</dialog>', page, re.S).group(1)
lines = []
for block in re.findall(r'<(p|li|h3)>(.*?)</\1>', body, re.S):
    text = html.unescape(re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', block[1]))).strip()
    lines.append(text if block[0] != 'li' else '• ' + text)
y0, m0 = TAG.split('_to_')[0].split('-'); y1, m1 = TAG.split('_to_')[1].split('-')
lines = [f'Domestic air journeys between the 100 busiest U.S. city markets, {m0}/{y0}–{m1}/{y1}', '',
         'Tabs: Matrix (journeys for every pair, both directions combined; the diagonal is blank), Pairs (the same 4,950 pairs as a list), '
         'Markets (the 100 markets and their airports), Airports (every airport BTS assigns to these markets), Methodology.',
         'Journeys are estimates (40% sample × 2.5) rounded half up to whole journeys, matching the top 100 city-pairs table. '
         'Pairs with no sampled journeys show 0.', ''] + lines

out = ROOT / 'data'
out.mkdir(exist_ok=True)
xlsx = out / f'top100_city_markets_{TAG}.xlsx'
csv = out / f'top100_city_markets_matrix_{TAG}.csv'
matrix.to_csv(csv, encoding='utf-8-sig')
with pd.ExcelWriter(xlsx, engine='openpyxl') as w:
    matrix.to_excel(w, sheet_name='Matrix')
    pairs.to_excel(w, sheet_name='Pairs', index=False)
    markets.to_excel(w, sheet_name='Markets', index=False)
    airports.to_excel(w, sheet_name='Airports', index=False)
    pd.DataFrame({'Methodology': lines}).to_excel(w, sheet_name='Methodology', index=False)
    for name, ws in w.sheets.items():
        ws.freeze_panes = 'B2' if name == 'Matrix' else 'A2'
        for cell in ws[1]:
            cell.font = Font(bold=True)
            cell.alignment = Alignment(wrap_text=True, vertical='bottom')
        for col in ws.iter_cols(min_row=2):
            for cell in col:
                if isinstance(cell.value, int) and not isinstance(cell.value, bool):
                    cell.number_format = '#,##0'
    wm = w.sheets['Matrix']
    wm.column_dimensions['A'].width = 26
    for c in range(2, N + 2):
        wm.column_dimensions[get_column_letter(c)].width = 11
    wm.row_dimensions[1].height = 60
    for name, widths in {'Pairs': [26, 26, 14, 10, 12, 12, 14, 14], 'Markets': [6, 26, 10, 16, 16, 28, 24, 60, 18],
                         'Airports': [8, 26, 8, 14, 10, 10], 'Methodology': [140]}.items():
        for k, wd in enumerate(widths):
            w.sheets[name].column_dimensions[get_column_letter(k + 1)].width = wd
    for row in w.sheets['Methodology'].iter_rows(min_row=2):
        row[0].alignment = Alignment(wrap_text=True, vertical='top')
print(xlsx.name, round(xlsx.stat().st_size / 1e3), 'KB;', csv.name, round(csv.stat().st_size / 1e3), 'KB;',
      len(pairs), 'pairs,', len(airports), 'airports,', len(lines), 'methodology lines')
